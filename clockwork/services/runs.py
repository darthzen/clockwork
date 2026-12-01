from clockwork import auth, canonical, present
from clockwork.services.costs import compute_costs
from clockwork import ids
from clockwork.errors import ApiError
from clockwork.services import tickets
from clockwork.present import generation as present_generation
from clockwork.present import page
from clockwork.services.projects import find_project
from clockwork.services.verification import rollup_verification


def apply_usage(tx, run: dict, usage: dict) -> dict:
    """Merge a usage report into a run (8.1). Ticket and run must be locked (4.9)."""
    changes: dict = {}

    # rule 1: each present member replaces the stored value; absent or None leaves it.
    for key, column in (
        ("model_requested", "model_requested"),
        ("model_used", "model_used_reported"),
        ("latency_ms", "latency_ms"),
        ("inference_time_s", "inference_time_s"),
        ("rounds", "rounds"),
        ("cost_reported_usd", "cost_reported_usd"),
    ):
        if usage.get(key) is not None:
            changes[column] = usage[key]
    tokens = usage.get("tokens")
    if isinstance(tokens, dict):
        for key, column in (
            ("input", "tokens_input"),
            ("output", "tokens_output"),
            ("cache_read", "tokens_cache_read"),
        ):
            if tokens.get(key) is not None:
                changes[column] = tokens[key]

    # rule 3: parameters changed -> normalize and rehash.
    if usage.get("parameters") is not None:
        changes["parameters"] = canonical.normalize(usage["parameters"])
        changes["parameters_hash"] = canonical.parameters_hash(usage["parameters"])

    # rule 2: new generation ids are inserted as pending; existing ones ignored.
    # The ids are added in the order the caller sent them.
    generation_ids = usage.get("generation_ids")
    if generation_ids:
        tx.add_generations(run["id"], generation_ids)

    # rule 4: recompute the cost columns on the merged row.
    merged = {**run, **changes}
    endpoint = tx.get("model_endpoints", {"id": run["endpoint_id"]})
    price = tx.get("model_prices", {
        "endpoint_id": run["endpoint_id"],
        "model": merged["model_used_reported"] or merged["model_requested"],
    })
    changes.update(compute_costs(merged, endpoint, price))
    return tx.update("runs", {"id": run["id"]}, changes)


def _start_run(tx, ticket: dict, agent: dict) -> dict:
    """4.6: the ticket row is locked; the run is inserted and the ticket updated."""
    endpoint = tx.get("model_endpoints", {"id": agent["endpoint_id"]})
    run = tx.insert("runs", {
        "id": ids.new_id(),
        "ticket_id": ticket["id"],
        "agent_id": agent["id"],
        "endpoint_id": agent["endpoint_id"],
        "tier": agent["tier"],
        "state": "running",
        "acceptance_criteria": ticket["acceptance_criteria"],
        "machine_check_command": ticket["machine_check_command"],
        "requires_verdict": ticket["requires_verdict"],
        "model_requested": agent["model"],
        "model_used": agent["model"],
        "parameters": agent["parameters"],
        "parameters_hash": agent["parameters_hash"],
        "last_heartbeat_at": tx.now,
        "started_at": tx.now,
        "verification_state": ("pending" if endpoint["provider_api"] == "openrouter"
                               else "not_applicable"),
    })
    changes = {"status": "in_progress", "claimant_run_id": run["id"]}
    if ticket["started_at"] is None:
        changes["started_at"] = tx.now
    updated = tx.update("tickets", {"id": ticket["id"]}, changes)
    tx.append_event(ticket, "claimed", run_id=run["id"],
                    detail={"agent_id": agent["id"],
                            "status_from": "open",
                            "status_to": "in_progress"})
    return {"ticket": tickets.ticket_object(tx, updated),
            "run": tickets.run_objects(tx, [run])[0]}


