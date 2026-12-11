"""WP-14: the web UI routes of 7. Job B1: frame, login, activity."""
import json
import re
from datetime import datetime
from pathlib import Path

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request
from clockwork.services import reports as report_service
from clockwork.services.reports import DIMENSIONS
from fastapi.responses import RedirectResponse
from urllib.parse import urlencode
from starlette.templating import Jinja2Templates
from markdown_it import MarkdownIt
from markupsafe import Markup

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
from clockwork.schemas import AgentPatchBody
from clockwork.schemas import (BlockBody, CheckResultBody, CommentBody,
                               TokenCreateBody, UserCreateBody, UserPatchBody,
                               ReleaseBody, TicketCreateBody,
                               TicketPatchBody, VerdictBody)
from pydantic import ValidationError
from clockwork.schemas import (EndpointPatchBody, PermissionBody,
                               PriceBody, ProjectPatchBody)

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


# Markdown for ticket descriptions and acceptance criteria. Raw HTML is
# off, so any tag in the text is escaped; markdown-it's link validation
# drops javascript:, vbscript:, file: and data: (except images) URLs.
# breaks=True keeps the line structure of plain-text briefs.
_markdown = MarkdownIt("commonmark", {"html": False, "breaks": True})


def _md(value) -> Markup:
    return Markup(_markdown.render(value or ""))


def _words(value) -> str:
    return (value or "").replace("_", " ")


