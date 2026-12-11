"""WP-08: the claim endpoints and the run lifecycle of 5.5."""

from fastapi import APIRouter, Depends, Query, Response

from clockwork import runtime
from clockwork.api.deps import get_principal
from clockwork.auth import Principal
from clockwork.schemas import (CheckResultBody, ClaimNextBody, CompleteBody,
                               EmptyBody, FailBody, HeartbeatBody,
                               ReleaseBody, RunUsageBody, VerdictBody,
                               HandoffBody)
from clockwork.services import runs as service
from clockwork.services import signals as signal_service

router = APIRouter(prefix="/api/v1", tags=["runs"])

RUN_STATE = r"^(running|completed|failed|released|abandoned)$"
VERIFICATION_STATE = r"^(pending|verified|failed|not_applicable)$"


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


@router.get("/runs")
def list_runs(principal: Principal = Depends(get_principal),
              ticket_id: str | None = None,
              project_id: str | None = None,
              agent_id: str | None = None,
              state: str | None = Query(None, pattern=RUN_STATE),
              verification_state: str | None = Query(None,
                                                     pattern=VERIFICATION_STATE),
              mismatch: bool | None = None,
              awaiting: str | None = Query(None, pattern="^(check|verdict)$"),
              limit: int = Query(50, ge=1, le=200),
              cursor: str | None = None) -> dict:
    return service.list_runs(runtime.get_store(), principal,
                             ticket_id, project_id, agent_id, state,
                             verification_state, mismatch, awaiting, limit, cursor)


@router.get("/runs/{run_id}")
def get_run(run_id: str, principal: Principal = Depends(get_principal)) -> dict:
    return service.get_run(runtime.get_store(), principal, run_id)


@router.post("/runs/{run_id}/heartbeat")
def heartbeat(run_id: str, body: HeartbeatBody,
              principal: Principal = Depends(get_principal)) -> dict:
    return service.heartbeat(runtime.get_store(), principal, run_id,
                             body.model_dump()["usage"])


@router.post("/runs/{run_id}/usage")
def report_usage(run_id: str, body: RunUsageBody,
                 principal: Principal = Depends(get_principal)) -> dict:
    return service.report_usage(runtime.get_store(), principal, run_id,
                                body.model_dump()["usage"])


@router.post("/runs/{run_id}/complete")
def complete_run(run_id: str, body: CompleteBody,
                 principal: Principal = Depends(get_principal)) -> dict:
    d = body.model_dump()
    return service.complete_run(runtime.get_store(), principal, run_id,
                                d["result_summary"], d["artifacts"], d["usage"],
                                d["confidence"])


@router.post("/runs/{run_id}/fail")
def fail_run(run_id: str, body: FailBody,
             principal: Principal = Depends(get_principal)) -> dict:
    d = body.model_dump()
    return service.fail_run(runtime.get_store(), principal, run_id,
                            d["error"], d["result_summary"], d["usage"])


@router.post("/runs/{run_id}/release")
def release_run(run_id: str, body: ReleaseBody,
                principal: Principal = Depends(get_principal)) -> dict:
    return service.release_run(runtime.get_store(), principal, run_id,
                               body.model_dump()["reason"],
                               body.model_dump()["usage"])


@router.post("/runs/{run_id}/check-result", status_code=201)
def check_result(run_id: str, body: CheckResultBody,
                 principal: Principal = Depends(get_principal)) -> dict:
    d = body.model_dump()
    return signal_service.record_check_result(runtime.get_store(), principal, run_id,
                                       d["exit_code"], d["output_tail"])


@router.post("/runs/{run_id}/verdict", status_code=201)
def verdict(run_id: str, body: VerdictBody,
            principal: Principal = Depends(get_principal)) -> dict:
    return signal_service.record_verdict(runtime.get_store(), principal, run_id,
                                  body.passed, body.score, body.notes)


@router.post("/runs/{run_id}/handoff")
def handoff(run_id: str, body: HandoffBody,
            principal: Principal = Depends(get_principal)) -> dict:
    return signal_service.hand_off(runtime.get_store(), principal, run_id, body.reason)


@router.post("/runs/{run_id}/verify")
def verify_run(run_id: str, body: EmptyBody,
               principal: Principal = Depends(get_principal)) -> dict:
    return service.verify_run(runtime.get_store(), principal, run_id)