def claim_ticket(store, principal, ticket: str) -> dict:
    """POST /tickets/{id}/claim (5.5, 4.6). The guard order is fixed (2.7)."""
    with store.transaction(principal.ref) as tx:
        # The ticket is found and locked first (2.7). For a USER the project
        # check must be the 404 of D16, not the 403 of a role check, so the
        # role is checked by hand here instead of inside load_ticket.
        found = tickets.find_ticket(tx, ticket)
        if found is None:
            raise ApiError("not_found", "No such resource.")
        if principal.kind == "user":
            role = auth.effective_role(tx, principal.row, found["project_id"])
            if auth.RANK[role] < auth.RANK["viewer"]:
                # D16: a user below viewer in this project cannot see it
                raise ApiError("not_found", "No such resource.")   # hidden project (D16)
        row = tx.get("tickets", {"id": found["id"]}, for_update=True)
        if principal.kind != "agent" or principal.row.get("role") != "worker":
            raise ApiError("forbidden", "The caller may not do this.")
        agent = tx.get("agents", {"id": principal.id})
        if row["assignee_agent_id"] not in (None, agent["id"]):
            raise ApiError("not_assignee", "The ticket is assigned to another agent.")
        if agent["tier"] < row["min_tier"]:
            raise ApiError("tier_too_low", "The agent's tier is below the ticket's minimum.",
                           {"min_tier": row["min_tier"], "agent_tier": agent["tier"]})
        if not agent["is_active"]:
            raise ApiError("agent_inactive", "The agent is not active.")
        project = tx.get("projects", {"id": row["project_id"]})
        if project["status"] != "active":
            raise ApiError("project_not_active", "The project is not active.",
                           {"status": project["status"]})
        if row["status"] != "open":
            raise ApiError("ticket_not_open", "The ticket is not open.",
                           {"status": row["status"]})
        unmet = tx.unmet_dependencies(row["id"])
        if unmet:
            key_names = {p["id"]: p["key"] for p in tx.find("projects")}
            raise ApiError("dependencies_unmet", "The ticket's dependencies are not done.",
                           {"unmet": [present.ticket_ref(key_names[u["project_id"]],
                                                         u["number"]) for u in unmet]})
        return _start_run(tx, row, agent)


def claim_next(store, principal, project_id: str | None, ticket_type: str | None,
               min_tier_at_least: int | None) -> dict | None:
    """POST /claims/next (5.5, 4.6). None when nothing is eligible."""
    if principal.kind != "agent" or principal.row.get("role") != "worker":
        raise ApiError("forbidden", "The caller may not do this.")
    with store.transaction(principal.ref) as tx:
        agent = tx.get("agents", {"id": principal.id})
        if not agent["is_active"]:
            raise ApiError("agent_inactive", "The agent is not active.")
        project = None
        if project_id is not None:
            project = find_project(tx, project_id)
            if project is None:
                return None   # a filter naming no project matches nothing (5.5)
        row = tx.select_next_ticket(agent, project["id"] if project else None,
                                    ticket_type, min_tier_at_least)
        if row is None:
            return None
        return _start_run(tx, row, agent)

# --- B2: read runs, heartbeat, usage, release (5.5, 4.9, 8.1, 8.5) -----------

RUN_STATES = ("running", "completed", "failed", "released", "abandoned")
VERIFICATION_STATES = ("pending", "verified", "failed", "not_applicable")


def _load_run_locked(tx, run_id: str, principal, minimum: str,
                     for_update: bool = True) -> tuple[dict, dict]:
    """4.9: the run is read without a lock for its ticket_id, then the ticket
    is locked, then the run is read again with a lock and only that row is used.
    minimum is the caller's right, checked before anything in the run is used.
    For a USER the project check is the 404 of D16 (a hidden project), so the
    role is checked by hand here, as in claim_ticket; agents pass minimum
    "viewer" (D13) and get their write rights from the caller. for_update=False
    reads both rows without a lock: a reader must not wait behind heartbeats
    (4.9: locks are for transactions that change)."""
    row = tx.get("runs", {"id": run_id})
    if row is None:
        raise ApiError("not_found", "No such resource.")
    ticket = (tx.get("tickets", {"id": row["ticket_id"]}, for_update=True)
              if for_update else tx.get("tickets", {"id": row["ticket_id"]}))
    if principal.kind == "agent":
        if minimum != "viewer":
            raise ApiError("forbidden", "Agents cannot do this.")
    else:
        role = auth.effective_role(tx, principal.row, ticket["project_id"])
        if auth.RANK[role] < auth.RANK["viewer"]:
            raise ApiError("not_found", "No such resource.")   # hidden project (D16)
        if auth.RANK[role] < auth.RANK[minimum]:
            raise ApiError("forbidden", f"This needs the role {minimum} in the project.")
    run = (tx.get("runs", {"id": run_id}, for_update=True)
           if for_update else tx.get("runs", {"id": run_id}))
    return ticket, run


def _is_run_agent(principal, run: dict) -> bool:
    return principal.kind == "agent" and principal.id == run["agent_id"]


