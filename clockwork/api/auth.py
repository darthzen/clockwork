"""WP-03: the /auth endpoints of 5.10."""

from fastapi import APIRouter, Depends, Query

from clockwork import runtime
from clockwork.api.deps import get_principal
from clockwork.auth import Principal
from clockwork.schemas import LoginBody, LogoutBody, TokenCreateBody
from clockwork.services import users as service

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/login")
def login(body: LoginBody) -> dict:
    return service.login(runtime.get_store(), body.email, body.password,
                         runtime.get_settings().session_ttl_hours)


@router.post("/logout")
def logout(body: LogoutBody, principal: Principal = Depends(get_principal)) -> dict:
    return service.logout(runtime.get_store(), principal)


@router.get("/me")
def me(principal: Principal = Depends(get_principal)) -> dict:
    return service.me(runtime.get_store(), principal)


@router.get("/tokens")
def list_tokens(principal: Principal = Depends(get_principal),
                limit: int = Query(50, ge=1, le=200), cursor: str | None = None,
                principal_ref: str | None = Query(None, alias="principal")) -> dict:
    return service.list_tokens(runtime.get_store(), principal, limit, cursor, principal_ref)


@router.post("/tokens", status_code=201)
def create_token(body: TokenCreateBody, principal: Principal = Depends(get_principal)) -> dict:
    return service.create_token(runtime.get_store(), principal, body.name,
                                body.expires_at, body.principal)


@router.delete("/tokens/{token_id}")
def revoke_token(token_id: str, principal: Principal = Depends(get_principal)) -> dict:
    return service.revoke_token(runtime.get_store(), principal, token_id)