templates.env.filters["minute"] = _minute
templates.env.filters["usd"] = _usd
templates.env.filters["markdown"] = _md
templates.env.filters["words"] = _words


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
    if "needs_you" in context:
        nav_needs_you = context["needs_you"]["total"]
    elif row is not None:
        try:
            nav_needs_you = _needs_you(principal)["total"]
        except Exception:  # the count never breaks a page
            nav_needs_you = None
    else:
        nav_needs_you = None
    context.update(user=user, nav_needs_you=nav_needs_you,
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


NEEDS_YOU_SHOWN = 25  # rows shown per ticket type within a group

# D28/D29: what waits on a person, and what waits on an AI reviewer or a
# machine. Only NEEDS_YOU is counted in the nav.
NEEDS_YOU_GROUPS = (
    ("verdict", "Verdict",
     "Your decision: the AI grade is at or below the threshold, no AI reviews "
     "this type, the run reported no grade, or the AI handed it to you."),
    ("timed_out", "Timed out or failed",
     "Runs timed out or failed until the ticket ran out of attempts (needs human)."),
    ("blocked", "Blocked", "The ticket is blocked."),
)
AI_REVIEW_GROUPS = (
    ("ai", "AI reviewer", "Graded above the threshold; the AI reviewer decides."),
    ("check", "Machine check", "A run is done and waits for its machine check result."),
)


def _route_verdict(rule: dict | None, run: dict, type_: str) -> tuple[str, str]:
    """D29: (group, why) for a run awaiting a verdict."""
    c = run.get("confidence")
    grade = "" if c is None else "{:g}".format(c)
    if run.get("handoff_reason"):
        who = (run.get("handed_off_by") or "").split(":", 1)[-1]
        if rule is not None and run.get("handed_off_by", "").startswith("agent:"):
            who = rule["reviewer"]
        return "verdict", "Handed to you by {}{}: {}".format(
            who, " (grade {})".format(grade) if grade else "", run["handoff_reason"])
    if rule is None:
        return "verdict", "No AI reviewer for {}{}".format(
            type_, "; confidence {}".format(grade) if grade else "")
    limit = "{:g}".format(rule["human_at_or_below"])
    if c is None:
        return "verdict", "No grade reported; {} needs one above {}".format(
            rule["reviewer"], limit)
    if c <= rule["human_at_or_below"]:
        return "verdict", "Grade {} ≤ {}; {} passes only above {}".format(
            grade, limit, rule["reviewer"], limit)
    return "ai", "Grade {} > {}; waiting on {}".format(grade, limit, rule["reviewer"])


def _grouped(spec, rows: dict) -> tuple[list, int]:
    groups = []
    for key, label, hint in spec:
        by_type: dict = {}
        for r in sorted(rows[key], key=lambda r: r["since"]):
            by_type.setdefault(r["type"], []).append(r)
        # smallest type first, so a handful of tickets is never buried
        types = [{"type": ty, "count": len(rs), "rows": rs[:NEEDS_YOU_SHOWN],
                  "more": max(len(rs) - NEEDS_YOU_SHOWN, 0),
                  "status": rs[0]["status"]}
                 for ty, rs in sorted(by_type.items(), key=lambda kv: (len(kv[1]), kv[0]))]
        groups.append({"key": key, "label": label, "hint": hint,
                       "count": len(rows[key]), "types": types})
    return groups, sum(g["count"] for g in groups)


def _needs_you(principal: Principal, window: list | None = None) -> dict:
    """Every ticket waiting on someone, split into what needs a person
    (``groups``, ``total``) and what waits on an AI reviewer or a machine
    check (``ai_groups``, ``ai_total``). ``window``: recent events, for the
    reason of a needs_human ticket."""
    store = runtime.get_store()

    def every(page):  # follow next_cursor: the count must be the real one
        items, cursor = [], None
        while True:
            out = page(cursor)
            items.extend(out["items"])
            cursor = out.get("next_cursor")
            if not cursor:
                return items

    in_review = every(lambda c: ticket_service.list_tickets(
        store, principal, {"statuses": ["in_review"]}, 200, c))
    awaiting_check = every(lambda c: run_service.list_runs(
        store, principal, None, None, None, None, None, None, "check", 200, c))
    awaiting_verdict = every(lambda c: run_service.list_runs(
        store, principal, None, None, None, None, None, None, "verdict", 200, c))
    stuck = every(lambda c: ticket_service.list_tickets(
        store, principal, {"statuses": ["needs_human", "blocked"]}, 200, c))
    rules = {p["id"]: (p.get("ai_review") or {}) for p in project_service.list_projects(
        store, principal, None, 200, None)["items"]}
    check_ids = {r["ticket_id"] for r in awaiting_check}
    verdict_runs = {r["ticket_id"]: r for r in awaiting_verdict}
    newest_by_ref = {e["ticket_ref"]: e for e in (window or [])}
    rows: dict = {key: [] for key, _, _ in NEEDS_YOU_GROUPS + AI_REVIEW_GROUPS}
    for t in in_review:
        if t["id"] in check_ids:
            key = "check"
            detail = "then a verdict" if t["requires_verdict"] else ""
        elif t["id"] in verdict_runs:
            rule = rules.get(t["project_id"], {}).get(t["type"])
            key, detail = _route_verdict(rule, verdict_runs[t["id"]], t["type"])
        else:
            continue
        rows[key].append({"ref": t["ref"], "title": t["title"], "type": t["type"],
                          "status": t["status"], "since": t["updated_at"],
                          "detail": detail})
    for t in stuck:
        key = "blocked" if t["status"] == "blocked" else "timed_out"
        reason = t["blocked_reason"]
        if reason is None:
            e = newest_by_ref.get(t["ref"])
            reason = e["kind"] if e is not None else ""
        rows[key].append({"ref": t["ref"], "title": t["title"], "type": t["type"],
                          "status": t["status"], "since": t["updated_at"],
                          "detail": reason})
    groups, total = _grouped(NEEDS_YOU_GROUPS, rows)
    ai_groups, ai_total = _grouped(AI_REVIEW_GROUPS, rows)
    return {"groups": groups, "total": total,
            "ai_groups": ai_groups, "ai_total": ai_total}


def _activity(principal: Principal) -> dict:
    store = runtime.get_store()
    running_runs = run_service.list_runs(store, principal, None, None, None,
                                         "running", None, None, None, 200,
                                         None)["items"]
    in_progress = ticket_service.list_tickets(store, principal,
                                              {"statuses": ["in_progress"]},
                                              200, None)["items"]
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

    return {"needs_you": _needs_you(principal, window), "running": running,
            "events": events}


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
                 "assignee", "ready", "cursor")
FILTER_PARAMS = TICKET_PARAMS[:-1]
LAYOUTS = ("table", "board")
LAYOUT_COOKIE = "cwk_layout"


def _layout(request: Request) -> tuple[str, str | None]:
    """The tickets layout is a view preference, not a filter: an explicit
    ?layout= wins (and is remembered), else the cookie, else table.
    Returns (layout, value to remember or None)."""
    asked = request.query_params.get("layout", "")
    if asked in LAYOUTS:
        return asked, asked
    if asked:
        return "table", None
    remembered = request.cookies.get(LAYOUT_COOKIE, "")
    return (remembered if remembered in LAYOUTS else "table"), None


