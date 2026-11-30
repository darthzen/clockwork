import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()   # argon2id with the library defaults


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def new_token() -> str:
    return "cwk_" + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


from dataclasses import dataclass
from datetime import timedelta

from clockwork.errors import ApiError


@dataclass
class Principal:
    kind: str        # "user" or "agent"
    id: str
    ref: str         # the principal reference of 2.6
    row: dict        # the users row or the agents row
    token_id: str


def principal_from_token(store, token: str) -> Principal:
    denied = ApiError("unauthenticated", "A valid token is required.")
    with store.transaction("system") as tx:
        record = tx.get("api_tokens", {"token_hash": hash_token(token)})
        if record is None or record["revoked_at"] is not None:
            raise denied
        if record["expires_at"] is not None and record["expires_at"] <= tx.now:
            raise denied
        kind, _, ident = record["principal"].partition(":")
        row = tx.get("users" if kind == "user" else "agents", {"id": ident})
        if row is None or (kind == "user" and not row["is_active"]):
            raise denied
        last_used = record["last_used_at"]
        if last_used is None or tx.now - last_used > timedelta(minutes=5):
            tx.update("api_tokens", {"id": record["id"]}, {"last_used_at": tx.now})
        return Principal(kind, ident, record["principal"], row, record["id"])


def principal_from_header(store, header: str) -> Principal:
    if not header.lower().startswith("bearer "):
        raise ApiError("unauthenticated", "A valid token is required.")
    return principal_from_token(store, header[7:].strip())


RANK = {"none": 0, "viewer": 1, "member": 2, "admin": 3, "owner": 4}


def effective_role(tx, user: dict, project_id: str) -> str:
    if user["role"] == "owner":
        return "owner"
    grant = tx.get("project_permissions", {"project_id": project_id, "user_id": user["id"]})
    return grant["role"] if grant is not None else user["role"]


def require_project_role(tx, principal: Principal, project_id: str, minimum: str) -> None:
    """Raise unless the principal may act at `minimum` level in the project.

    Agents pass only for minimum == "viewer": agents read everything (D13)
    and get their write rights from their agent role, checked by the caller.
    """
    if principal.kind == "agent":
        if minimum != "viewer":
            raise ApiError("forbidden", "Agents cannot do this.")
        return
    role = effective_role(tx, principal.row, project_id)
    if RANK[role] < RANK["viewer"]:
        raise ApiError("not_found", "No such resource.")   # hidden project (D16)
    if RANK[role] < RANK[minimum]:
        raise ApiError("forbidden", f"This needs the role {minimum} in the project.")


def require_global_role(principal: Principal, minimum: str) -> None:
    if principal.kind != "user" or RANK[principal.row["role"]] < RANK[minimum]:
        raise ApiError("forbidden", f"This needs the global role {minimum}.")
