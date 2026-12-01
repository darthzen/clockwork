"""WP-06 services: the event feed (5.9) and per-ticket events (5.4)."""

from clockwork import auth
from clockwork.errors import ApiError
from clockwork.present import event as present_event, page, ticket_ref as ref_of
from clockwork.services.projects import find_project
from clockwork.services.tickets import find_ticket, load_ticket


def _present_events(tx, rows: list[dict]) -> list[dict]:
    tickets: dict[str, dict] = {}
    for row in rows:
        if row["ticket_id"] not in tickets:
            tickets[row["ticket_id"]] = tx.get("tickets", {"id": row["ticket_id"]})
    keys = {p["id"]: p["key"] for p in tx.find("projects")}
    out = []
    for r in rows:
        t = tickets[r["ticket_id"]]
        out.append(present_event(r, ref_of(keys[t["project_id"]], t["number"])))
    return out


def list_events(store, principal, after: str, project_id: str | None,
                limit: int) -> dict:
    with store.transaction(principal.ref) as tx:
        if after == "latest":
            return {"items": [], "next_after": tx.max_event_seq()}
        project_ids = (tx.visible_project_ids(principal.row)
                       if principal.kind == "user" else None)
        if project_id is not None:
            project = find_project(tx, project_id)
            if project is None or (project_ids is not None
                                   and project["id"] not in project_ids):
                return {"items": [], "next_after": int(after)}
            project_ids = [project["id"]]
        rows = tx.events_after(int(after), project_ids, limit)
        next_after = rows[-1]["seq"] if rows else int(after)
        return {"items": _present_events(tx, rows), "next_after": next_after}


def list_ticket_events(store, principal, ticket: str, limit: int,
                       cursor: int | None) -> dict:
    with store.transaction(principal.ref) as tx:
        row = load_ticket(tx, principal, ticket, "viewer")
        rows = tx.find("ticket_events", {"ticket_id": row["id"]},
                       order_by="seq", limit=limit + 1, before=cursor)
        if len(rows) > limit:
            items, next_cursor = rows[:limit], str(rows[limit - 1]["seq"])
        else:
            items, next_cursor = rows, None
        return {"items": _present_events(tx, items), "next_cursor": next_cursor}