def _remember_layout(response, value: str | None):
    if value is not None:
        response.set_cookie(LAYOUT_COOKIE, value, max_age=365 * 24 * 3600,
                            path="/ui", samesite="lax", httponly=True,
                            secure=runtime.get_settings().cookie_secure)
    return response


def _tickets(principal: Principal, params: dict, layout: str = "table",
             explicit_layout: str = "") -> dict:
    store = runtime.get_store()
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
                [(k, paged[k]) for k in TICKET_PARAMS if paged[k]])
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
    if explicit_layout:
        query_pairs.append(("layout", explicit_layout))
    context["query"] = urlencode(query_pairs)
    # the toggle returns to the same filters (and first page)
    context["back"] = "/ui/tickets" + (
        "?" + urlencode([(k, echo[k]) for k in FILTER_PARAMS if echo[k]])
        if any(echo[k] for k in FILTER_PARAMS) else "")
    return context


def _ticket_params(request: Request) -> dict:
    return {name: request.query_params.get(name, "") for name in TICKET_PARAMS}


@router.get("/fragments/tickets")
def tickets_fragment(request: Request):
    principal = _session(request)
    if principal is None:
        return _to_login()
    layout, remember = _layout(request)
    return _remember_layout(_render(
        request, principal, "fragments/tickets.html",
        **_tickets(principal, _ticket_params(request), layout,
                   request.query_params.get("layout", ""))), remember)


@router.get("/tickets")
def tickets(request: Request):
    principal = _session(request)
    if principal is None:
        return _to_login()
    layout, remember = _layout(request)
    return _remember_layout(_render(
        request, principal, "tickets.html",
        **_tickets(principal, _ticket_params(request), layout,
                   request.query_params.get("layout", ""))), remember)


@router.get("/layout")
def set_layout(request: Request, to: str = "table", back: str = "/ui/tickets"):
    """The table/board toggle: remember the layout, return to the same
    filtered list. Only a tickets URL on this site is a valid return."""
    if _session(request) is None:
        return _to_login()
    if not (back == "/ui/tickets" or back.startswith("/ui/tickets?")):
        back = "/ui/tickets"
    response = RedirectResponse(back, status_code=303)
    return _remember_layout(response, to if to in LAYOUTS else "table")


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


@router.get("/tickets/new")
def ticket_new_form(request: Request, project: str = Query("")):
    principal = _session(request)
    if principal is None:
        return _to_login()
    return _render(request, principal, "ticket_form.html",
                   action="/ui/tickets/new", form={},
                   priorities=list(PRIORITIES),
                   project_key=project,
                   projects=project_service.list_projects(
                       runtime.get_store(), principal, None, 200,
                       None)["items"],
                   agents=agent_service.list_agents(
                       runtime.get_store(), principal, None, None, 200,
                       None)["items"],
                   ticket_ref=None)


def _ticket_form(project: str = Form(""),
                 title: str = Form(""),
                 acceptance_criteria: str = Form(""),
                 description: str = Form(""),
                 type: str = Form(""),
                 priority: str = Form(""),
                 requires_verdict: str = Form(""),
                 min_tier: str = Form(""),
                 max_attempts: str = Form(""),
                 parent_id: str = Form(""),
                 due_at: str = Form(""),
                 estimate: str = Form(""),
                 assignee_agent_id: str = Form(""),
                 machine_check_command: str = Form(""),
                 labels: str = Form(""),
                 depends_on: str = Form(""),
                 metadata: str = Form("")):
    return {"project": project, "title": title,
            "acceptance_criteria": acceptance_criteria,
            "description": description, "type": type, "priority": priority,
            "requires_verdict": requires_verdict, "min_tier": min_tier,
            "max_attempts": max_attempts, "parent_id": parent_id,
            "due_at": due_at, "estimate": estimate,
            "assignee_agent_id": assignee_agent_id,
            "machine_check_command": machine_check_command,
            "labels": labels, "depends_on": depends_on,
            "metadata": metadata}


def _ticket_body(form: dict) -> dict:
    body = {"title": form["title"],
            "acceptance_criteria": form["acceptance_criteria"],
            "description": form["description"]}
    for name in ("type", "priority", "requires_verdict", "min_tier",
                 "max_attempts"):
        value = form[name]
        if value:
            body[name] = value
    for name in ("parent_id", "due_at", "estimate", "assignee_agent_id",
                 "machine_check_command"):
        value = form[name]
        body[name] = value if value else None
    for name in ("labels", "depends_on"):
        values = [part.strip() for part in form[name].split(",")]
        body[name] = [v for v in values if v]
    metadata = form["metadata"]
    body["metadata"] = ({} if not metadata else json.loads(metadata))
    return body


