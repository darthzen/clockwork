"""WP-03: the /users endpoints of 5.10."""

from fastapi import APIRouter, Depends, Query

from clockwork import runtime
from clockwork.api.deps import get_principal
from clockwork.auth import Principal
from clockwork.schemas import UserCreateBody, UserPatchBody
from clockwork.services import users as service

router = APIRouter(prefix="/api/v1/users", tags=["users"])


@router.get("")
def list_users(principal: Principal = Depends(get_principal),
               limit: int = Query(50, ge=1, le=200), cursor: str | None = None) -> dict:
    return service.list_users(runtime.get_store(), principal, limit, cursor)


@router.post("", status_code=201)
def create_user(body: UserCreateBody, principal: Principal = Depends(get_principal)) -> dict:
    return service.create_user(runtime.get_store(), principal, body.email,
                               body.display_name, body.password, body.role)


@router.get("/{user_id}")
def get_user(user_id: str, principal: Principal = Depends(get_principal)) -> dict:
    return service.get_user(runtime.get_store(), principal, user_id)


@router.patch("/{user_id}")
def patch_user(user_id: str, body: UserPatchBody,
               principal: Principal = Depends(get_principal)) -> dict:
    return service.patch_user(runtime.get_store(), principal, user_id,
                              body.model_dump(exclude_unset=True))
