"""WP-06 services: tickets, comments and their events (5.4, 4.6 to 4.9)."""

from datetime import datetime, timezone

from clockwork import auth, ids
from clockwork.errors import ApiError
from clockwork import present
from clockwork.present import comment as present_comment, page, run as present_run, ticket as present_ticket, ts
from clockwork.services.projects import find_project, require_project

from clockwork.services.verification import rollup_verification


def creates_cycle(edges: list[tuple[str, str]], ticket_id: str, depends_on: list[str]) -> bool:
    """edges: every (ticket_id, depends_on_ticket_id) pair of the project, without this ticket's own."""
    graph: dict[str, list[str]] = {}
    for src, dst in edges:
        graph.setdefault(src, []).append(dst)
    stack, seen = list(depends_on), set()
    while stack:
        node = stack.pop()
        if node == ticket_id:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack.extend(graph.get(node, []))
    return False


def _validation(fields: list[tuple[str, str]]) -> None:
    raise ApiError("validation_failed", "The request is not valid.",
                   {"fields": [{"field": f, "message": m} for f, m in fields]})


def find_ticket(tx, value: str) -> dict | None:
    """2.2: a hyphenated value is a ref, matched by project key and number."""
    if "-" in value:
        key, _, num = value.rpartition("-")
        if not num.isascii() or not num.isdigit() or len(num) > 9:
            return None
        project = tx.get("projects", {"key": key})
        if project is None:
            return None
        return tx.get("tickets", {"project_id": project["id"], "number": int(num)})
    return tx.get("tickets", {"id": value})


def load_ticket(tx, principal, value: str, minimum: str,
                for_update: bool = False) -> dict:
    row = find_ticket(tx, value)
    if row is None:
        raise ApiError("not_found", "No such resource.")
    auth.require_project_role(tx, principal, row["project_id"], minimum)
    if for_update:
        row = tx.get("tickets", {"id": row["id"]}, for_update=True)
    return row


def ticket_object(tx, row: dict) -> dict:
    """5.2: the ticket object (no runs key) for one ticket row."""
    return _present_tickets(tx, [row])[0]


def run_objects(tx, rows: list[dict]) -> list[dict]:
    """5.5: run objects for run rows, in the given order. One extras,
    agents and projects lookup; one ticket fetch per distinct ticket."""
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
        out.append(present_run(r,
                               present.ticket_ref(project_keys[ticket["project_id"]],
                                                  ticket["number"]),
                               agent_names[r["agent_id"]],
                               extras[r["id"]]))
    return out


def _present_tickets(tx, rows: list[dict]) -> list[dict]:
    extras = tx.ticket_extras([r["id"] for r in rows])
    key_names = {p["id"]: p["key"] for p in tx.find("projects")}
    return [present_ticket(r, key_names[r["project_id"]], extras[r["id"]])
            for r in rows]


def _check_references(tx, project: dict, changes: dict) -> None:
    fields = []
    if "assignee_agent_id" in changes and changes["assignee_agent_id"] is not None:
        agent = tx.get("agents", {"id": changes["assignee_agent_id"]})
        if agent is None or agent["role"] != "worker":
            fields.append(("assignee_agent_id", "an agent with role worker"))
    if "parent_id" in changes and changes["parent_id"] is not None:
        parent = find_ticket(tx, changes["parent_id"])
        if parent is None or parent["project_id"] != project["id"]:
            fields.append(("parent_id", "a ticket of this project"))
    if "depends_on" in changes:
        bad = []
        for entry in changes["depends_on"]:
            row = find_ticket(tx, entry)
            if row is None or row["project_id"] != project["id"]:
                bad.append(entry)
        if bad:
            fields.append(("depends_on",
                           "tickets of this project: " + ", ".join(bad)))
    if fields:
        _validation(fields)


