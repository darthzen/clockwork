"""WP-06: the global event feed of 5.9."""

from fastapi import APIRouter, Depends, Query

from clockwork import runtime
from clockwork.api.deps import get_principal
from clockwork.auth import Principal
from clockwork.services import events as service

router = APIRouter(prefix="/api/v1", tags=["events"])


@router.get("/events")
def list_events(principal: Principal = Depends(get_principal),
                after: str = Query("0", pattern="^(latest|[0-9]{1,18})$"),
                project_id: str | None = None,
                limit: int = Query(50, ge=1, le=200)) -> dict:
    return service.list_events(runtime.get_store(), principal, after,
                               project_id, limit)
