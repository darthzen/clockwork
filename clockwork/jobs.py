from datetime import timedelta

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