def create_ticket(store, principal, project, body: dict) -> dict:
    with store.transaction(principal.ref) as tx:
        if principal.kind == "agent":
            p = require_project(tx, principal, project, "viewer")
            if principal.row["role"] != "worker":
                raise ApiError("forbidden", "This needs the role worker.")
        else:
            p = require_project(tx, principal, project, "member")
        _check_references(tx, p, body)
        parent_id = (find_ticket(tx, body["parent_id"])["id"]
                     if body["parent_id"] is not None else None)
        depends_on = sorted({find_ticket(tx, entry)["id"]
                             for entry in body["depends_on"]})
        if p["status"] == "archived":
            raise ApiError("project_not_active", "The project is archived.",
                           {"status": "archived"})
        number = tx.next_ticket_number(p["id"])
        if principal.kind == "agent":
            # D25, D27 (4.8): a chat ticket, or one of a type the project
            # lists in record_only_types, records something rather than
            # holding work to judge, so it takes the project's verdict
            # default; every other type is forced true.
            record_only = (body["type"] == "chat"
                           or body["type"] in (p.get("record_only_types") or []))
            requires_verdict = (p["default_requires_verdict"]
                                if record_only else True)
            min_tier = p["default_min_tier"]
            max_attempts = p["default_max_attempts"]
        else:
            requires_verdict = body["requires_verdict"] if body["requires_verdict"] is not None \
                else p["default_requires_verdict"]
            min_tier = body["min_tier"] if body["min_tier"] is not None \
                else p["default_min_tier"]
            max_attempts = body["max_attempts"] if body["max_attempts"] is not None \
                else p["default_max_attempts"]
        labels = sorted(set(body["labels"]))
        row = tx.insert("tickets", {
            "id": ids.new_id(),
            "project_id": p["id"],
            "number": number,
            "title": body["title"],
            "description": body["description"],
            "acceptance_criteria": body["acceptance_criteria"],
            "type": body["type"],
            "status": "open",
            "priority": body["priority"],
            "assignee_agent_id": body["assignee_agent_id"],
            "parent_id": parent_id,
            "due_at": body["due_at"],
            "estimate": body["estimate"],
            "machine_check_command": body["machine_check_command"],
            "requires_verdict": requires_verdict,
            "min_tier": min_tier,
            "max_attempts": max_attempts,
            "metadata": body["metadata"],
        })
        tx.replace_labels(row["id"], labels)
        tx.replace_dependencies(row["id"], depends_on)
        tx.append_event(row, "created", detail={"status_to": "open"})
        return _present_tickets(tx, [row])[0]


def get_ticket(store, principal, ticket: str) -> dict:
    with store.transaction(principal.ref) as tx:
        row = load_ticket(tx, principal, ticket, "viewer")
        out = _present_tickets(tx, [row])[0]
        rows = tx.find("runs", {"ticket_id": row["id"]},
                       descending=False)
        out["runs"] = run_objects(tx, rows)
        return out


PATCHABLE = ("title", "description", "acceptance_criteria", "type", "priority",
             "assignee_agent_id",
             "parent_id", "due_at", "estimate",
             "machine_check_command", "requires_verdict", "min_tier",
             "max_attempts", "metadata")


def _project_of(tx, row: dict) -> dict:
    project = tx.get("projects", {"id": row["project_id"]})
    if project is None:
        raise ApiError("not_found", "No such resource.")
    return project


def _archived(tx, row: dict) -> None:
    if _project_of(tx, row)["status"] == "archived":
        raise ApiError("project_not_active", "The project is archived.",
                       {"status": "archived"})


