"""WP-05: the /agents, /endpoints and prices endpoints of 5.7."""

from fastapi import APIRouter, Depends, Query

from clockwork import runtime
from clockwork.api.deps import get_principal
from clockwork.auth import Principal
from clockwork.schemas import (AgentCreateBody, AgentPatchBody,
                               EndpointCreateBody, EndpointPatchBody, PriceBody)
from clockwork.services import agents as service

router = APIRouter(prefix="/api/v1", tags=["agents"])


@router.get("/agents")
def list_agents(principal: Principal = Depends(get_principal),
                role: str | None = Query(None, pattern="^(worker|verifier|runner)$"),
                is_active: bool | None = None,
                limit: int = Query(50, ge=1, le=200), cursor: str | None = None) -> dict:
    return service.list_agents(runtime.get_store(), principal, role, is_active, limit, cursor)


@router.post("/agents", status_code=201)
def create_agent(body: AgentCreateBody, principal: Principal = Depends(get_principal)) -> dict:
    return service.create_agent(runtime.get_store(), principal, body.model_dump())


@router.get("/agents/{id_or_name}")
def get_agent(id_or_name: str, principal: Principal = Depends(get_principal)) -> dict:
    return service.get_agent(runtime.get_store(), principal, id_or_name)


@router.patch("/agents/{id_or_name}")
def patch_agent(id_or_name: str, body: AgentPatchBody,
                principal: Principal = Depends(get_principal)) -> dict:
    return service.patch_agent(runtime.get_store(), principal, id_or_name,
                               body.model_dump(exclude_unset=True))


@router.get("/endpoints")
def list_endpoints(principal: Principal = Depends(get_principal),
                   limit: int = Query(50, ge=1, le=200), cursor: str | None = None) -> dict:
    return service.list_endpoints(runtime.get_store(), principal, limit, cursor)


@router.post("/endpoints", status_code=201)
def create_endpoint(body: EndpointCreateBody, principal: Principal = Depends(get_principal)) -> dict:
    return service.create_endpoint(runtime.get_store(), principal, body.model_dump())


@router.get("/endpoints/{id_or_name}")
def get_endpoint(id_or_name: str, principal: Principal = Depends(get_principal)) -> dict:
    return service.get_endpoint(runtime.get_store(), principal, id_or_name)


@router.patch("/endpoints/{id_or_name}")
def patch_endpoint(id_or_name: str, body: EndpointPatchBody,
                   principal: Principal = Depends(get_principal)) -> dict:
    return service.patch_endpoint(runtime.get_store(), principal, id_or_name,
                                  body.model_dump(exclude_unset=True))


@router.get("/endpoints/{id_or_name}/prices")
def list_prices(id_or_name: str, principal: Principal = Depends(get_principal)) -> dict:
    return service.list_prices(runtime.get_store(), principal, id_or_name)


@router.put("/endpoints/{id_or_name}/prices")
def put_price(id_or_name: str, body: PriceBody,
              principal: Principal = Depends(get_principal)) -> dict:
    return service.put_price(runtime.get_store(), principal, id_or_name, body.model_dump())


@router.delete("/endpoints/{id_or_name}/prices/{price_id}")
def delete_price(id_or_name: str, price_id: str,
                 principal: Principal = Depends(get_principal)) -> dict:
    return service.delete_price(runtime.get_store(), principal, id_or_name, price_id)
