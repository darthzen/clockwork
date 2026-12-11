from clockwork import auth, ids, present
from clockwork.errors import ApiError
from clockwork.services import runs, tickets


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


def _load_signal(tx, principal, run_id: str, agent_role: str) -> tuple[dict, dict]:
    """4.4 rules 1 to 3, in order; returns (ticket, run) with both rows
    locked (4.9)."""
    ticket, run = runs._load_run_locked(tx, run_id, principal, "viewer")
    if runs._is_run_agent(principal, run):
        raise ApiError("self_verification",
                       "An agent may not judge its own work.")
    if principal.kind == "agent":
        if principal.row["role"] != agent_role:
            raise ApiError("forbidden", "The caller may not do this.")
    else:
        auth.require_project_role(tx, principal, ticket["project_id"],
                                  "member")
    if (run["state"] != "completed" or ticket["status"] != "in_review"
            or ticket["claimant_run_id"] != run["id"]):
        raise ApiError("not_in_review", "The run is not in review.",
                       {"status": ticket["status"]})
    return ticket, run


def record_check_result(store, principal, run_id: str, exit_code: int,
                        output_tail: str | None) -> dict:
    """POST /runs/{id}/check-result (5.6, 4.4). A runner or a member of the
    project; the done rule lives in evaluate_signals."""
    with store.transaction(principal.ref) as tx:
        ticket, run = _load_signal(tx, principal, run_id, "runner")
        if run["machine_check_command"] is None:
            raise ApiError("check_not_defined",
                           "The run has no machine check command.")
        if tx.get("check_results", {"run_id": run["id"]}) is not None:
            raise ApiError("check_exists", "The run already has a check result.")
        row = tx.insert("check_results", {
            "id": ids.new_id(), "run_id": run["id"], "exit_code": exit_code,
            "passed": exit_code == 0,
            "output_tail": output_tail[-4096:] if output_tail is not None else ""})
        min_tier_before = ticket["min_tier"]
        outcome, updated, escalated_to = evaluate_signals(tx, ticket, run)
        tx.append_event(updated, "check_recorded", run_id=run["id"],
                        detail={"check_result_id": row["id"],
                                "passed": row["passed"],
                                "status_from": "in_review",
                                "status_to": updated["status"],
                                "attempt_count": updated["attempt_count"]})
        if escalated_to is not None:
            tx.append_event(updated, "escalated", run_id=run["id"],
                            detail={"min_tier_from": min_tier_before,
                                    "min_tier_to": escalated_to})
        run = tx.get("runs", {"id": run["id"]})
        return {"check_result": present.check_result(row),
                "ticket": tickets.ticket_object(tx, updated),
                "run": tickets.run_objects(tx, [run])[0]}


def record_verdict(store, principal, run_id: str, passed: bool,
                   score: float | None, notes: str | None) -> dict:
    """POST /runs/{id}/verdict (5.6, 4.4). A verifier or a member of the
    project; the done rule lives in evaluate_signals. An absent score takes
    the run's confidence, which may itself be null (D26)."""
    with store.transaction(principal.ref) as tx:
        ticket, run = _load_signal(tx, principal, run_id, "verifier")
        if tx.get("verdicts", {"run_id": run["id"]}) is not None:
            raise ApiError("verdict_exists", "The run already has a verdict.")
        if score is None:
            score = run.get("confidence")
        row = tx.insert("verdicts", {
            "id": ids.new_id(), "run_id": run["id"], "passed": passed,
            "score": score, "notes": notes if notes is not None else ""})
        min_tier_before = ticket["min_tier"]
        outcome, updated, escalated_to = evaluate_signals(tx, ticket, run)
        tx.append_event(updated, "verdict_recorded", run_id=run["id"],
                        detail={"verdict_id": row["id"], "passed": row["passed"],
                                "score": row["score"],
                                "status_from": "in_review",
                                "status_to": updated["status"],
                                "attempt_count": updated["attempt_count"]})
        if escalated_to is not None:
            tx.append_event(updated, "escalated", run_id=run["id"],
                            detail={"min_tier_from": min_tier_before,
                                    "min_tier_to": escalated_to})
        run = tx.get("runs", {"id": run["id"]})
        return {"verdict": present.verdict(row),
                "ticket": tickets.ticket_object(tx, updated),
                "run": tickets.run_objects(tx, [run])[0]}


def hand_off(store, principal, run_id: str, reason: str) -> dict:
    """POST /runs/{id}/handoff (D29). A verifier (not the run's own agent) or a
    member hands a run awaiting a verdict to a person, saying why. The ticket
    stays in review; the reason shows wherever the owner looks."""
    with store.transaction(principal.ref) as tx:
        ticket, run = _load_signal(tx, principal, run_id, "verifier")
        if not run["requires_verdict"] or tx.get("verdicts", {"run_id": run["id"]}) is not None:
            raise ApiError("not_in_review", "The run does not await a verdict.",
                           {"status": ticket["status"]})
        if run.get("handoff_reason") is not None:
            raise ApiError("handoff_exists", "The run was already handed off.")
        run = tx.update("runs", {"id": run["id"]}, {
            "handoff_reason": reason, "handed_off_by": principal.ref,
            "handed_off_at": tx.now})
        tx.append_event(ticket, "handed_off", run_id=run["id"],
                        detail={"reason": reason[:500]})
        return {"ticket": tickets.ticket_object(tx, ticket),
                "run": tickets.run_objects(tx, [run])[0]}