@router.post("/tickets/new")
def ticket_new(request: Request, form: Annotated[_ticket_form, Depends()]):
    project = form["project"]
    def fn(store, principal):
        body = _ticket_body(form)
        model = TicketCreateBody(**body)
        return ticket_service.create_ticket(store, principal, project,
                                            model.model_dump())
    ok = lambda r: "/ui/tickets/" + r["ref"]
    fail = "/ui/tickets/new?" + urlencode({"project": project})
    return _act(request, ok, fail, fn)


@router.get("/tickets/{ref}/edit")
def ticket_edit_form(request: Request, ref: str):
    principal = _session(request)
    if principal is None:
        return _to_login()
    store = runtime.get_store()
    ticket = ticket_service.get_ticket(store, principal, ref)
    role = project_service.my_role(store, principal, ticket["project_key"])
    if RANK[role] < RANK["member"]:
        raise ApiError("forbidden", "This needs the role member in the project.")
    form = {"title": ticket["title"],
            "acceptance_criteria": ticket["acceptance_criteria"],
            "description": ticket["description"],
            "type": ticket["type"],
            "priority": ticket["priority"],
            "requires_verdict": ("yes" if ticket["requires_verdict"]
                                 else "no"),
            "min_tier": str(ticket["min_tier"] or ""),
            "max_attempts": str(ticket["max_attempts"] or ""),
            "parent_id": (ticket["parent_id"]
                          if ticket["parent_id"] else ""),
            "due_at": ticket["due_at"] or "",
            "estimate": str(ticket["estimate"] or ""),
            "assignee_agent_id": (ticket["assignee_agent_id"]
                                  or ""),
            "machine_check_command": (ticket["machine_check_command"]
                                      or ""),
            "labels": ", ".join(ticket["labels"]),
            "depends_on": ", ".join(ticket["depends_on"]),
            "metadata": json.dumps(ticket["metadata"])}
    return _render(request, principal, "ticket_form.html",
                   action="/ui/tickets/{}/edit".format(ref), form=form,
                   priorities=list(PRIORITIES),
                   project_key=ticket["project_key"],
                   projects=project_service.list_projects(
                       store, principal, None, 200, None)["items"],
                   agents=agent_service.list_agents(
                       store, principal, None, None, 200,
                       None)["items"],
                   ticket_ref=ref)


@router.post("/tickets/{ref}/edit")
def ticket_edit(request: Request, ref: str,
                form: Annotated[_ticket_form, Depends()]):
    def fn(store, principal):
        body = _ticket_body(form)
        patch = TicketPatchBody(**body).model_dump(exclude_unset=True)
        return ticket_service.patch_ticket(store, principal, ref, patch)
    ok = "/ui/tickets/" + ref
    fail = "/ui/tickets/" + ref
    return _act(request, ok, fail, fn)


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


@router.post("/tickets/{ref}/comments")
def ticket_comment(request: Request, ref: str, body: str = Form(""),
                   next: str = Form("")):
    def fn(store, principal):
        CommentBody(body=body)
        return ticket_service.add_comment(store, principal, ref, body)
    return _act(request, _next(next), _next(next), fn)


@router.post("/tickets/{ref}/block")
def ticket_block(request: Request, ref: str, reason: str = Form(""),
                 next: str = Form("")):
    def fn(store, principal):
        BlockBody(reason=reason)
        return ticket_service.block_ticket(store, principal, ref, reason,
                                           None)
    return _act(request, _next(next), _next(next), fn)


@router.post("/tickets/{ref}/unblock")
def ticket_unblock(request: Request, ref: str, next: str = Form("")):
    def fn(store, principal):
        return ticket_service.unblock_ticket(store, principal, ref)
    return _act(request, _next(next), _next(next), fn)


@router.post("/tickets/{ref}/cancel")
def ticket_cancel(request: Request, ref: str, next: str = Form("")):
    def fn(store, principal):
        return ticket_service.cancel_ticket(store, principal, ref)
    return _act(request, _next(next), _next(next), fn)


@router.post("/tickets/{ref}/reopen")
def ticket_reopen(request: Request, ref: str, next: str = Form("")):
    def fn(store, principal):
        return ticket_service.reopen_ticket(store, principal, ref)
    return _act(request, _next(next), _next(next), fn)


