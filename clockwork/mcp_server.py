from contextlib import asynccontextmanager

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictInt, ValidationError

from clockwork import auth, runtime
from clockwork.errors import ApiError
from clockwork.services import events as event_service
from clockwork.services import projects as project_service
from clockwork.services import reports as report_service
from clockwork.schemas import (BlockBody, CheckResultBody, ClaimNextBody,
                               CommentBody, CompleteBody, FailBody, ReleaseBody,
                               TicketCreateBody, VerdictBody,
                               HandoffBody)
from clockwork.services import runs as run_service
from clockwork.services import signals as signal_service
from clockwork.services import tickets as ticket_service
from clockwork.services import users as user_service

mcp = MCPServer("clockwork")


def call(ctx: Context, fn, *args, **kwargs) -> dict:
    """Authenticate the tool call, run one service function, map ApiError to ToolError."""
    try:
        store = runtime.get_store()
        header = (ctx.headers or {}).get("authorization", "")
        principal = auth.principal_from_header(store, header)  # raises ApiError
        return fn(store, principal, *args, **kwargs)
    except ApiError as err:
        raise ToolError(f"{err.code}: {err.message}") from err


def _body(model, fields: dict) -> dict:
    """Drop the arguments left out, build the request model, return its dump."""
    data = {key: value for key, value in fields.items() if value is not None}
    try:
        return model(**data).model_dump()
    except ValidationError as err:
        entries = [{"field": ".".join(str(part) for part in e["loc"]),
                    "message": e["msg"]} for e in err.errors()]
        message = "The request is not valid: " + "; ".join(
            e["field"] + ": " + e["message"] for e in entries)
        raise ApiError("validation_failed", message, {"fields": entries}) from err


def _checked(store, principal, fn, model, fields: dict, *ids):
    return fn(store, principal, *ids, *_body(model, fields).values())


def _create_ticket(store, principal, project_id: str, fields: dict) -> dict:
    return ticket_service.create_ticket(store, principal, project_id,
                                        _body(TicketCreateBody, fields))


def _claim_next(store, principal, fields: dict) -> dict:
    out = _checked(store, principal, run_service.claim_next, ClaimNextBody, fields)
    return {"ticket": None, "run": None} if out is None else out


def _list_tickets(store, principal, limit, cursor, fields: dict) -> dict:
    filters: dict = {"statuses": fields["status"].split(",")
                     if fields["status"] else None}
    for key, value in (("priority", fields["priority"]), ("ready", fields["ready"]),
                       ("type", fields["type"]), ("label", fields["label"]),
                       ("project_id", fields["project_id"])):
        if value is not None:
            filters[key] = value
    return ticket_service.list_tickets(store, principal, filters, limit or 50, cursor)



@mcp.tool()
def whoami(ctx: Context) -> dict:
    """Return who you are: your principal, role and tier."""
    return call(ctx, user_service.me)


@mcp.tool()
def list_projects(ctx: Context, status: Literal["active", "paused", "archived"] | None = None) -> dict:
    """List the projects you can see."""
    return call(ctx, project_service.list_projects, status, 50, None)


@mcp.tool()
def list_tickets(ctx: Context, project_id: str | None = None, status: str | None = None,
                 type: str | None = None,
                 priority: Literal["urgent", "high", "medium", "low"] | None = None,
                 label: str | None = None, ready: bool | None = None,
                 limit: Annotated[int | None, Field(ge=1, le=200)] = None,
                 cursor: str | None = None) -> dict:
    """List tickets, newest first. Use ready=true to see only tickets that can be claimed."""
    return call(ctx, _list_tickets, limit, cursor, {"project_id": project_id, "status": status, "type": type, "priority": priority, "label": label, "ready": ready})


@mcp.tool()
def get_ticket(ticket_id: str, ctx: Context) -> dict:
    """Get one ticket with its acceptance criteria and every earlier run, check result and verdict."""
    return call(ctx, ticket_service.get_ticket, ticket_id)


@mcp.tool()
def create_ticket(project_id: str, title: str, acceptance_criteria: str, ctx: Context,
                  description: str | None = None, type: str | None = None,
                  priority: str | None = None, parent_id: str | None = None,
                  labels: list[str] | None = None, depends_on: list[str] | None = None,
                  machine_check_command: str | None = None) -> dict:
    """Create a new ticket, for example a follow-up or a sub-task. State how success is judged in acceptance_criteria."""
    return call(ctx, _create_ticket, project_id, {"title": title, "acceptance_criteria": acceptance_criteria, "description": description, "type": type, "priority": priority, "parent_id": parent_id, "labels": labels, "depends_on": depends_on, "machine_check_command": machine_check_command})


@mcp.tool()
def add_comment(ticket_id: str, body: str, ctx: Context) -> dict:
    """Add a comment to a ticket."""
    return call(ctx, _checked, ticket_service.add_comment, CommentBody, {"body": body}, ticket_id)




