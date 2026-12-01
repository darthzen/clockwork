def count_failure(tx, ticket: dict) -> tuple[dict, int | None]:
    """Apply one counted failure. Returns (updated ticket, new min_tier or None)."""
    attempts = ticket["attempt_count"] + 1
    changes = {"status": "open", "claimant_run_id": None, "attempt_count": attempts}
    escalated_to = None
    if attempts >= ticket["max_attempts"]:
        higher = tx.next_higher_tier(ticket["min_tier"])
        if higher is None:
            changes["status"] = "needs_human"
        else:
            changes["min_tier"] = higher
            changes["attempt_count"] = 0
            escalated_to = higher
    return tx.update("tickets", {"id": ticket["id"]}, changes), escalated_to


def evaluate_signals(tx, ticket: dict, run: dict) -> tuple[str, dict, int | None]:
    """Apply the done rule. Returns (outcome, updated ticket, new min_tier or None).

    outcome is "waiting", "passed" or "rejected".
    """
    check = tx.get("check_results", {"run_id": run["id"]})
    verdict = tx.get("verdicts", {"run_id": run["id"]})
    check_required = run["machine_check_command"] is not None
    verdict_required = run["requires_verdict"]

    if (check and not check["passed"]) or (verdict and not verdict["passed"]):
        tx.update("runs", {"id": run["id"]}, {"result": "rejected"})
        ticket, escalated_to = count_failure(tx, ticket)
        return "rejected", ticket, escalated_to

    if (check or not check_required) and (verdict or not verdict_required):
        tx.update("runs", {"id": run["id"]}, {"result": "passed"})
        ticket = tx.update("tickets", {"id": ticket["id"]},
                           {"status": "done", "completed_at": tx.now})
        return "passed", ticket, None

    return "waiting", ticket, None