@router.post("/runs/{run_id}/release")
def run_release(request: Request, run_id: str, reason: str = Form(""),
                next: str = Form("")):
    def fn(store, principal):
        ReleaseBody(reason=reason or None)
        return run_service.release_run(store, principal, run_id,
                                       reason or None, None)
    return _act(request, _next(next), _next(next), fn)


@router.post("/runs/{run_id}/verdict")
def run_verdict(request: Request, run_id: str, passed: str = Form(""),
                score: str = Form(""), notes: str = Form(""),
                next: str = Form("")):
    def fn(store, principal):
        if passed not in ("yes", "no"):
            raise ValueError
        VerdictBody(passed=passed == "yes", score=score or None, notes=notes)
        return signal_service.record_verdict(
            store, principal, run_id, passed == "yes",
            float(score) if score else None, notes or None)
    return _act(request, _next(next), _next(next), fn)


@router.post("/runs/{run_id}/check-result")
def run_check_result(request: Request, run_id: str,
                     exit_code: str = Form(""), output_tail: str = Form(""),
                     next: str = Form("")):
    def fn(store, principal):
        CheckResultBody(exit_code=int(exit_code),
                        output_tail=output_tail or None)
        return signal_service.record_check_result(
            store, principal, run_id, int(exit_code), output_tail or None)
    return _act(request, _next(next), _next(next), fn)


PRESETS = [
    ("Which model gives the best result for the money?", "model"),
    ("Which parameter settings pay off?", "model,parameters"),
    ("Which agent burns the most per accepted result?", "agent"),
    ("Where does each project's money go?", "project,agent"),
    ("Which kinds of work are expensive?", "ticket_type,model"),
    ("Local or cloud for the same kind of work?", "endpoint_kind,ticket_type"),
    ("How is it trending?", "day,model"),
]

MONEY = ("cost_usd", "cost_per_run_usd", "cost_per_pass_usd", "cost_per_mtok")


def _cost_cell(name: str, value) -> str:
    if value is None:
        return ""
    if name in MONEY:
        return "${:.4f}".format(value)
    return str(value)


@router.get("/costs")
def costs(request: Request,
          group_by: list[str] = Query([]),
          from_: str = Query("", alias="from"),
          to: str = Query(""),
          project_id: str = Query(""),
          agent_id: str = Query(""),
          endpoint_id: str = Query(""),
          model: str = Query(""),
          type_: str = Query("", alias="type")):
    principal = _session(request)
    if principal is None:
        return _to_login()
    dims = [d for d in group_by if d] or ["model"]
    report = None
    report_error = None
    try:
        report = report_service.cost_report(
            runtime.get_store(), principal, ",".join(dims),
            from_ or None, to or None, project_id or None,
            agent_id or None, endpoint_id or None,
            model or None, type_ or None)
    except ApiError as err:
        report_error = err.message
        fields = (err.details or {}).get("fields")
        if fields:
            report_error = report_error + ": " + fields[0]["field"]
    dims = (list(report["group_by"]) if report is not None else dims)
    metric_names = (list(report["totals"].keys()) if report is not None
                    else [])
    out_rows = []
    totals = []
    if report is not None:
        largest = 0.0
        for r in report["rows"]:
            c = r["metrics"]["cost_usd"]
            if c is not None and c > largest:
                largest = c
        for r in report["rows"]:
            groups = []
            for dim in dims:
                value = r["group"][dim]
                if dim in ("agent", "project", "endpoint"):
                    value = report["labels"][dim].get(value, value)
                groups.append(value)
            cells = [_cost_cell(name, r["metrics"][name])
                     for name in metric_names]
            if largest > 0:
                bar = "{:.1f}%".format(100 * (r["metrics"]["cost_usd"]
                                              or 0) / largest)
            else:
                bar = "0.0%"
            out_rows.append({"groups": groups, "cells": cells, "bar": bar})
        totals = [_cost_cell(name, report["totals"][name])
                  for name in metric_names]
    preset_links = [(q, urlencode([("group_by", d)]))
                    for q, d in PRESETS]
    return _render(request, principal, "costs.html", dims=dims,
                   dimensions=list(DIMENSIONS),
                   preset_links=preset_links,
                   from_=from_, to=to, project_id=project_id,
                   agent_id=agent_id, endpoint_id=endpoint_id,
                   model=model, type_=type_,
                   metric_names=metric_names, rows=out_rows, totals=totals,
                   report=report, report_error=report_error)


