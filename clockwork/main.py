import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from clockwork import runtime
from clockwork.api.health import router as health_router
from clockwork.config import Settings
from clockwork.errors import ApiError, error_response


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings.from_env()
    from clockwork.store.postgres import PostgresStore

    store = PostgresStore(settings.database_url, settings.db_pool_min,
                          settings.db_pool_max)
    store.migrate()
    runtime.configure(store, None, settings)
    try:
        yield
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
    return app


app = create_app()