@mcp.tool()
def claim_next(ctx: Context, project_id: str | None = None, type: str | None = None,
               min_tier_at_least: int | None = None) -> dict:
    """Claim the most urgent ticket you are allowed to work. Returns the ticket and your run, or nulls when there is nothing to do."""
    return call(ctx, _claim_next, {"project_id": project_id, "type": type, "min_tier_at_least": min_tier_at_least})


@mcp.tool()
def claim_ticket(ticket_id: str, ctx: Context) -> dict:
    """Claim one specific open ticket."""
    return call(ctx, run_service.claim_ticket, ticket_id)


@mcp.tool()
def complete_run(run_id: str, result_summary: str, ctx: Context,
                 artifacts: list[dict] | None = None,
                 confidence: float | None = None) -> dict:
    """Report that your work on the run is finished. Describe what you did and where the result is. Give your confidence from 0 to 100 that the result meets the acceptance criteria, if you have one. An independent check decides whether it passes."""
    return call(ctx, _checked, run_service.complete_run, CompleteBody, {"result_summary": result_summary, "artifacts": artifacts, "confidence": confidence}, run_id)


@mcp.tool()
def fail_run(run_id: str, error: str, ctx: Context, result_summary: str | None = None) -> dict:
    """Report that you could not do the work, and why."""
    return call(ctx, _checked, run_service.fail_run, FailBody, {"error": error, "result_summary": result_summary}, run_id)


@mcp.tool()
def release_run(run_id: str, ctx: Context, reason: str | None = None) -> dict:
    """Give the ticket back without a result, for example when a tool or service is unavailable."""
    return call(ctx, _checked, run_service.release_run, ReleaseBody, {"reason": reason}, run_id)


@mcp.tool()
def block_ticket(ticket_id: str, reason: str, ctx: Context) -> dict:
    """Stop work on your ticket because it needs a person or another ticket first. Say exactly what is needed."""
    return call(ctx, _checked, ticket_service.block_ticket, BlockBody, {"reason": reason}, ticket_id)


@mcp.tool()
def list_runs(ctx: Context, ticket_id: str | None = None, agent_id: str | None = None,
              state: Literal["running", "completed", "failed", "released", "abandoned"] | None = None,
              awaiting: Literal["check", "verdict"] | None = None,
              limit: Annotated[int | None, Field(ge=1, le=200)] = None,
              cursor: str | None = None) -> dict:
    """List runs. Use awaiting=verdict or awaiting=check to find runs waiting for you."""
    return call(ctx, run_service.list_runs, ticket_id, None, agent_id, state, None, None, awaiting, limit or 50, cursor)


@mcp.tool()
def get_run(run_id: str, ctx: Context) -> dict:
    """Get one run with its result summary, artifacts, usage and signals."""
    return call(ctx, run_service.get_run, run_id)


@mcp.tool()
def record_check_result(run_id: str, exit_code: StrictInt, ctx: Context,
                        output_tail: str | None = None) -> dict:
    """Record the exit code of the machine check you executed for a run."""
    return call(ctx, _checked, signal_service.record_check_result, CheckResultBody, {"exit_code": exit_code, "output_tail": output_tail}, run_id)


@mcp.tool()
def record_verdict(run_id: str, passed: StrictBool, ctx: Context,
                   score: float | None = None,
                   notes: str | None = None) -> dict:
    """Record your independent verdict on a run: whether it meets the ticket's acceptance criteria. Leave score out to use the run's own confidence; give a score from 0 to 100 only when you have your own."""
    return call(ctx, _checked, signal_service.record_verdict, VerdictBody, {"passed": passed, "score": score, "notes": notes}, run_id)


@mcp.tool()
def hand_off_run(run_id: str, reason: str, ctx: Context) -> dict:
    """Hand a run you were asked to review to a person instead of deciding it yourself, and say why. The ticket stays in review and shows your reason."""
    return call(ctx, _checked, signal_service.hand_off, HandoffBody, {"reason": reason}, run_id)


@mcp.tool()
def get_cost_report(group_by: str, ctx: Context, date_from: str | None = None,
                    date_to: str | None = None, project_id: str | None = None) -> dict:
    """Get cost and quality figures grouped by the dimensions in group_by, for example "model"."""
    return call(ctx, report_service.cost_report, group_by, date_from, date_to, project_id, None, None, None, None)


@mcp.tool()
def list_events(ctx: Context, after: Annotated[int | None, Field(ge=0)] = None,
                project_id: str | None = None,
                limit: Annotated[int | None, Field(ge=1, le=200)] = None) -> dict:
    """List what changed since event number `after`."""
    return call(ctx, event_service.list_events, str(after or 0), project_id, limit or 50)


mcp_app = mcp.streamable_http_app(
    streamable_http_path="/",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


@asynccontextmanager
async def mcp_lifespan():
    """Entered by the FastAPI lifespan in clockwork/main.py; a mounted app's own lifespan never runs."""
    async with mcp.session_manager.run():
        yield


def build_mcp_app():
    """Return a NEW streamable-HTTP app; the session manager can be run once per app."""
    return mcp.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