@router.get("/tokens")
def tokens_page(request: Request):
    principal = _session(request)
    if principal is None:
        return _to_login()
    tokens = user_service.list_tokens(runtime.get_store(), principal, 200,
                                      None, None)["items"]
    return _render(request, principal, "tokens.html", tokens=tokens,
                   new_token=None)


@router.post("/tokens")
def tokens_create(request: Request, name: str = Form("")):
    principal = _session(request)
    if principal is None:
        return _to_login()
    try:
        body = TokenCreateBody(name=name)
    except ValidationError as err:
        e = err.errors()[0]
        text = ".".join(str(part) for part in e["loc"]) + ": " + e["msg"]
        return RedirectResponse(_with_error("/ui/tokens", text), status_code=303)
    try:
        result = user_service.create_token(runtime.get_store(), principal,
                                           body.name, body.expires_at,
                                           body.principal)
    except ApiError as err:
        return RedirectResponse(_with_error("/ui/tokens", err.message),
                                status_code=303)
    tokens = user_service.list_tokens(runtime.get_store(), principal, 200,
                                      None, None)["items"]
    return _render(request, principal, "tokens.html", tokens=tokens,
                   new_token=result["token"])


@router.post("/tokens/{token_id}/revoke")
def tokens_revoke(request: Request, token_id: str, next: str = Form("")):
    return _act(request, _next(next), _next(next),
                lambda store, principal: user_service.revoke_token(
                    store, principal, token_id))


@router.get("/users")
def users_page(request: Request):
    principal = _session(request)
    if principal is None:
        return _to_login()
    users = user_service.list_users(runtime.get_store(), principal, 200,
                                    None)["items"]
    return _render(request, principal, "users.html", users=users,
                   roles=list(RANK))


@router.post("/users")
def users_create(request: Request, email: str = Form(""),
                 display_name: str = Form(""), password: str = Form(""),
                 role: str = Form(""), next: str = Form("")):
    def fn(store, principal):
        body = UserCreateBody(email=email, display_name=display_name,
                              password=password, role=role)
        return user_service.create_user(store, principal, body.email,
                                        body.display_name, body.password,
                                        body.role)
    return _act(request, _next(next), _next(next), fn)


@router.post("/users/{user_id}/edit")
def users_edit(request: Request, user_id: str, role: str = Form(""),
               is_active: str = Form(""), next: str = Form("")):
    def fn(store, principal):
        changes = {}
        if role:
            changes["role"] = role
        if is_active in ("true", "false"):
            changes["is_active"] = is_active == "true"
        body = UserPatchBody(**changes)
        return user_service.patch_user(store, principal, user_id,
                                       body.model_dump(exclude_unset=True))
    return _act(request, _next(next), _next(next), fn)


@router.get("/agents")
def agents_page(request: Request):
    principal = _session(request)
    if principal is None:
        return _to_login()
    store = runtime.get_store()
    items = agent_service.list_agents(store, principal, None, None, 200,
                                      None)["items"]
    report = report_service.cost_report(store, principal, "agent", None,
                                        None, None, None, None, None, None)
    metrics = {row["group"]["agent"]: row["metrics"] for row in report["rows"]}
    agents = []
    for a in items:
        a = dict(a)
        m = metrics.get(a["id"])
        if m is None:
            a["cost30"] = "${:.4f}".format(0)
            a["pass30"] = "-"
        else:
            a["cost30"] = "${:.4f}".format(m["cost_usd"])
            a["pass30"] = "{:.1%}".format(m["pass_rate"]) \
                if m["pass_rate"] is not None else "-"
        agents.append(a)
    return _render(request, principal, "agents.html", agents=agents)


def _agent(principal: Principal, name: str) -> dict:
    store = runtime.get_store()
    agent = agent_service.get_agent(store, principal, name)
    is_admin = principal.row["role"] in ("admin", "owner")
    if is_admin:
        tokens = user_service.list_tokens(store, principal, 200, None,
                                          "agent:" + agent["id"])["items"]
        endpoints = agent_service.list_endpoints(store, principal, 200,
                                                 None)["items"]
    else:
        tokens = []
        endpoints = []
    agent["parameters_json"] = json.dumps(agent.get("parameters") or {},
                                          sort_keys=True)
    agent["tools_text"] = ", ".join(agent.get("tools") or [])
    return {"agent": agent, "is_admin": is_admin, "tokens": tokens,
            "endpoints": endpoints}