def patch_ticket(store, principal, ticket, changes: dict) -> dict:
    with store.transaction(principal.ref) as tx:
        row = load_ticket(tx, principal, ticket, "member", for_update=True)
        _check_references(tx, _project_of(tx, row), changes)
        _archived(tx, row)
        extras = tx.ticket_extras([row["id"]])[row["id"]]
        updates: dict = {}
        event: dict = {}
        for field in PATCHABLE:
            if field not in changes:
                continue
            new = changes[field]
            if field == "parent_id" and new is not None:
                new = find_ticket(tx, new)["id"]
            if field == "due_at" and isinstance(new, datetime):
                new = new.astimezone(timezone.utc)
            if new != row[field]:
                updates[field] = new
                event[field] = [row[field], new]
        labels = sorted(set(changes["labels"])) if "labels" in changes else None
        if labels is not None and labels != extras["labels"]:
            event["labels"] = [extras["labels"], labels]
            tx.replace_labels(row["id"], labels)
        depends_on = (sorted({find_ticket(tx, t)["id"]
                              for t in changes["depends_on"]})
                      if "depends_on" in changes else None)
        if depends_on is not None and depends_on != extras["depends_on"]:
            if creates_cycle(tx.dependency_edges(row["project_id"], row["id"]),
                             row["id"], depends_on):
                raise ApiError("dependency_cycle", "The dependencies form a cycle.")
            event["depends_on"] = [extras["depends_on"], depends_on]
            tx.replace_dependencies(row["id"], depends_on)
        if "parent_id" in changes and changes["parent_id"] is not None:
            cursor = find_ticket(tx, changes["parent_id"])["id"]
            while cursor is not None:
                if cursor == row["id"]:
                    raise ApiError("dependency_cycle", "The dependencies form a cycle.")
                cursor = tx.get("tickets", {"id": cursor})["parent_id"]
        if not updates and not event:
            return _present_tickets(tx, [row])[0]
        row = tx.update("tickets", {"id": row["id"]}, updates)
        detail = {"changes": {f: [ts(o) if isinstance(o, datetime) else o,
                              ts(n) if isinstance(n, datetime) else n]
                             for f, (o, n) in event.items()}}
        tx.append_event(row, "updated", detail=detail)
        return _present_tickets(tx, [row])[0]



def list_tickets(store, principal, filters: dict, limit: int, cursor: str | None,
                 project: str | None = None) -> dict:
    with store.transaction(principal.ref) as tx:
        if project is not None:
            p = require_project(tx, principal, project, "viewer")
            filters["project_id"] = p["id"]
        else:
            filters["project_ids"] = (tx.visible_project_ids(principal.row)
                                      if principal.kind == "user" else None)
        if "project_id" in filters and filters["project_id"] is not None:
            p = find_project(tx, filters.pop("project_id"))
            if p is None:
                return {"items": [], "next_cursor": None}
            filters["project_id"] = p["id"]
        if "parent_id" in filters and filters["parent_id"] is not None:
            t = find_ticket(tx, filters.pop("parent_id"))
            if t is None:
                return {"items": [], "next_cursor": None}
            filters["parent_id"] = t["id"]
        rows = tx.find_tickets(filters, limit + 1, cursor)
        shown = _present_tickets(tx, rows[:limit])
        return page(rows[:limit + 1], limit,
                    lambda r: next(o for o in shown if o["id"] == r["id"]))


def add_comment(store, principal, ticket, body: str) -> dict:
    with store.transaction(principal.ref) as tx:
        minimum = "member" if principal.kind == "user" else "viewer"
        row = load_ticket(tx, principal, ticket, minimum, for_update=True)
        _archived(tx, row)
        comment = tx.insert("ticket_comments", {
            "id": ids.new_id(), "ticket_id": row["id"], "body": body})
        tx.append_event(row, "commented", detail={"comment_id": comment["id"]})
        return present_comment(comment)




def block_ticket(store, principal, ticket, reason: str, usage: dict | None) -> dict:
    """POST /tickets/{id}/block (5.4 line 99, 4.2, 4.7, 4.9). One transaction.
    A user needs member; an agent may block only the ticket it holds. The
    writes go in the order of sweep_once: run, ticket, roll-up, event."""
    from clockwork.services import runs as runs_service

    with store.transaction(principal.ref) as tx:
        row = load_ticket(tx, principal, ticket, "viewer", for_update=True)
        run = None
        if principal.kind == "agent":
            # 11.4: an agent may block only the ticket it holds, whatever the
            # status; it is never 409.
            if row["status"] == "in_progress":
                run = tx.get("runs", {"id": row["claimant_run_id"]},
                             for_update=True)
            if run is None or run["agent_id"] != principal.id:
                raise ApiError("forbidden", "The caller may not do this.")
        else:
            auth.require_project_role(tx, principal, row["project_id"], "member")
            # 4.7: ticket actions by people, in every status.
            _archived(tx, row)
        if row["status"] == "in_progress":
            if run is None:
                run = tx.get("runs", {"id": row["claimant_run_id"]},
                             for_update=True)
            if usage is not None:
                run = runs_service.apply_usage(tx, run, usage)
            run = tx.update("runs", {"id": run["id"]},
                            {"state": "released", "finished_at": tx.now,
                             "release_reason": "blocked: " + reason})
            updated = tx.update("tickets", {"id": row["id"]},
                                {"status": "blocked",
                                 "blocked_reason": reason,
                                 "claimant_run_id": None})
            rollup_verification(tx, updated, run)
            tx.append_event(updated, "blocked", run_id=run["id"],
                            detail={"reason": reason,
                                    "status_from": "in_progress",
                                    "status_to": "blocked"})
        elif row["status"] == "open":
            # the idle case: usage is ignored (5.4 line 144)
            updated = tx.update("tickets", {"id": row["id"]},
                                {"status": "blocked",
                                 "blocked_reason": reason})
            tx.append_event(updated, "blocked",
                            detail={"reason": reason,
                                    "status_from": "open",
                                    "status_to": "blocked"})
        else:
            raise ApiError("invalid_transition",
                           "The ticket is not in a status this action starts from.",
                           {"status": row["status"]})
        return ticket_object(tx, updated)