def get_run(store, principal, run_id: str) -> dict:
    """GET /runs/{id} (5.5 line 154): the run object plus generations last."""
    with store.transaction(principal.ref) as tx:
        ticket, run = _load_run_locked(tx, run_id, principal, "viewer",
                                       for_update=False)
        out = tickets.run_objects(tx, [run])[0]
        gens = tx.find("run_generations", {"run_id": run["id"]}, order_by="id",
                       descending=False)
        out["generations"] = [present_generation(g) for g in gens]
        return out


def list_runs(store, principal, ticket_id: str | None, project_id: str | None,
              agent_id: str | None, state: str | None,
              verification_state: str | None, mismatch: bool | None,
              awaiting: str | None,
              limit: int, cursor: str | None,
              project_ids: list[str] | None = None) -> dict:
    """GET /runs (5.5 line 153): runs of projects the caller can see, id desc."""
    with store.transaction(principal.ref) as tx:
        filters: dict = {}
        if ticket_id is not None:
            t = tickets.find_ticket(tx, ticket_id)
            if t is not None:
                filters["ticket_id"] = t["id"]
            else:
                return {"items": [], "next_cursor": None}
        if project_id is not None:
            p = find_project(tx, project_id)
            if p is not None:
                filters["project_id"] = p["id"]
            else:
                return {"items": [], "next_cursor": None}
        if agent_id == "me":
            if principal.kind == "agent":
                filters["agent_id"] = principal.id
            else:
                return {"items": [], "next_cursor": None}
        elif agent_id is not None:
            filters["agent_id"] = agent_id
        if state is not None:
            filters["state"] = state
        if verification_state is not None:
            filters["verification_state"] = verification_state
        if mismatch is not None:
            filters["mismatch"] = mismatch
        if awaiting is not None:
            filters["awaiting"] = awaiting
        if project_ids is not None:
            filters["project_ids"] = project_ids
        elif principal.kind == "user":
            filters["project_ids"] = tx.visible_project_ids(principal.row)
        rows = tx.find_runs(filters, limit=limit + 1, before=cursor)
        extra = len(rows) > limit
        page_rows = rows[:limit]
        objects = tickets.run_objects(tx, page_rows)
        next_cursor = page_rows[-1]["id"] if extra else None
        return {"items": objects, "next_cursor": next_cursor}


def heartbeat(store, principal, run_id: str, usage: dict | None) -> dict:
    """POST /runs/{id}/heartbeat (5.5 line 155, 4.7). Only the run's agent;
    a running run; sets last_heartbeat_at and merges usage; no event."""
    with store.transaction(principal.ref) as tx:
        ticket, run = _load_run_locked(tx, run_id, principal, "viewer")
        if not _is_run_agent(principal, run):
            raise ApiError("forbidden", "The caller may not do this.")
        if run["state"] != "running":
            raise ApiError("run_not_running", "The run is not running.",
                           {"state": run["state"]})
        if usage is not None:
            run = apply_usage(tx, run, usage)
        tx.update("runs", {"id": run["id"]}, {"last_heartbeat_at": tx.now})
        return {"ok": True}


def report_usage(store, principal, run_id: str, usage: dict) -> dict:
    """POST /runs/{id}/usage (5.5 line 156, 8.5). Only the run's agent; every
    state; the roll-up runs again when the run is not running."""
    with store.transaction(principal.ref) as tx:
        ticket, run = _load_run_locked(tx, run_id, principal, "viewer")
        if not _is_run_agent(principal, run):
            raise ApiError("forbidden", "The caller may not do this.")
        run = apply_usage(tx, run, usage)
        if run["state"] != "running":
            run = rollup_verification(tx, ticket, run)
        return tickets.run_objects(tx, [run])[0]


