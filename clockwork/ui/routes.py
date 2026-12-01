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


def _activity(principal: Principal) -> dict:
    store = runtime.get_store()
    running_runs = run_service.list_runs(store, principal, None, None, None,
                                         "running", None, None, None, 200,
                                         None)["items"]
    in_progress = ticket_service.list_tickets(store, principal,
                                              {"statuses": ["in_progress"]},
                                              200, None)["items"]
    in_review = ticket_service.list_tickets(store, principal,
                                            {"statuses": ["in_review"]}, 200,
                                            None)["items"]
    awaiting_check = run_service.list_runs(store, principal, None, None, None,
                                           None, None, None, "check", 200,
                                           None)["items"]
    awaiting_verdict = run_service.list_runs(store, principal, None, None,
                                             None, None, None, None, "verdict",
                                             200, None)["items"]
    attention = ticket_service.list_tickets(store, principal,
                                            {"statuses": ["needs_human",
                                                          "blocked"]}, 200,
                                            None)["items"]
    top = event_service.list_events(store, principal, "latest", None, 1)
    n = top["next_after"]
    window = event_service.list_events(store, principal,
                                       str(max(n - 200, 0)), None, 200)["items"]

    titles = {t["id"]: t["title"] for t in in_progress}
    running = []
    for run in reversed(running_runs):
        age = int((clock.now() - datetime.fromisoformat(
            run["last_heartbeat_at"])).total_seconds())
        running.append({
            "ref": run["ticket_ref"],
            "title": titles.get(run["ticket_id"], ""),
            "agent": run["agent_name"],
            "model": run["model_used"] or run["model_requested"] or "",
            "started": run["started_at"],
            "age": age,
            "stale": age > 60,
            "tokens": run["tokens_input"] + run["tokens_output"],
            "cost": run["cost_usd"],
        })

    check_ids = {r["ticket_id"] for r in awaiting_check}
    verdict_ids = {r["ticket_id"] for r in awaiting_verdict}
    review = []
    for t in in_review:
        if t["id"] in check_ids:
            waiting = ("check, verdict" if t["requires_verdict"] else "check")
        elif t["id"] in verdict_ids:
            waiting = "verdict"
        else:
            waiting = ""
        review.append({"ref": t["ref"], "title": t["title"],
                       "since": t["updated_at"], "waiting": waiting})

    newest_by_ref = {}
    for e in window:
        newest_by_ref[e["ticket_ref"]] = e
    attention_rows = []
    for t in attention:
        reason = t["blocked_reason"]
        if reason is None:
            e = newest_by_ref.get(t["ref"])
            reason = e["kind"] if e is not None else ""
        attention_rows.append({"ref": t["ref"], "title": t["title"],
                               "status": t["status"],
                               "since": t["updated_at"], "reason": reason})

    events = []
    for e in reversed(window[-50:]):
        events.append({
            "time": e["created_at"],
            "ref": e["ticket_ref"],
            "kind": e["kind"],
            "actor": e["created_by"],
            "summary": ", ".join("{}={}".format(k, v)
                                 for k, v in sorted(e["detail"].items()))[:120],
        })

    return {"running": running, "review": review,
            "attention": attention_rows, "events": events}


@router.get("/activity")
def activity(request: Request):
    principal = _session(request)
    if principal is None:
        return _to_login()
    return _render(request, principal, "activity.html", **_activity(principal))


@router.get("/fragments/activity")
def activity_fragment(request: Request):
    principal = _session(request)
    if principal is None:
        return _to_login()
    return _render(request, principal, "fragments/activity.html",
                   **_activity(principal))
