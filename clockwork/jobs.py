import logging
import threading
from datetime import timedelta

from clockwork.provider import ProviderError
from clockwork.services.verification import rollup_verification


MAX_TIMEOUTS = 5


def sweep_once(store, settings) -> int:
    """Abandon every running run whose heartbeat is too old. Returns the count."""
    with store.transaction("system") as tx:
        cutoff = tx.now - timedelta(seconds=settings.heartbeat_timeout_seconds)
        run_ids = tx.stale_running_run_ids(cutoff)
    abandoned = 0
    for run_id in run_ids:
        with store.transaction("system") as tx:
            run = tx.get("runs", {"id": run_id})
            ticket = tx.get("tickets", {"id": run["ticket_id"]}, for_update=True)
            run = tx.get("runs", {"id": run_id}, for_update=True)
            cutoff = tx.now - timedelta(seconds=settings.heartbeat_timeout_seconds)
            if run["state"] != "running" or run["last_heartbeat_at"] >= cutoff:
                continue  # another replica handled it, or a heartbeat arrived
            run = tx.update("runs", {"id": run_id},
                            {"state": "abandoned", "finished_at": tx.now})
            timeouts = ticket["timeout_count"] + 1
            status = "needs_human" if timeouts >= MAX_TIMEOUTS else "open"
            updated = tx.update("tickets", {"id": ticket["id"]},
                                {"status": status, "claimant_run_id": None,
                                 "timeout_count": timeouts})
            rollup_verification(tx, updated, run)  # 8.5
            tx.append_event(updated, "run_abandoned", run_id=run_id,
                            detail={"status_from": ticket["status"], "status_to": status,
                                    "timeout_count": timeouts})
            abandoned += 1
    return abandoned


RETRY_DELAYS = [30, 60, 120, 300]   # seconds after attempts 1..4
MAX_FETCH_ATTEMPTS = 5


def verify_once(store, provider) -> bool:
    """Process one due generation. Returns False when none is due."""
    with store.transaction("system") as tx:
        gen = tx.lease_pending_generation()   # FOR UPDATE SKIP LOCKED
        if gen is None:
            return False
        attempts = gen["attempts"] + 1
        delay = RETRY_DELAYS[min(attempts, len(RETRY_DELAYS)) - 1]
        tx.update("run_generations", {"id": gen["id"]},
                  {"attempts": attempts,
                   "next_attempt_at": tx.now + timedelta(seconds=delay)})
        run = tx.get("runs", {"id": gen["run_id"]})
        endpoint = tx.get("model_endpoints", {"id": run["endpoint_id"]})

    # The HTTP call happens outside any transaction.
    record, error, retryable = None, None, False
    try:
        record = provider.fetch_generation(endpoint, gen["provider_generation_id"])
    except ProviderError as err:
        error, retryable = str(err), err.retryable

    with store.transaction("system") as tx:
        run = tx.get("runs", {"id": gen["run_id"]})
        ticket = tx.get("tickets", {"id": run["ticket_id"]}, for_update=True)
        run = tx.get("runs", {"id": gen["run_id"]}, for_update=True)
        current = tx.get("run_generations", {"id": gen["id"]}, for_update=True)
        if current["state"] != "pending":
            return True                      # re-queued or handled elsewhere
        if record is not None:
            tx.update("run_generations", {"id": gen["id"]},
                      {"state": "verified", "model": record.model,
                       "cost_usd": record.cost_usd,
                       "tokens_input": record.tokens_input,
                       "tokens_output": record.tokens_output,
                       "tokens_cache_read": record.tokens_cache_read,
                       "error": None, "verified_at": tx.now})
        elif not retryable or attempts >= MAX_FETCH_ATTEMPTS:
            message = error if not retryable else "provider record not found"
            tx.update("run_generations", {"id": gen["id"]},
                      {"state": "failed", "error": message})
        rollup_verification(tx, ticket, run)
    return True


def start_jobs(store, provider, settings, stop: threading.Event) -> list[threading.Thread]:
    def loop(work, interval):
        while not stop.wait(interval):
            try:
                work()
            except Exception:
                logging.getLogger("clockwork.jobs").exception("job pass failed")

    def verify_pass():
        while verify_once(store, provider):
            pass

    threads = [
        threading.Thread(target=loop, daemon=True,
                         args=(lambda: sweep_once(store, settings), settings.sweep_interval_seconds)),
        threading.Thread(target=loop, daemon=True,
                         args=(verify_pass, settings.verify_interval_seconds)),
    ]
    for thread in threads:
        thread.start()
    return threads
