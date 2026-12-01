"""WP-14: the web UI routes of 7. Job B1: frame, login, activity."""
import json
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from urllib.parse import urlencode
from starlette.templating import Jinja2Templates

from clockwork import clock, runtime
from clockwork.api.deps import get_principal
from clockwork.auth import Principal
from clockwork.auth import RANK
from clockwork.errors import ApiError
from clockwork.services import events as event_service
from clockwork.services import runs as run_service
from clockwork.services import tickets as ticket_service
from clockwork.services import users as user_service
from clockwork.services import agents as agent_service
from clockwork.services import projects as project_service
from clockwork.services import signals as signal_service
from clockwork.schemas import (BlockBody, CheckResultBody, CommentBody,
                               ReleaseBody, TicketCreateBody,
                               TicketPatchBody, VerdictBody)
from pydantic import ValidationError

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
    if params["project"]:
        filters["project_id"] = params["project"]
    cursor = None if layout == "board" else (params["cursor"] or None)
    result = ticket_service.list_tickets(store, principal, filters, limit,
                                         cursor)
    agents = agent_service.list_agents(store, principal, None, None, 200,
                                       None)["items"]
    projects = project_service.list_projects(store, principal, None, 200,
                                             None)["items"]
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
    # project echoes the key of a project the caller can see. Anything else
    # (hidden, unknown) echoes "-", which is never a key (3.2), so the refresh
    # stays as empty as the first render and no hidden key or id leaks.
    echo = dict(params)
    shown = next((p for p in projects
                  if params["project"] in (p["key"], p["id"])), None)
    if shown is not None:
        echo["project"] = shown["key"]
    elif params["project"]:
        echo["project"] = "-"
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


ACTIONS = {
    "block": ("open", "in_progress"),
    "unblock": ("blocked",),
    "cancel": ("open", "in_progress", "in_review", "blocked",
               "needs_human"),
    "reopen": ("done", "needs_human", "cancelled"),
}


def _summary(detail: dict) -> str:
    return ", ".join("{}={}".format(k, v)
                     for k, v in sorted(detail.items()))[:120]


def _ticket(principal: Principal, ref: str) -> dict:
    store = runtime.get_store()
    ticket = ticket_service.get_ticket(store, principal, ref)
    comments = list(reversed(
        ticket_service.list_comments(store, principal, ref, 200,
                                     None)["items"]))
    events = event_service.list_ticket_events(store, principal, ref, 200,
                                              None)["items"]
    role = project_service.my_role(store, principal,
                                   ticket["project_id"])
    same_project = ticket_service.list_tickets(
        store, principal,
        {"statuses": None, "project_id": ticket["project_id"]},
        200, None)["items"]
    by_id = {t["id"]: (t["ref"], t["status"]) for t in same_project}
    agents = agent_service.list_agents(store, principal, None, None, 200,
                                       None)["items"]
    agent_names = {a["id"]: a["name"] for a in agents}

    depends = []
    for dep in ticket["depends_on"]:
        if dep in by_id:
            depends.append(by_id[dep])
        else:
            depends.append((dep, ""))
    parent = by_id.get(ticket["parent_id"]) if ticket["parent_id"] \
        else None
    assignee = agent_names.get(ticket["assignee_agent_id"] or "", "")

    runs = []
    for run in ticket["runs"]:
        run = dict(run)
        if run["cost_verified_usd"] is not None:
            run["source"] = "verified"
        elif run["cost_reported_usd"] is not None:
            run["source"] = "reported"
        else:
            run["source"] = "computed"
        run["parameters_text"] = json.dumps(run["parameters"],
                                            sort_keys=True)
        run["links"] = [{"label": a["label"], "url": a["url"],
                         "is_link": a["url"].startswith("http://")
                         or a["url"].startswith("https://")}
                        for a in run["artifacts"]]
        runs.append(run)

    events = [{"kind": e["kind"], "time": e["created_at"],
               "actor": e["created_by"], "summary": _summary(e["detail"])}
              for e in events]

    status = ticket["status"]
    actions = [name for name, statuses in ACTIONS.items()
               if status in statuses]
    running_run = None
    if status == "in_progress":
        running_run = next((r for r in ticket["runs"]
                            if r["state"] == "running"), None)
    review_run = None
    if status == "in_review":
        review_run = next((r for r in ticket["runs"]
                           if r["id"] == ticket["claimant_run_id"]),
                          None)
    show_verdict = review_run is not None and review_run["verdict"] is None
    show_check = (review_run is not None
                  and review_run["machine_check_command"] is not None
                  and review_run["check_result"] is None)

    return {
        "ticket": ticket,
        "comments": comments,
        "events": events,
        "depends": depends,
        "parent": parent,
        "assignee": assignee,
        "runs": runs,
        "can_write": RANK[role] >= RANK["member"],
        "actions": actions,
        "running_run": running_run,
        "review_run": review_run,
        "show_verdict": show_verdict,
        "show_check": show_check,
    }


@router.get("/tickets/{ref}")
def ticket_detail(request: Request, ref: str):
    principal = _session(request)
    if principal is None:
        return _to_login()
    return _render(request, principal, "ticket_detail.html",
                   **_ticket(principal, ref))


@router.get("/fragments/tickets/{ref}")
def ticket_fragment(request: Request, ref: str):
    principal = _session(request)
    if principal is None:
        return _to_login()
    return _render(request, principal, "fragments/ticket.html",
                   **_ticket(principal, ref))


def _next(value: str) -> str:
    if value.startswith("/ui/") and not value.startswith("//"):
        return value
    return "/ui/activity"


def _with_error(url: str, message: str) -> str:
    sep = "&" if "?" in url else "?"
    return url + sep + urlencode({"error": message})


def _act(request, ok, fail, fn):
    principal = _session(request)
    if principal is None:
        return _to_login()
    try:
        result = fn(runtime.get_store(), principal)
    except ApiError as err:
        return RedirectResponse(_with_error(fail, err.message), status_code=303)
    except ValidationError as err:
        e = err.errors()[0]
        text = ".".join(str(part) for part in e["loc"]) + ": " + e["msg"]
        return RedirectResponse(_with_error(fail, text), status_code=303)
    except ValueError:
        return RedirectResponse(_with_error(fail, "A field is not valid."),
                                status_code=303)
    if callable(ok):
        ok = ok(result)
    return RedirectResponse(ok, status_code=303)
