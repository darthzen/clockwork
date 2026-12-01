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
