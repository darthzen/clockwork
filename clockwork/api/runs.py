"""WP-08: the claim endpoints of 5.5."""

from fastapi import APIRouter, Depends, Response

from clockwork import runtime
from clockwork.api.deps import get_principal
from clockwork.auth import Principal
from clockwork.schemas import ClaimNextBody, EmptyBody
from clockwork.services import runs as service

router = APIRouter(prefix="/api/v1", tags=["runs"])


@router.post("/tickets/{ticket}/claim", status_code=201)
def claim_ticket(ticket: str, body: EmptyBody,
                 principal: Principal = Depends(get_principal)) -> dict:
    return service.claim_ticket(runtime.get_store(), principal, ticket)


@router.post("/claims/next")
def claim_next(body: ClaimNextBody,
               principal: Principal = Depends(get_principal)):
    out = service.claim_next(runtime.get_store(), principal,
                             body.project_id, body.type, body.min_tier_at_least)
    if out is None:
        return Response(status_code=204)
    return out
