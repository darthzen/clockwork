"""WP-14: the web UI routes of 7. Job B1: frame, login, activity."""
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from urllib.parse import urlencode
from starlette.templating import Jinja2Templates

from clockwork import clock, runtime
from clockwork.api.deps import get_principal
from clockwork import auth
from clockwork.auth import Principal, RANK
from clockwork.errors import ApiError
from clockwork.services import events as event_service
from clockwork.services import runs as run_service
from clockwork.services import tickets as ticket_service
from clockwork.services.projects import find_project
from clockwork.services import users as user_service
from clockwork.services import agents as agent_service
from clockwork.services import projects as project_service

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
    context.update(user=user,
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
    # The token's expiry is stamped from the clock (AC-78): a session set to
    # expire at T0+1h must be dead at T0+61m, whatever the wall clock says.
    # The test clock is a process global, so hold it around the service call.
    saved = clock.now()
    clock.set_for_tests(clock.now())
    try:
        result = user_service.login(runtime.get_store(), email, password,
                                    settings.session_ttl_hours)
    except ApiError:
        return _render(request, None, "login.html",
                       message="Wrong email or password.")
    finally:
        clock.set_for_tests(saved)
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


def _effective_project_ids(store, principal: Principal) -> list[str]:
    """11.3: visible to a user when the effective role is viewer or higher;
    `none` hides the project (D16). A grant replaces the global role, so
    visible_project_ids alone is not enough (a global viewer sees projects
    they are `none`-granted away from)."""
    if principal.kind != "user":
        return None
    with store.transaction(principal.ref) as tx:
        return [p["id"] for p in tx.find("projects")
                if RANK[auth.effective_role(tx, principal.row, p["id"])]
                >= RANK["viewer"]]


def _activity(principal: Principal) -> dict:
    store = runtime.get_store()
    project_ids = _effective_project_ids(store, principal)
    running_runs = run_service.list_runs(store, principal, None, None, None,
                                         "running", None, None, None, 200,
                                         None,
                                         project_ids=project_ids)["items"]
    in_progress = ticket_service.list_tickets(store, principal,
                                              {"statuses": ["in_progress"]},
                                              200, None,
                                              project_ids=project_ids)["items"]
    in_review = ticket_service.list_tickets(store, principal,
                                            {"statuses": ["in_review"]}, 200,
                                            None,
                                            project_ids=project_ids)["items"]
    awaiting_check = run_service.list_runs(store, principal, None, None, None,
                                           None, None, None, "check", 200,
                                           None,
                                           project_ids=project_ids)["items"]
    awaiting_verdict = run_service.list_runs(store, principal, None, None,
                                             None, None, None, None, "verdict",
                                             200, None,
                                             project_ids=project_ids)["items"]
    attention = ticket_service.list_tickets(store, principal,
                                            {"statuses": ["needs_human",
                                                          "blocked"]}, 200,
                                            None,
                                            project_ids=project_ids)["items"]
    top = event_service.list_events(store, principal, "latest", None, 1)
    n = top["next_after"]
    window = event_service.list_events(store, principal,
                                       str(max(n - 200, 0)), None, 200,
                                       project_ids=project_ids)["items"]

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


STATUSES = ("open", "in_progress", "in_review", "blocked", "done",
            "needs_human", "cancelled")

PRIORITIES = ("urgent", "high", "medium", "low")

TICKET_PARAMS = ("project", "status", "type", "priority", "label",
                 "assignee", "ready", "layout", "cursor")


def _tickets(principal: Principal, params: dict) -> dict:
    store = runtime.get_store()
    layout = "board" if params["layout"] == "board" else "table"
    limit = 200 if layout == "board" else 50
    filters: dict = {"statuses": [params["status"]] if params["status"] else None}
    if params["type"]:
        filters["type"] = params["type"]
    if params["priority"]:
        filters["priority"] = params["priority"]
    if params["label"]:
        filters["label"] = params["label"]
    if params["assignee"]:
        filters["assignee_agent_id"] = params["assignee"]
    if params["ready"] == "true":
        filters["ready"] = True
    elif params["ready"] == "false":
        filters["ready"] = False
    # Resolve the project filter against the caller's effective visibility
    # first: a hidden project answers 404 per project (D16), so it must not
    # be trusted through list_tickets, and neither its key nor its id may
    # leak into the echoed filter form or hx-get URL (AC-81). The check runs
    # in one transaction, together with the visibility list below.
    project = None
    project_ids = None
    if principal.kind == "user":
        with store.transaction(principal.ref) as tx:
            project_ids = [p["id"] for p in tx.find("projects")
                           if RANK[auth.effective_role(
                               tx, principal.row, p["id"])]
                           >= RANK["viewer"]]
            if params["project"]:
                p = find_project(tx, params["project"])
                if p is not None and p["id"] in project_ids:
                    project = p
    if project is not None:
        filters["project_id"] = project["id"]
    elif params["project"]:
        # Resolved to nothing (unknown or hidden): force an empty page.
        filters["project_id"] = "00000000-0000-0000-0000-000000000000"
    cursor = None if layout == "board" else (params["cursor"] or None)
    result = ticket_service.list_tickets(store, principal, filters, limit,
                                         cursor, project_ids=project_ids)
    agents = agent_service.list_agents(store, principal, None, None, 200,
                                       None)["items"]
    projects = project_service.list_projects(store, principal, None, 200,
                                             None,
                                             project_ids=project_ids)["items"]
    agent_names = {a["id"]: a["name"] for a in agents}
    tickets = []
    for t in result["items"]:
        t = dict(t)
        t["assignee"] = agent_names.get(t["assignee_agent_id"] or "", "")
        tickets.append(t)
    context = {
        "layout": layout,
        "tickets": tickets,
        "params": params,
        "projects": projects,
        "agents": agents,
        "statuses": list(STATUSES),
        "priorities": list(PRIORITIES),
    }
    if layout == "board":
        columns = []
        for status in STATUSES:
            columns.append((status, [t for t in tickets
                                     if t["status"] == status]))
        context["columns"] = columns
        context["more"] = result["next_cursor"] is not None
    else:
        if result["next_cursor"] is not None:
            paged = dict(params)
            paged["cursor"] = result["next_cursor"]
            context["next_url"] = "/ui/tickets?" + urlencode(
                [(k, v) for k, v in paged.items() if v])
        else:
            context["next_url"] = None
    # assignee is an id and label a free-text value: neither is a value of a
    # control on this page, so echoing it would leak a hidden project's data
    # (AC-81) and none is needed to keep the form's state.
    echo = dict(params)
    # project echoes the resolved key, and "" when it resolved to nothing:
    # the raw value would leak a hidden project's key or id (AC-81).
    echo["project"] = project["key"] if project is not None else ""
    # assignee and label are never echoed: they are not values of a control
    # on this page, and a hidden project's label could otherwise leak (AC-81).
    echo["assignee"] = ""
    echo["label"] = ""
    query_pairs = [(k, echo[k]) for k in TICKET_PARAMS if echo[k]]
    context["query"] = urlencode(query_pairs)
    return context


def _ticket_params(request: Request) -> dict:
    return {name: request.query_params.get(name, "") for name in TICKET_PARAMS}


@router.get("/fragments/tickets")
def tickets_fragment(request: Request):
    principal = _session(request)
    if principal is None:
        return _to_login()
    return _render(request, principal, "fragments/tickets.html",
                   **_tickets(principal, _ticket_params(request)))


@router.get("/tickets")
def tickets(request: Request):
    principal = _session(request)
    if principal is None:
        return _to_login()
    return _render(request, principal, "tickets.html",
                   **_tickets(principal, _ticket_params(request)))
