## 6. MCP Tools

The MCP endpoint lets a model read and act on tickets through tool calls
(D9). It is a second door onto the same service functions the REST API uses:
a tool never contains a rule of its own.

### 6.1 Server

The MCP server runs inside the main process, mounted at `/mcp/`, using the
Streamable HTTP transport in stateless mode. Clients must use the URL with
the trailing slash; `/mcp` answers with a redirect to it.

The official SDK renamed its server class in version 2. The class is
`MCPServer`, imported from `mcp.server`. The module `mcp.server.fastmcp` and
the name `FastMCP` do not exist in the pinned version (13.1); code that
imports them fails at start-up.

Reference code, file `clockwork/mcp_server.py`. Every SDK call in it was run
against the pinned SDK version. Service functions take the store and the
principal as their first two arguments (13.3).

```python
from contextlib import asynccontextmanager

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from clockwork import auth, runtime
from clockwork.errors import ApiError
from clockwork.services import tickets as ticket_service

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


@mcp.tool()
def add_comment(ticket_id: str, body: str, ctx: Context) -> dict:
    """Add a comment to a ticket."""
    return call(ctx, ticket_service.add_comment, ticket_id, body)


# ... one function per tool of 6.3, each a single call(...) line ...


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
```

In `clockwork/main.py` the FastAPI lifespan enters `mcp_lifespan()` and the
app mounts the MCP app with `app.mount("/mcp", mcp_app)`.

Rules:

- Tool functions are plain `def` functions. The SDK runs them in a worker thread, so they may call the synchronous service layer directly.
- The `ctx: Context` parameter is injected by the SDK and is not part of the tool's arguments.
- `mcp.session_manager` exists only after `streamable_http_app()` has been called, so the order in the reference code matters.
- DNS-rebinding protection is switched off because every tool call must carry a bearer token; host filtering belongs to the reverse proxy in front of the service.

### 6.2 Authentication and errors

- Every tool call carries `Authorization: Bearer <token>` as an HTTP header, the same token the REST API takes (11.2). Each call is authenticated on its own; there is no MCP session state.
- A tool acts as the token's principal and is subject to exactly the permissions of 11.4. A tool the principal may not use returns the `forbidden` error; tools are not hidden per role.
- A tool that succeeds returns the same JSON object as its REST endpoint.
- A tool that fails raises `ToolError` with the text `<code>: <message>`, using the codes of 2.7, for example `ticket_not_open: Ticket PRJ-007 is in_review.` The client receives a result marked as an error.
- Argument validation failures use the code `validation_failed`.

### 6.3 Tools

The tool name, argument names and docstring are exactly as written here. The
docstring is what the calling model reads. Arguments marked optional default
to `None` and are then left out of the service call.

| tool | arguments | REST equivalent | docstring |
|---|---|---|---|
| `whoami` | none | `GET /auth/me` | Return who you are: your principal, role and tier. |
| `list_projects` | `status` optional | `GET /projects` | List the projects you can see. |
| `list_tickets` | `project_id`, `status`, `type`, `priority`, `label`, `ready`, `limit`, `cursor`, all optional | `GET /tickets` | List tickets, newest first. Use ready=true to see only tickets that can be claimed. |
| `get_ticket` | `ticket_id` | `GET /tickets/{id}` | Get one ticket with its acceptance criteria and every earlier run, check result and verdict. |
| `create_ticket` | `project_id`, `title`, `acceptance_criteria`; optional `description`, `type`, `priority`, `parent_id`, `labels`, `depends_on`, `machine_check_command` | `POST /projects/{id}/tickets` | Create a new ticket, for example a follow-up or a sub-task. State how success is judged in acceptance_criteria. |
| `add_comment` | `ticket_id`, `body` | `POST /tickets/{id}/comments` | Add a comment to a ticket. |
| `claim_next` | `project_id`, `type`, `min_tier_at_least`, all optional | `POST /claims/next` | Claim the most urgent ticket you are allowed to work. Returns the ticket and your run, or nulls when there is nothing to do. |
| `claim_ticket` | `ticket_id` | `POST /tickets/{id}/claim` | Claim one specific open ticket. |
| `complete_run` | `run_id`, `result_summary`; optional `artifacts`, `confidence` | `POST /runs/{id}/complete` | Report that your work on the run is finished. Describe what you did and where the result is. Give your confidence from 0 to 100 that the result meets the acceptance criteria, if you have one. An independent check decides whether it passes. |
| `fail_run` | `run_id`, `error`; optional `result_summary` | `POST /runs/{id}/fail` | Report that you could not do the work, and why. |
| `release_run` | `run_id`; optional `reason` | `POST /runs/{id}/release` | Give the ticket back without a result, for example when a tool or service is unavailable. |
| `block_ticket` | `ticket_id`, `reason` | `POST /tickets/{id}/block` | Stop work on your ticket because it needs a person or another ticket first. Say exactly what is needed. |
| `list_runs` | `ticket_id`, `agent_id`, `state`, `awaiting`, `limit`, `cursor`, all optional | `GET /runs` | List runs. Use awaiting=verdict or awaiting=check to find runs waiting for you. |
| `get_run` | `run_id` | `GET /runs/{id}` | Get one run with its result summary, artifacts, usage and signals. |
| `record_check_result` | `run_id`, `exit_code`; optional `output_tail` | `POST /runs/{id}/check-result` | Record the exit code of the machine check you executed for a run. |
| `hand_off_run` | `run_id`, `reason` | `POST /runs/{id}/handoff` | Hand a run you were asked to review to a person instead of deciding it yourself, and say why. The ticket stays in review and shows your reason. |
| `record_verdict` | `run_id`, `passed`; optional `score`, `notes` | `POST /runs/{id}/verdict` | Record your independent verdict on a run: whether it meets the ticket's acceptance criteria. Leave score out to use the run's own confidence; give a score from 0 to 100 only when you have your own. |
| `get_cost_report` | `group_by`; optional `date_from`, `date_to`, `project_id` | `GET /reports/cost` | Get cost and quality figures grouped by the dimensions in group_by, for example "model". |
| `list_events` | `after`, `project_id`, `limit`, all optional | `GET /events` | List what changed since event number `after`. |

- `claim_next` returns `{"ticket": null, "run": null}` where the REST endpoint returns 204.
- `date_from` and `date_to` map to the REST parameters `from` and `to`.

### 6.4 What MCP deliberately leaves out

There is no heartbeat tool and no usage tool, and `complete_run`, `fail_run`
and `release_run` take no usage argument. A model does not know its own token
counts, cost, latency or generation ids, and it cannot send a heartbeat
while it is generating. Those belong to the harness, which uses the REST
endpoints of 5.5 (section 12). Token, user, agent, endpoint, price and
permission management are also REST-only.
