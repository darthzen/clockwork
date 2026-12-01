from clockwork import auth, canonical
from clockwork.services.costs import compute_costs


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

from clockwork import canonical, ids, present
from clockwork.errors import ApiError
from clockwork.services import tickets
from clockwork.services.projects import require_project


def run_objects(tx, rows: list[dict]) -> list[dict]:
    """5.5: run objects for run rows, in order. One extras, agents and
    projects lookup; one ticket fetch per distinct ticket."""
    extras = tx.run_extras([r["id"] for r in rows])
    agent_names = {a["id"]: a["name"] for a in tx.find("agents")}
    project_keys = {p["id"]: p["key"] for p in tx.find("projects")}
    tickets_by_id: dict = {}
    for r in rows:
        if r["ticket_id"] not in tickets_by_id:
            tickets_by_id[r["ticket_id"]] = tx.get("tickets", {"id": r["ticket_id"]})
    out = []
    for r in rows:
        ticket = tickets_by_id[r["ticket_id"]]
        out.append(present.run(r,
                               present.ticket_ref(project_keys[ticket["project_id"]],
                                                  ticket["number"]),
                               agent_names[r["agent_id"]],
                               extras[r["id"]]))
    return out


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
        "parameters_hash": canonical.parameters_hash(agent["parameters"]),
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
            "run": run_objects(tx, [run])[0]}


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
            project = require_project(tx, principal, project_id, "viewer")
        row = tx.select_next_ticket(agent, project["id"] if project else None,
                                    ticket_type, min_tier_at_least)
        if row is None:
            return None
        return _start_run(tx, row, agent)
