"""WP-03 services: login, tokens and users (11.1, 11.2, 11.5, 11.6)."""

import logging
from datetime import timedelta

from clockwork import auth, ids
from clockwork.config import ConfigError
from clockwork.errors import ApiError
from clockwork.present import agent, page, token, ts, user
from clockwork.store import UniqueViolation

ROLES = ("none", "viewer", "member", "admin", "owner")


def login(store, email: str, password: str, ttl_hours: int) -> dict:
    with store.transaction("system") as tx:
        row = tx.get("users", {"email": email.lower()})
        if row is None or not row["is_active"] or not auth.verify_password(row["password_hash"], password):
            raise ApiError("invalid_credentials", "Email or password is wrong.")
        tx.actor = "user:" + row["id"]
        tok = auth.new_token()
        record = tx.insert("api_tokens", {
            "id": ids.new_id(),
            "token_hash": auth.hash_token(tok),
            "kind": "session",
            "principal": "user:" + row["id"],
            "name": "",
            "expires_at": tx.now + timedelta(hours=ttl_hours),
        })
        return {"token": tok, "expires_at": ts(record["expires_at"]), "user": user(row)}


def logout(store, principal) -> dict:
    with store.transaction(principal.ref) as tx:
        tx.update("api_tokens", {"id": principal.token_id}, {"revoked_at": tx.now})
    return {"ok": True}


def me(store, principal) -> dict:
    if principal.kind == "user":
        return {"principal": principal.ref, "user": user(principal.row), "agent": None}
    with store.transaction(principal.ref) as tx:
        name = None
        if principal.row["endpoint_id"] is not None:
            ep = tx.get("model_endpoints", {"id": principal.row["endpoint_id"]})
            name = ep["name"] if ep is not None else None
        return {"principal": principal.ref, "user": None, "agent": agent(principal.row, name)}


def _parse_principal(value: str) -> tuple[str, str]:
    kind, sep, ident = value.partition(":")
    if not sep or not ident or kind not in ("user", "agent"):
        raise ApiError("validation_failed", "principal must be user:<id> or agent:<id>.",
                       {"fields": [{"field": "principal", "message": "malformed principal"}]})
    return kind, ident


def create_token(store, principal, name: str, expires_at, principal_ref: str | None) -> dict:
    with store.transaction(principal.ref) as tx:
        if principal.kind == "agent":
            raise ApiError("forbidden", "Agents cannot create tokens.")
        if principal_ref is None or principal_ref == principal.ref:
            kind, ident = "user", principal.id
        elif principal_ref.startswith("user:"):
            raise ApiError("forbidden", "A user cannot create a token for another user.")
        elif principal_ref.startswith("agent:"):
            ident = principal_ref[6:]
            if tx.get("agents", {"id": ident}) is None:
                raise ApiError("not_found", "No such resource.")
            auth.require_global_role(principal, "admin")
            kind = "agent"
        else:
            raise ApiError("validation_failed", "principal must be user:<id> or agent:<id>.",
                           {"fields": [{"field": "principal", "message": "malformed principal"}]})
        tok = auth.new_token()
        record = tx.insert("api_tokens", {
            "id": ids.new_id(),
            "token_hash": auth.hash_token(tok),
            "kind": "api",
            "principal": kind + ":" + ident,
            "name": name,
            "expires_at": expires_at,
        })
        return {"token": tok, "record": token(record)}


def list_tokens(store, principal, limit: int, cursor: str | None, principal_ref: str | None) -> dict:
    with store.transaction(principal.ref) as tx:
        if principal.kind == "agent":
            raise ApiError("forbidden", "Agents cannot list tokens.")
        if principal_ref is None:
            where = {"principal": principal.ref}
        else:
            kind, ident = _parse_principal(principal_ref)
            if kind == "agent":
                auth.require_global_role(principal, "admin")
            elif ident != principal.id:
                auth.require_global_role(principal, "owner")
            where = {"principal": kind + ":" + ident}
        rows = tx.find("api_tokens", where, limit=limit + 1, before=cursor)
        return page(rows, limit, token)


def revoke_token(store, principal, token_id: str) -> dict:
    with store.transaction(principal.ref) as tx:
        record = tx.get("api_tokens", {"id": token_id})
        if record is None:
            raise ApiError("not_found", "No such resource.")
        if principal.kind == "agent":
            raise ApiError("forbidden", "Agents cannot revoke tokens.")
        kind, _, ident = record["principal"].partition(":")
        if kind == "agent":
            auth.require_global_role(principal, "admin")
        elif kind == "user" and ident != principal.id:
            auth.require_global_role(principal, "owner")
        if record["revoked_at"] is None:
            tx.update("api_tokens", {"id": token_id}, {"revoked_at": tx.now})
        return {"revoked": True}


