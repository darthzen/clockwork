"""WP-12: the cost-performance report of 9.1-9.3."""

from fastapi import APIRouter, Depends, Query

from clockwork import runtime
from clockwork.api.deps import get_principal
from clockwork.auth import Principal
from clockwork.services import reports as service

router = APIRouter(prefix="/api/v1", tags=["reports"])


@router.get("/reports/cost")
def cost_report(principal: Principal = Depends(get_principal),
                group_by: str = Query(...),
                from_: str | None = Query(None, alias="from"),
                to: str | None = None,
                project_id: str | None = None,
                agent_id: str | None = None,
                endpoint_id: str | None = None,
                model: str | None = None,
                type_: str | None = Query(None, alias="type")) -> dict:
    return service.cost_report(runtime.get_store(), principal, group_by,
                               from_, to, project_id, agent_id,
                               endpoint_id, model, type_)


@router.get("/reports/reconciliation")
def reconciliation_report(principal: Principal = Depends(get_principal),
                          period: str | None = None) -> dict:
    return service.reconciliation_report(runtime.get_store(),
                                         runtime.get_provider(),
                                         principal, period)