@router.get("/agents/{name}")
def agent_detail(request: Request, name: str):
    principal = _session(request)
    if principal is None:
        return _to_login()
    context = _agent(principal, name)
    return _render(request, principal, "agent_detail.html", new_token=None,
                   **context)


@router.post("/agents/{name}/edit")
def agent_edit(request: Request, name: str, endpoint_id: str = Form(""),
               model: str = Form(""), parameters: str = Form(""),
               tools: str = Form(""), tier: str = Form(""),
               is_active: str = Form(""), next: str = Form("")):
    def fn(store, principal):
        changes = {}
        if endpoint_id:
            changes["endpoint_id"] = endpoint_id
        if model:
            changes["model"] = model
        if parameters:
            changes["parameters"] = json.loads(parameters)
        if tools:
            changes["tools"] = [t.strip() for t in tools.split(",")]
        if tier:
            changes["tier"] = tier
        if is_active in ("true", "false"):
            changes["is_active"] = is_active == "true"
        body = AgentPatchBody(**changes)
        return agent_service.patch_agent(store, principal, name,
                                         body.model_dump(exclude_unset=True))
    return _act(request, _next(next), _next(next), fn)


@router.post("/agents/{agent_name}/tokens")
def agent_tokens_create(request: Request, agent_name: str, name: str = Form("")):
    principal = _session(request)
    if principal is None:
        return _to_login()
    context = _agent(principal, agent_name)
    try:
        body = TokenCreateBody(name=name)
    except ValidationError as err:
        e = err.errors()[0]
        text = ".".join(str(part) for part in e["loc"]) + ": " + e["msg"]
        return RedirectResponse(
            _with_error("/ui/agents/" + agent_name, text), status_code=303)
    try:
        result = user_service.create_token(runtime.get_store(), principal,
                                           body.name, body.expires_at,
                                           "agent:" + context["agent"]["id"])
    except ApiError as err:
        return RedirectResponse(
            _with_error("/ui/agents/" + agent_name, err.message),
            status_code=303)
    context = _agent(principal, agent_name)
    return _render(request, principal, "agent_detail.html",
                   new_token=result["token"], **context)


@router.get("/endpoints")
def endpoints_page(request: Request):
    principal = _session(request)
    if principal is None:
        return _to_login()
    items = agent_service.list_endpoints(runtime.get_store(), principal, 200,
                                         None)["items"]
    return _render(request, principal, "endpoints.html", endpoints=items)


@router.get("/endpoints/{name}")
def endpoint_detail_page(request: Request, name: str):
    principal = _session(request)
    if principal is None:
        return _to_login()
    endpoint = agent_service.get_endpoint(runtime.get_store(), principal, name)
    prices = agent_service.list_prices(runtime.get_store(), principal, name)["items"]
    return _render(request, principal, "endpoint_detail.html", e=endpoint,
                   prices=prices,
                   is_admin=principal.row["role"] in ("admin", "owner"))


@router.post("/endpoints/{name}/edit")
def endpoint_edit(request: Request, name: str, base_url: str = Form(""),
                  provider_api: str = Form(""), per_gpu_hour_usd: str = Form(""),
                  gpu_count: str = Form(""), is_active: str = Form(""),
                  next: str = Form("")):
    def fn(store, principal):
        changes = {}
        for field, value in (("base_url", base_url),
                             ("provider_api", provider_api),
                             ("per_gpu_hour_usd", per_gpu_hour_usd),
                             ("gpu_count", gpu_count)):
            if value != "":
                changes[field] = value
        if is_active in ("true", "false"):
            changes["is_active"] = is_active == "true"
        body = EndpointPatchBody(**changes)
        return agent_service.patch_endpoint(store, principal, name,
                                            body.model_dump(exclude_unset=True))
    return _act(request, _next(next), "/ui/endpoints/" + name, fn)


@router.post("/endpoints/{name}/prices")
def endpoint_add_price(request: Request, name: str, model: str = Form(""),
                       input_per_mtok: str = Form(""),
                       output_per_mtok: str = Form(""),
                       cache_read_per_mtok: str = Form(""),
                       next: str = Form("")):
    def fn(store, principal):
        changes = {"model": model, "input_per_mtok": input_per_mtok,
                   "output_per_mtok": output_per_mtok}
        if cache_read_per_mtok != "":
            changes["cache_read_per_mtok"] = cache_read_per_mtok
        body = PriceBody(**changes)
        return agent_service.put_price(store, principal, name,
                                       body.model_dump())
    return _act(request, _next(next), "/ui/endpoints/" + name, fn)


