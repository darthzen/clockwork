"""WP-04 services: projects and permissions (5.3, 11.3)."""

from clockwork import auth, ids
from clockwork.errors import ApiError
from clockwork.present import page, permission, project
from clockwork.store import UniqueViolation


def find_project(tx, id_or_key: str) -> dict | None:
    if len(id_or_key) <= 10:
        return tx.get("projects", {"key": id_or_key})
    return tx.get("projects", {"id": id_or_key})


def require_project(tx, principal, id_or_key: str, minimum: str) -> dict:
    row = find_project(tx, id_or_key)
    if row is None:
        raise ApiError("not_found", "No such resource.")
    auth.require_project_role(tx, principal, row["id"], minimum)
    return row


def list_projects(store, principal, status: str | None, limit: int, cursor: str | None) -> dict:
    with store.transaction(principal.ref) as tx:
        where = {"status": status} if status is not None else None
        if principal.kind == "user":
            visible = set(tx.visible_project_ids(principal.row))
        else:
            visible = None
        rows = tx.find("projects", where, before=cursor)
        if visible is not None:
            rows = [r for r in rows if r["id"] in visible]
        return page(rows[:limit + 1], limit, project)


def create_project(store, principal, key: str, name: str, description: str,
                   default_requires_verdict: bool, default_min_tier: int,
                   default_max_attempts: int) -> dict:
    with store.transaction(principal.ref) as tx:
        auth.require_global_role(principal, "admin")
        try:
            row = tx.insert("projects", {
                "id": ids.new_id(),
                "key": key,
                "name": name,
                "description": description,
                "default_requires_verdict": default_requires_verdict,
                "default_min_tier": default_min_tier,
                "default_max_attempts": default_max_attempts,
            })
        except UniqueViolation:
            raise ApiError("key_taken", "A project with this key already exists.") from None
        tx.insert("project_permissions", {
            "project_id": row["id"],
            "user_id": principal.id,
            "role": "owner",
        })
        return project(row)


def get_project(store, principal, project_id: str) -> dict:
    with store.transaction(principal.ref) as tx:
        row = require_project(tx, principal, project_id, "viewer")
        return project(row)


def patch_project(store, principal, project_id: str, changes: dict) -> dict:
    with store.transaction(principal.ref) as tx:
        p = require_project(tx, principal, project_id, "admin")
        values = {}
        if "name" in changes:
            values["name"] = changes["name"]
        if "description" in changes:
            values["description"] = changes["description"]
        if "status" in changes:
            values["status"] = changes["status"]
        if "default_requires_verdict" in changes:
            values["default_requires_verdict"] = changes["default_requires_verdict"]
        if "default_min_tier" in changes:
            values["default_min_tier"] = changes["default_min_tier"]
        if "default_max_attempts" in changes:
            values["default_max_attempts"] = changes["default_max_attempts"]
        if "record_only_types" in changes:
            values["record_only_types"] = sorted(set(changes["record_only_types"]))
        if "ai_review" in changes:
            rules = {}
            for type_, rule in sorted(changes["ai_review"].items()):
                reviewer = tx.get("agents", {"name": rule["reviewer"]})
                if reviewer is None or reviewer["role"] != "verifier":
                    raise ApiError("validation_failed",
                                   "An AI reviewer must be a verifier agent.",
                                   {"fields": ["ai_review"], "type": type_,
                                    "reviewer": rule["reviewer"]})
                rules[type_] = {"reviewer": rule["reviewer"],
                                "human_at_or_below": float(rule["human_at_or_below"])}
            values["ai_review"] = rules
        row = tx.update("projects", {"id": p["id"]}, values)
        return project(row)


def delete_project(store, principal, project_id: str) -> dict:
    with store.transaction(principal.ref) as tx:
        p = require_project(tx, principal, project_id, "admin")
        row = tx.update("projects", {"id": p["id"]}, {"status": "archived"})
        return project(row)


def list_permissions(store, principal, project_id: str) -> dict:
    with store.transaction(principal.ref) as tx:
        p = require_project(tx, principal, project_id, "admin")
        rows = tx.find("project_permissions", {"project_id": p["id"]},
                       order_by="user_id", descending=False)
        return {"items": [permission(r) for r in rows]}


def put_permission(store, principal, project_id: str, user_id: str, role: str) -> dict:
    with store.transaction(principal.ref) as tx:
        p = require_project(tx, principal, project_id, "admin")
        target = tx.get("users", {"id": user_id})
        if target is None:
            raise ApiError("not_found", "No such resource.")
        caller_role = auth.effective_role(tx, principal.row, p["id"])
        if auth.RANK[role] > auth.RANK[caller_role]:
            raise ApiError("forbidden", "This needs a higher role in the project.")
        existing = tx.get("project_permissions", {"project_id": p["id"], "user_id": user_id})
        if existing is not None and auth.RANK[existing["role"]] > auth.RANK[caller_role]:
            raise ApiError("forbidden", "This needs a higher role in the project.")
        if existing is not None:
            row = tx.update("project_permissions",
                            {"project_id": p["id"], "user_id": user_id}, {"role": role})
        else:
            row = tx.insert("project_permissions", {
                "project_id": p["id"],
                "user_id": user_id,
                "role": role,
            })
        return permission(row)


def delete_permission(store, principal, project_id: str, user_id: str) -> dict:
    with store.transaction(principal.ref) as tx:
        p = require_project(tx, principal, project_id, "admin")
        row = tx.get("project_permissions", {"project_id": p["id"], "user_id": user_id})
        if row is None:
            raise ApiError("not_found", "No such resource.")
        caller_role = auth.effective_role(tx, principal.row, p["id"])
        if auth.RANK[row["role"]] > auth.RANK[caller_role]:
            raise ApiError("forbidden", "This needs a higher role in the project.")
        tx.delete("project_permissions", {"project_id": p["id"], "user_id": user_id})
        return {"deleted": True}


def my_role(store, principal, project_id: str) -> str:
    with store.transaction(principal.ref) as tx:
        p = require_project(tx, principal, project_id, "viewer")
        return auth.effective_role(tx, principal.row, p["id"])