def complete_run(store, principal, run_id: str, result_summary: str,
                 artifacts: list | None, usage: dict | None) -> dict:
    """POST /runs/{id}/complete (5.5 line 157, 4.2, 4.3, 4.4). Only the run's
    agent; a running run; the done rule lives in signals."""
    from clockwork.services import signals as signal_service
    with store.transaction(principal.ref) as tx:
        ticket, run = _load_run_locked(tx, run_id, principal, "viewer")
        if not _is_run_agent(principal, run):
            raise ApiError("forbidden", "The caller may not do this.")
        if run["state"] != "running":
            raise ApiError("run_not_running", "The run is not running.",
                           {"state": run["state"]})
        if usage is not None:
            run = apply_usage(tx, run, usage)
        values = {"state": "completed", "finished_at": tx.now,
                  "success_claimed": True, "result_summary": result_summary}
        if artifacts is not None:
            values["artifacts"] = artifacts
        run = tx.update("runs", {"id": run["id"]}, values)
        ticket = tx.update("tickets", {"id": ticket["id"]},
                           {"status": "in_review"})
        run = rollup_verification(tx, ticket, run)
        outcome, ticket, escalated_to = signal_service.evaluate_signals(tx, ticket, run)
        tx.append_event(ticket, "run_completed", run_id=run["id"],
                        detail={"status_from": "in_progress",
                                "status_to": ticket["status"]})
        run = tx.get("runs", {"id": run["id"]})
        return {"ticket": tickets.ticket_object(tx, ticket),
                "run": tickets.run_objects(tx, [run])[0]}


def fail_run(store, principal, run_id: str, error: str,
             result_summary: str | None, usage: dict | None) -> dict:
    """POST /runs/{id}/fail (5.5 line 158, 4.4). Only the run's agent; a
    running run; the counting and escalation live in signals."""
    from clockwork.services import signals as signal_service
    with store.transaction(principal.ref) as tx:
        ticket, run = _load_run_locked(tx, run_id, principal, "viewer")
        if not _is_run_agent(principal, run):
            raise ApiError("forbidden", "The caller may not do this.")
        if run["state"] != "running":
            raise ApiError("run_not_running", "The run is not running.",
                           {"state": run["state"]})
        min_tier_before = ticket["min_tier"]
        if usage is not None:
            run = apply_usage(tx, run, usage)
        values = {"state": "failed", "finished_at": tx.now,
                  "success_claimed": False, "error": error}
        if result_summary is not None:
            values["result_summary"] = result_summary
        run = tx.update("runs", {"id": run["id"]}, values)
        updated, escalated_to = signal_service.count_failure(tx, ticket)
        run = rollup_verification(tx, updated, run)
        tx.append_event(updated, "run_failed", run_id=run["id"],
                        detail={"error": error,
                                "status_from": "in_progress",
                                "status_to": updated["status"],
                                "attempt_count": updated["attempt_count"]})
        if escalated_to is not None:
            tx.append_event(updated, "escalated", run_id=run["id"],
                            detail={"min_tier_from": min_tier_before,
                                    "min_tier_to": escalated_to})
        return {"ticket": tickets.ticket_object(tx, updated),
                "run": tickets.run_objects(tx, [run])[0]}


def release_run(store, principal, run_id: str, reason: str | None,
                usage: dict | None) -> dict:
    """POST /runs/{id}/release (5.5 line 157, 4.3, 4.7). The run's agent or a
    member of the project; the writes go in the order of sweep_once."""
    with store.transaction(principal.ref) as tx:
        ticket, run = _load_run_locked(tx, run_id, principal, "viewer")
        if principal.kind == "agent":
            if not _is_run_agent(principal, run):
                raise ApiError("forbidden", "The caller may not do this.")
        else:
            auth.require_project_role(tx, principal, ticket["project_id"], "member")
        if run["state"] != "running":
            raise ApiError("run_not_running", "The run is not running.",
                           {"state": run["state"]})
        if usage is not None:
            run = apply_usage(tx, run, usage)
        run = tx.update("runs", {"id": run["id"]},
                        {"state": "released", "finished_at": tx.now,
                         "release_reason": reason})
        updated = tx.update("tickets", {"id": ticket["id"]},
                            {"status": "open", "claimant_run_id": None})
        run = rollup_verification(tx, updated, run)
        tx.append_event(updated, "released", run_id=run["id"],
                        detail={"reason": reason,
                                "status_from": ticket["status"],
                                "status_to": "open"})
        return {"ticket": tickets.ticket_object(tx, updated),
                "run": tickets.run_objects(tx, [run])[0]}


def verify_run(store, principal, run_id: str) -> dict:
    """POST /runs/{id}/verify (5.5 line 199, 11.4 line 163). Admin of the
    run's project; every state; re-queues failed generations and rolls the
    verification up again. No event of its own; no call to the provider."""
    with store.transaction(principal.ref) as tx:
        ticket, run = _load_run_locked(tx, run_id, principal, "admin")
        tx.requeue_failed_generations(run["id"])
        run = rollup_verification(tx, ticket, run)
        return tickets.run_objects(tx, [run])[0]
