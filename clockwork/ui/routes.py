"""WP-14: the web UI routes of 7. Job B1: frame, login, activity."""
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from starlette.templating import Jinja2Templates

from clockwork import clock, runtime
from clockwork.api.deps import get_principal
from clockwork.auth import Principal
from clockwork.errors import ApiError
from clockwork.services import events as event_service
from clockwork.services import runs as run_service
from clockwork.services import tickets as ticket_service
from clockwork.services import users as user_service

router = APIRouter(prefix="/ui", include_in_schema=False)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def _minute(value) -> str:
    if value is None:
        return ""
    return value[:10] + " " + value[11:16]


def _usd(value) -> str:
    if value is None:
        return ""
    return "${:.4f}".format(value)


templates.env.filters["minute"] = _minute
templates.env.filters["usd"] = _usd


def _session(request: Request) -> Principal | None:
    try:
        principal = get_principal(request)
    except ApiError:
        return None
    if principal.kind != "user":
        return None
    return principal


def _to_login() -> RedirectResponse:
    return RedirectResponse("/ui/login", status_code=303)


def _render(request: Request, principal: Principal | None, name: str,
            **context):
    row = principal.row if principal is not None else None
    user = ({"email": row["email"], "display_name": row["display_name"],
             "role": row["role"]} if row is not None else None)
    context.update(request=request, user=user,
                   show_users=bool(user and user["role"] in ("admin", "owner")),
                   error=request.query_params.get("error"))
    return templates.TemplateResponse(request, name, context)


@router.get("/")
def root(request: Request):
    principal = _session(request)
    if principal is None:
        return _to_login()
    return RedirectResponse("/ui/activity", status_code=303)


@router.get("/login")
def login_page(request: Request):
    return _render(request, None, "login.html", message=None)


@router.post("/login")
def login(request: Request, email: str = Form(""), password: str = Form("")):
    settings = runtime.get_settings()
    try:
        result = user_service.login(runtime.get_store(), email, password,
                                    settings.session_ttl_hours)
    except ApiError:
        return _render(request, None, "login.html",
                       message="Wrong email or password.")
    response = RedirectResponse("/ui/activity", status_code=303)
    response.set_cookie("cwk_session", result["token"],
                        max_age=settings.session_ttl_hours * 3600, path="/",
                        httponly=True, samesite="strict",
                        secure=settings.cookie_secure)
    return response


@router.post("/logout")
def logout(request: Request):
    principal = _session(request)
    if principal is None:
        return _to_login()
    user_service.logout(runtime.get_store(), principal)
    response = RedirectResponse("/ui/login", status_code=303)
    response.delete_cookie("cwk_session", path="/")
    return response
