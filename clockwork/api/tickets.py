"""WP-06: the ticket endpoints of 5.4."""

from fastapi import APIRouter, Depends, Query

from clockwork import runtime
from clockwork.api.deps import get_principal
from clockwork.auth import Principal
from clockwork.schemas import (BlockBody, CommentBody, EmptyBody,
                             TicketCreateBody, TicketPatchBody)
from clockwork.services import events as events_service
from clockwork.services import tickets as service
from clockwork.schemas import (LABEL_PATTERN, PRIORITY_PATTERN, TYPE_PATTERN)

router = APIRouter(prefix="/api/v1", tags=["tickets"])

STATUS_PATTERN = r"^(open|in_progress|in_review|blocked|done|needs_human|cancelled)(,(open|in_progress|in_review|blocked|done|needs_human|cancelled))*$"


@router.post("/projects/{project}/tickets", status_code=201)
def create_ticket(project: str, body: TicketCreateBody,
                  principal: Principal = Depends(get_principal)) -> dict:
    return service.create_ticket(runtime.get_store(), principal, project,
                                 body.model_dump())


@router.get("/tickets/{ticket}")
def get_ticket(ticket: str, principal: Principal = Depends(get_principal)) -> dict:
    return service.get_ticket(runtime.get_store(), principal, ticket)


@router.patch("/tickets/{ticket}")
def patch_ticket(ticket: str, body: TicketPatchBody,
                 principal: Principal = Depends(get_principal)) -> dict:
    return service.patch_ticket(runtime.get_store(), principal, ticket,
                                body.model_dump(exclude_unset=True))


@router.get("/projects/{project}/tickets")
def list_project_tickets(project: str,
                         principal: Principal = Depends(get_principal),
                         status: str | None = Query(None, pattern=STATUS_PATTERN),
                         priority: str | None = Query(None, pattern=PRIORITY_PATTERN),
                         ready: bool | None = None,
                         type_: str | None = Query(None, alias="type",
                                                   pattern=TYPE_PATTERN),
                         label: str | None = Query(None, pattern=LABEL_PATTERN),
                         assignee_agent_id: str | None = None,
                         parent_id: str | None = None,
                         limit: int = Query(50, ge=1, le=200),
                         cursor: str | None = None) -> dict:
    filters: dict = {"statuses": status.split(",") if status else None}
    for key, value in (("priority", priority), ("ready", ready), ("type", type_),
                       ("label", label), ("assignee_agent_id", assignee_agent_id),
                       ("parent_id", parent_id)):
        if value is not None:
            filters[key] = value
    return service.list_tickets(runtime.get_store(), principal, filters, limit,
                                cursor, project=project)


@router.get("/tickets")
def list_tickets(principal: Principal = Depends(get_principal),
                 status: str | None = Query(None, pattern=STATUS_PATTERN),
                 priority: str | None = Query(None, pattern=PRIORITY_PATTERN),
                 ready: bool | None = None,
                 type_: str | None = Query(None, alias="type",
                                           pattern=TYPE_PATTERN),
                 label: str | None = Query(None, pattern=LABEL_PATTERN),
                 assignee_agent_id: str | None = None,
                 parent_id: str | None = None,
                 project_id: str | None = None,
                 limit: int = Query(50, ge=1, le=200),
                 cursor: str | None = None) -> dict:
    filters: dict = {"statuses": status.split(",") if status else None}
    for key, value in (("priority", priority), ("ready", ready), ("type", type_),
                       ("label", label), ("assignee_agent_id", assignee_agent_id),
                       ("parent_id", parent_id), ("project_id", project_id)):
        if value is not None:
            filters[key] = value
    return service.list_tickets(runtime.get_store(), principal, filters, limit,
                                cursor)


@router.post("/tickets/{ticket}/comments", status_code=201)
def add_comment(ticket: str, body: CommentBody,
                principal: Principal = Depends(get_principal)) -> dict:
    return service.add_comment(runtime.get_store(), principal, ticket, body.body)


@router.get("/tickets/{ticket}/comments")
def list_comments(ticket: str,
                  principal: Principal = Depends(get_principal),
                  limit: int = Query(50, ge=1, le=200),
                  cursor: str | None = None) -> dict:
    return service.list_comments(runtime.get_store(), principal, ticket,
                                 limit, cursor)


@router.post("/tickets/{ticket}/block", status_code=200)
def block_ticket(ticket: str, body: BlockBody,
                 principal: Principal = Depends(get_principal)) -> dict:
    return service.block_ticket(runtime.get_store(), principal, ticket,
                                body.reason, body.model_dump()["usage"])


@router.post("/tickets/{ticket}/unblock", status_code=200)
def unblock_ticket(ticket: str, body: EmptyBody,
                   principal: Principal = Depends(get_principal)) -> dict:
    return service.unblock_ticket(runtime.get_store(), principal, ticket)


@router.post("/tickets/{ticket}/cancel", status_code=200)
def cancel_ticket(ticket: str, body: EmptyBody,
                  principal: Principal = Depends(get_principal)) -> dict:
    return service.cancel_ticket(runtime.get_store(), principal, ticket)


@router.post("/tickets/{ticket}/reopen", status_code=200)
def reopen_ticket(ticket: str, body: EmptyBody,
                  principal: Principal = Depends(get_principal)) -> dict:
    return service.reopen_ticket(runtime.get_store(), principal, ticket)


@router.get("/tickets/{ticket}/events")
def list_ticket_events(ticket: str,
                       principal: Principal = Depends(get_principal),
                       limit: int = Query(50, ge=1, le=200),
                       cursor: int | None = Query(None, ge=0)) -> dict:
    return events_service.list_ticket_events(runtime.get_store(), principal,
                                             ticket, limit, cursor)