def _load_member_ticket(tx, principal, ticket: str,
                        from_statuses: tuple[str, ...]) -> tuple[dict, dict]:
    """unblock, cancel and reopen (4.2, 4.7, 4.9): member+ only, never an
    agent; the ticket is locked and the project is not archived."""
    row = load_ticket(tx, principal, ticket, "member", for_update=True)
    _archived(tx, row)
    if row["status"] not in from_statuses:
        raise ApiError("invalid_transition",
                       "The ticket is not in a status this action starts from.",
                       {"status": row["status"]})
    return row, {"status_from": row["status"]}


def unblock_ticket(store, principal, ticket) -> dict:
    """POST /tickets/{id}/unblock (5.4 line 100, 4.2): blocked -> open."""
    with store.transaction(principal.ref) as tx:
        row, detail = _load_member_ticket(tx, principal, ticket, ("blocked",))
        updated = tx.update("tickets", {"id": row["id"]},
                            {"status": "open", "blocked_reason": None})
        detail["status_to"] = "open"
        tx.append_event(updated, "unblocked", detail=detail)
        return ticket_object(tx, updated)


def cancel_ticket(store, principal, ticket) -> dict:
    """POST /tickets/{id}/cancel (5.4 line 101, 4.2): a running run becomes
    released; a run in any other state is not touched."""
    with store.transaction(principal.ref) as tx:
        row, detail = _load_member_ticket(
            tx, principal, ticket,
            ("open", "in_progress", "in_review", "blocked", "needs_human"))
        run_id = None
        if row["claimant_run_id"] is not None:
            run = tx.get("runs", {"id": row["claimant_run_id"]}, for_update=True)
            if run["state"] == "running":
                run = tx.update("runs", {"id": run["id"]},
                                {"state": "released", "finished_at": tx.now,
                                 "release_reason": "cancelled"})
                run_id = run["id"]
        updated = tx.update("tickets", {"id": row["id"]},
                            {"status": "cancelled", "claimant_run_id": None})
        if run_id is not None:
            rollup_verification(tx, updated, run)
        detail["status_to"] = "cancelled"
        tx.append_event(updated, "cancelled", run_id=run_id, detail=detail)
        return ticket_object(tx, updated)


def reopen_ticket(store, principal, ticket) -> dict:
    """POST /tickets/{id}/reopen (5.4 line 102, 4.2): the counters and
    completed_at are cleared, min_tier and started_at stay; no run is touched."""
    with store.transaction(principal.ref) as tx:
        row, detail = _load_member_ticket(tx, principal, ticket,
                                          ("done", "needs_human", "cancelled"))
        updated = tx.update("tickets", {"id": row["id"]},
                            {"status": "open", "attempt_count": 0,
                             "timeout_count": 0, "completed_at": None,
                             "claimant_run_id": None})
        detail["status_to"] = "open"
        tx.append_event(updated, "reopened", detail=detail)
        return ticket_object(tx, updated)


def list_comments(store, principal, ticket, limit: int, cursor: str | None) -> dict:
    with store.transaction(principal.ref) as tx:
        row = load_ticket(tx, principal, ticket, "viewer")
        rows = tx.find("ticket_comments", {"ticket_id": row["id"]},
                       limit=limit + 1, before=cursor)
        return page(rows, limit, present_comment)
