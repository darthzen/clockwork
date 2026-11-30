## 11. Authentication and Authorization

Multi-user in v1 (D4). Every request is made by a principal (2.6): a user or
an agent. Each agent has its own credential (D4).

### 11.1 Passwords

Reference code, file `clockwork/auth.py`. It was run against the pinned
`argon2-cffi` version.

```python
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
```

Login looks the user up by lowercased email. A missing user, a wrong
password and an inactive user all return the same 401 `invalid_credentials`.

### 11.2 Tokens and sessions

- A token is the string `cwk_` followed by 43 URL-safe characters. Only its sha256 hash is stored (3.6).
- Two kinds. A `session` token is created by login and expires `CLOCKWORK_SESSION_TTL_HOURS` (default 168, seven days) after creation; the expiry does not slide. An `api` token is created with `POST /auth/tokens` and expires only when an `expires_at` was given.
- REST and MCP requests send the token as `Authorization: Bearer <token>`.
- The web UI keeps its session token in a cookie named `cwk_session`, set with `HttpOnly`, `SameSite=Strict`, `Path=/`, a `Max-Age` equal to the session lifetime in seconds, and `Secure` when `CLOCKWORK_COOKIE_SECURE` is true. `SameSite=Strict` is the cross-site request protection: another site cannot make the browser send the cookie.
- A request is authenticated from the `Authorization` header when present, otherwise from the cookie.

Reference code for resolving the principal, same file:

```python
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
```

- `last_used_at` is refreshed at most once every five minutes per token, so authentication is a read on almost every request.
- An inactive agent still authenticates, so it can finish the runs it holds; it only loses the right to claim (4.6).
- Every service transaction after authentication uses `principal.ref` as its actor.

### 11.3 Roles and effective role

Roles in rising order: `none`, `viewer`, `member`, `admin`, `owner`. "`member`
or higher" is written `member+`.

A user has one global role (`users.role`). A row in `project_permissions`
is a grant and replaces the global role inside that one project, upward or
downward. A user whose global role is `owner` is `owner` in every project;
grants do not lower a global owner.

Reference code, file `clockwork/auth.py`:

```python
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
```

A project is visible to a user when the effective role is `viewer` or higher.
`none` hides it: every resource of the project answers 404, and lists,
reports and the event feed leave it out (D16). `tx.visible_project_ids`
(10.3) gives the list for a user; agents see all projects.

### 11.4 Who may do what

| action | a user needs | an agent needs |
|---|---|---|
| read a project and its tickets, comments, events, runs; include it in reports | `viewer+` in the project | nothing more; every agent may |
| read agents, endpoints, prices | any role | nothing more |
| create a ticket | `member+` | role `worker` |
| edit a ticket (`PATCH`) | `member+` | not allowed (D13) |
| comment | `member+` | nothing more |
| block an `open` ticket; unblock; cancel; reopen | `member+` | not allowed |
| block an `in_progress` ticket | `member+` | to be the run's agent |
| claim, claim next | not allowed (D9) | role `worker` |
| heartbeat, usage, complete, fail | not allowed | to be the run's agent |
| release a run | `member+` | to be the run's agent |
| record a check result | `member+` | role `runner` |
| record a verdict | `member+` | role `verifier` |
| re-queue verification of a run | `admin+` | not allowed |
| edit or archive a project; manage its permissions | `admin+` | not allowed |
| create a project; create or edit agents, endpoints, prices | global `admin+` | not allowed |
| manage users and tokens | see 11.5 | not allowed |

"`member+`" and "`admin+`" in the user column always mean the effective role
in the project the resource belongs to.

A worker cannot record signals at all, and a runner or verifier never owns a
run, so no agent can pass judgment on its own work. The explicit
`self_verification` check of 4.4 states the D6 rule on its own and keeps it
true if roles ever change.

### 11.5 Users and tokens

Users:

| rule | detail |
|---|---|
| who creates users | global `admin+`. An admin can create users with role `none`, `viewer` or `member`. Only an owner can create an `admin` or `owner` |
| who changes `role` or `is_active` | an owner can change anyone. An admin can change users whose current role is below `admin`, and only to a role below `admin` |
| what a user changes on their own record | `display_name`, and `password` when `current_password` is correct |
| password reset by someone else | global `admin+`, under the same limits as a role change; `current_password` is not needed |
| last owner | a change that would leave no active user with the global role `owner` is 409 `last_owner` |
| deactivation | setting `is_active` to false makes every token of the user invalid at once (11.2) |

Tokens:

| rule | detail |
|---|---|
| create for yourself | any user: `POST /auth/tokens` without `principal`. Kind `api` |
| create for an agent | global `admin+`: `principal` is `agent:` plus the agent id |
| create for another user | never, by anyone. Nobody can mint a credential that acts as another person |
| list | your own by default. `?principal=agent:<id>` needs global `admin+`. `?principal=user:<id>` for another user needs global `owner` |
| revoke | your own; an agent's with global `admin+`; another user's with global `owner`. Revoking sets `revoked_at` and never deletes the row |
| agents | an agent cannot create, list or revoke tokens |

### 11.6 Bootstrap

A new database has no users, and creating a user needs an admin. So at
start-up, after migrations, the service runs this once:

- when the `users` table is empty and both `CLOCKWORK_BOOTSTRAP_EMAIL` and `CLOCKWORK_BOOTSTRAP_PASSWORD` are set, it inserts one active user with that email, that password (hashed), display name `Owner` and global role `owner`, with actor `system`;
- in every other case it does nothing.

The two variables can be removed after the first start. The password must
satisfy 2.10; if it does not, the service logs the reason and exits.
