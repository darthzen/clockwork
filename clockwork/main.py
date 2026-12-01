import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from clockwork import runtime
from clockwork.jobs import start_jobs
from clockwork.api.agents import router as agents_router
from clockwork.api.auth import router as auth_router
from clockwork.api.health import router as health_router
from clockwork.api.projects import router as projects_router
from clockwork.api.tickets import router as tickets_router
from clockwork.api.events import router as events_router
from clockwork.api.runs import router as runs_router
from clockwork.api.reports import router as reports_router
from clockwork.api.users import router as users_router
from clockwork.config import Settings
from clockwork.provider import OpenRouterClient
from clockwork.errors import ApiError, error_response
from clockwork.services import users as user_service
from clockwork.mcp_server import build_mcp_app, mcp_lifespan
from starlette.staticfiles import StaticFiles
from clockwork.ui.routes import router as ui_router
from pathlib import Path
from clockwork.store.postgres import PostgresStore


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings.from_env()

    store = PostgresStore(settings.database_url, settings.db_pool_min,
                          settings.db_pool_max)
    try:
        store.migrate()
        user_service.bootstrap(store, settings)
    except BaseException:
        store.close()
        raise
    runtime.configure(store, OpenRouterClient(settings.openrouter_base_url), settings)
    try:
        async with mcp_lifespan():
            stop = threading.Event()
            threads = []
            if settings.jobs_enabled:
                threads = start_jobs(store, runtime.get_provider(), settings, stop)
            try:
                yield
            finally:
                stop.set()
                for thread in threads:
                    thread.join(timeout=5)
    finally:
        store.close()


def create_app() -> FastAPI:
    app = FastAPI(title="Clockwork", openapi_url="/api/v1/openapi.json",
                  docs_url="/api/v1/docs", redoc_url=None, lifespan=lifespan)

    @app.exception_handler(ApiError)
    def on_api_error(request: Request, err: ApiError):
        return error_response(err.code, err.message, err.details)

    @app.exception_handler(RequestValidationError)
    def on_validation_error(request: Request, err: RequestValidationError):
        errors = err.errors()
        if any(e["type"] == "json_invalid" for e in errors):
            return error_response("invalid_json", "The request body is not valid JSON.")
        fields = [{"field": ".".join(str(part) for part in e["loc"][1:]) or str(e["loc"][0]),
                   "message": e["msg"]} for e in errors]
        return error_response("validation_failed", "The request is not valid.", {"fields": fields})

    @app.exception_handler(StarletteHTTPException)
    def on_http_error(request: Request, err: StarletteHTTPException):
        return error_response("not_found", "No such resource.")   # unknown path or method

    @app.exception_handler(Exception)
    def on_unhandled(request: Request, err: Exception):
        logging.getLogger("clockwork").exception("unhandled error")
        return error_response("internal", "Internal error.")

    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(users_router)
    app.include_router(projects_router)
    app.include_router(agents_router)
    app.include_router(tickets_router)
    app.include_router(events_router)
    app.include_router(runs_router)
    app.include_router(reports_router)
    app.mount("/mcp", build_mcp_app())
    app.include_router(ui_router)
    app.mount("/ui/static", StaticFiles(directory=str(Path(__file__).parent / "ui" / "static")), name="ui-static")
    return app


app = create_app()