def list_users(store, principal, limit: int, cursor: str | None) -> dict:
    with store.transaction(principal.ref) as tx:
        auth.require_global_role(principal, "admin")
        rows = tx.find("users", limit=limit + 1, before=cursor)
        return page(rows, limit, user)


def get_user(store, principal, user_id: str) -> dict:
    with store.transaction(principal.ref) as tx:
        row = tx.get("users", {"id": user_id})
        if row is None:
            raise ApiError("not_found", "No such resource.")
        if user_id != principal.id:
            auth.require_global_role(principal, "admin")
        return user(row)


def create_user(store, principal, email: str, display_name: str, password: str, role: str) -> dict:
    with store.transaction(principal.ref) as tx:
        auth.require_global_role(principal, "admin")
        if role in ("admin", "owner"):
            auth.require_global_role(principal, "owner")
        try:
            row = tx.insert("users", {
                "id": ids.new_id(),
                "email": email.lower(),
                "display_name": display_name,
                "password_hash": auth.hash_password(password),
                "role": role,
                "is_active": True,
            })
        except UniqueViolation:
            raise ApiError("email_taken", "A user with this email already exists.") from None
        return user(row)


def _may_change(tx, principal, target: dict, role: str | None, is_active: bool | None) -> None:
    """11.5 limits for changing role or is_active. Raises 403 or 409."""
    caller_rank = auth.RANK[principal.row["role"]] if principal.kind == "user" else auth.RANK["none"]
    if caller_rank < auth.RANK["admin"]:
        raise ApiError("forbidden", "This needs the global role admin.")
    if caller_rank < auth.RANK["owner"]:
        if role is not None and role not in ROLES[:3]:
            raise ApiError("forbidden", "An admin can only set a role below admin.")
        if auth.RANK[target["role"]] >= auth.RANK["admin"]:
            raise ApiError("forbidden", "An admin cannot change an admin or owner.")
    demotes = (role is not None and role != target["role"]) or (is_active is False)
    if demotes and target["role"] == "owner" and target["is_active"] and tx.count_active_owners() == 1:
        raise ApiError("last_owner", "The last active owner cannot be demoted or deactivated.")


def patch_user(store, principal, user_id: str, changes: dict) -> dict:
    with store.transaction(principal.ref) as tx:
        target = tx.get("users", {"id": user_id})
        if target is None:
            raise ApiError("not_found", "No such resource.")
        self = principal.kind == "user" and principal.id == user_id
        caller_rank = auth.RANK[principal.row["role"]] if principal.kind == "user" else auth.RANK["none"]
        if not self and caller_rank < auth.RANK["admin"]:
            raise ApiError("forbidden", "This needs the global role admin.")
        if not self and caller_rank < auth.RANK["owner"] and auth.RANK[target["role"]] >= auth.RANK["admin"]:
            raise ApiError("forbidden", "An admin cannot change an admin or owner.")
        if "role" in changes or "is_active" in changes:
            _may_change(tx, principal, target, changes.get("role"), changes.get("is_active"))
        values = {}
        if "display_name" in changes:
            values["display_name"] = changes["display_name"]
        if "password" in changes:
            if self:
                if "current_password" not in changes or not auth.verify_password(
                        target["password_hash"], changes["current_password"]):
                    raise ApiError("validation_failed", "The current password is wrong.",
                                   {"fields": [{"field": "current_password", "message": "required and correct"}]})
            values["password_hash"] = auth.hash_password(changes["password"])
        if "role" in changes:
            values["role"] = changes["role"]
        if "is_active" in changes:
            values["is_active"] = changes["is_active"]
        row = tx.update("users", {"id": user_id}, values)
        return user(row)


def bootstrap(store, settings) -> None:
    """11.6: create the first owner when the users table is empty."""
    if not (settings.bootstrap_email and settings.bootstrap_password):
        return
    with store.transaction("system") as tx:
        if tx.find("users", limit=1):
            return
        password = settings.bootstrap_password
        if not (12 <= len(password) <= 200):
            logging.getLogger("clockwork").error(
                "CLOCKWORK_BOOTSTRAP_PASSWORD must be 12 to 200 characters, got %d", len(password))
            raise ConfigError("CLOCKWORK_BOOTSTRAP_PASSWORD must be 12 to 200 characters")
        tx.insert("users", {
            "id": ids.new_id(),
            "email": settings.bootstrap_email.lower(),
            "display_name": "Owner",
            "password_hash": auth.hash_password(password),
            "role": "owner",
            "is_active": True,
        })