@router.post("/endpoints/{name}/prices/{price_id}/delete")
def endpoint_delete_price(request: Request, name: str, price_id: str,
                          next: str = Form("")):
    def fn(store, principal):
        return agent_service.delete_price(store, principal, name, price_id)
    return _act(request, _next(next), "/ui/endpoints/" + name, fn)


@router.get("/projects")
def projects_page(request: Request):
    principal = _session(request)
    if principal is None:
        return _to_login()
    store = runtime.get_store()
    projects = project_service.list_projects(store, principal, None, 200, None)
    tickets = ticket_service.list_tickets(store, principal,
                                          {"statuses": ["open", "in_progress"]},
                                          200, None)
    counts = {}
    for t in tickets["items"]:
        c = counts.setdefault(t["project_id"], {"open": 0, "in_progress": 0})
        c[t["status"]] += 1
    return _render(request, principal, "projects.html",
                   projects=projects["items"], counts=counts,
                   capped=tickets["next_cursor"] is not None)


@router.get("/projects/{key}")
def project_detail_page(request: Request, key: str):
    principal = _session(request)
    if principal is None:
        return _to_login()
    store = runtime.get_store()
    project = project_service.get_project(store, principal, key)
    role = project_service.my_role(store, principal, key)
    is_admin = RANK[role] >= RANK["admin"]
    permissions = []
    if is_admin:
        permissions = project_service.list_permissions(store, principal, key)["items"]
    return _render(request, principal, "project_detail.html", p=project,
                   role=role, is_admin=is_admin, permissions=permissions)


@router.post("/projects/{key}/edit")
def project_edit(request: Request, key: str, name: str = Form(""),
                 description: str = Form(""), status: str = Form(""),
                 default_requires_verdict: str = Form(""),
                 default_min_tier: str = Form(""),
                 default_max_attempts: str = Form(""),
                 record_only_types: str | None = Form(None),
                 ai_review: str | None = Form(None),
                 next: str = Form("")):
    def fn(store, principal):
        changes = {"description": description}
        if ai_review is not None:
            changes["ai_review"] = _parse_ai_review(ai_review)
        if record_only_types is not None:
            changes["record_only_types"] = [
                t for t in re.split(r"[\s,]+", record_only_types.strip()) if t]
        for field, value in (("name", name), ("status", status),
                             ("default_min_tier", default_min_tier),
                             ("default_max_attempts", default_max_attempts)):
            if value != "":
                changes[field] = value
        if default_requires_verdict in ("true", "false"):
            changes["default_requires_verdict"] = \
                default_requires_verdict == "true"
        body = ProjectPatchBody(**changes)
        return project_service.patch_project(store, principal, key,
                                             body.model_dump(exclude_unset=True))
    return _act(request, _next(next), "/ui/projects/" + key, fn)


def _parse_ai_review(text: str) -> dict:
    """``canon=autoapprove:75, other=reviewer:60`` -> the D29 mapping."""
    rules = {}
    for part in re.split(r"[\s,]+", text.strip()):
        if not part:
            continue
        m = re.fullmatch(r"([^=]+)=([^:]+):([0-9.]+)", part)
        if m is None:
            raise ApiError("validation_failed",
                           "Write AI review rules as type=reviewer:threshold.",
                           {"fields": ["ai_review"]})
        rules[m.group(1)] = {"reviewer": m.group(2),
                             "human_at_or_below": float(m.group(3))}
    return rules


@router.post("/projects/{key}/permissions")
def project_set_permission(request: Request, key: str, user_id: str = Form(""),
                           role: str = Form(""), next: str = Form("")):
    def fn(store, principal):
        body = PermissionBody(role=role)
        return project_service.put_permission(store, principal, key, user_id,
                                              body.role)
    return _act(request, _next(next), "/ui/projects/" + key, fn)


@router.post("/projects/{key}/permissions/{user_id}/delete")
def project_delete_permission(request: Request, key: str, user_id: str,
                              next: str = Form("")):
    def fn(store, principal):
        return project_service.delete_permission(store, principal, key, user_id)
    return _act(request, _next(next), "/ui/projects/" + key, fn)
