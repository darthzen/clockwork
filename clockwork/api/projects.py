"""WP-04: the /projects endpoints of 5.3."""

from fastapi import APIRouter, Body, Depends, Query

from clockwork import runtime
from clockwork.api.deps import get_principal
from clockwork.auth import Principal
from clockwork.schemas import PermissionBody, ProjectCreateBody, ProjectPatchBody
from clockwork.services import projects as service

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


@router.get("")
def list_projects(principal: Principal = Depends(get_principal),
                  status: str | None = Query(None, pattern="^(active|paused|archived)$"),
                  limit: int = Query(50, ge=1, le=200), cursor: str | None = None) -> dict:
    return service.list_projects(runtime.get_store(), principal, status, limit, cursor)


@router.post("", status_code=201)
def create_project(body: ProjectCreateBody, principal: Principal = Depends(get_principal)) -> dict:
    return service.create_project(runtime.get_store(), principal, body.key, body.name,
                                  body.description, body.default_requires_verdict,
                                  body.default_min_tier, body.default_max_attempts)


@router.get("/{project_id}")
def get_project(project_id: str, principal: Principal = Depends(get_principal)) -> dict:
    return service.get_project(runtime.get_store(), principal, project_id)


@router.patch("/{project_id}")
def patch_project(project_id: str, principal: Principal = Depends(get_principal),
                  body: ProjectPatchBody = Body(default=None)) -> dict:
    return service.patch_project(runtime.get_store(), principal, project_id,
                                 body.model_dump(exclude_unset=True) if body is not None else {})


@router.delete("/{project_id}")
def delete_project(project_id: str, principal: Principal = Depends(get_principal)) -> dict:
    return service.delete_project(runtime.get_store(), principal, project_id)


@router.get("/{project_id}/permissions")
def list_permissions(project_id: str, principal: Principal = Depends(get_principal)) -> dict:
    return service.list_permissions(runtime.get_store(), principal, project_id)


@router.put("/{project_id}/permissions/{user_id}")
def put_permission(project_id: str, user_id: str, principal: Principal = Depends(get_principal),
                   body: PermissionBody = Body(default=None)) -> dict:
    role = body.role if body is not None else None
    return service.put_permission(runtime.get_store(), principal, project_id, user_id, role)


@router.delete("/{project_id}/permissions/{user_id}")
def delete_permission(project_id: str, user_id: str,
                      principal: Principal = Depends(get_principal)) -> dict:
    return service.delete_permission(runtime.get_store(), principal, project_id, user_id)
