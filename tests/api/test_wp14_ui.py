"""WP-14 web UI: frame, login, activity. Job A1 part 1 (helpers, AC-78, 7.1/7.2 frame, AC-79).

The only spec is ../spec/. Every UI request passes follow_redirects=False;
pages are checked as status, headers and strings, no browser.
"""
import base64
import hashlib
import html
import concurrent.futures
import re
import threading
import urllib.parse
from datetime import datetime, timedelta, timezone

import pytest

from clockwork import clock, runtime

T0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)

# spec/02-conventions.md line 157: ticket statuses, in order.
STATUSES = ["open", "in_progress", "in_review", "blocked", "done",
            "needs_human", "cancelled"]

HEADINGS = ["Needs you", "Running", "Recent events"]


@pytest.fixture(autouse=True)
def _reset_clock():
    yield
    clock.set_for_tests(None)


def ui(user):
    return {"Cookie": "cwk_session=" + user["token"]}


def page(client, user, url, **params):
    r = client.get(url, headers=ui(user), params=params,
                   follow_redirects=False)
    assert r.status_code == 200, r.text[:300]
    assert r.headers["content-type"].startswith("text/html"), \
        r.headers["content-type"]
    return r.text


def to_login(r):
    assert r.status_code == 303, (r.status_code, r.text[:300])
    assert r.headers["location"] == "/ui/login", r.headers["location"]


def block(text, section_id):
    start = text.find('<section id="' + section_id + '"')
    assert start >= 0, "no <section id=\"{}\">".format(section_id)
    end = text.find("</section>", start)
    assert end >= 0, "no </section> after id=\"{}\"".format(section_id)
    return text[start:end]


def refs(text):
    return set(re.findall(r"\b[A-Z][A-Z0-9]+-\d{3,}\b", text))


def claim(client, agent, ticket):
    r = client.post("/api/v1/tickets/{}/claim".format(ticket["id"]),
                    headers=agent["headers"], json={})
    assert r.status_code == 201, r.text[:300]
    return r.json()["run"]


def complete(client, agent, run):
    r = client.post("/api/v1/runs/{}/complete".format(run["id"]),
                    headers=agent["headers"], json={"result_summary": "done"})
    assert r.status_code == 200, r.text[:300]


def agent_name(client, user, agent):
    r = client.get("/api/v1/agents/{}".format(agent["id"]),
                   headers=user["headers"])
    assert r.status_code == 200, r.text[:300]
    return r.json()["name"]


def hide(store, project, user):
    with store.transaction("system") as tx:
        tx.insert("project_permissions", {
            "project_id": project["id"],
            "user_id": user["id"],
            "role": "none",
        })


def scene(client, store, new_user, new_agent, new_project, new_ticket):
    clock.set_for_tests(T0)
    member = new_user(role="member")
    projects = {}
    for key in ("VIS", "OTH", "HID"):
        projects[key] = new_project(key=key)
    hide(store, projects["HID"], member)
    tickets = {}
    agents = {}
    runs = {}
    for key in ("VIS", "OTH", "HID"):
        project = projects[key]
        t1 = new_ticket(project, title=key + " running <b>bold</b>")
        tickets[t1["ref"]] = t1
        agents[t1["ref"]] = new_agent()
        runs[t1["ref"]] = claim(client, agents[t1["ref"]], t1)
        t2 = new_ticket(project, title=key + " review", requires_verdict=True)
        tickets[t2["ref"]] = t2
        agents[t2["ref"]] = new_agent()
        run2 = claim(client, agents[t2["ref"]], t2)
        complete(client, agents[t2["ref"]], run2)
        runs[t2["ref"]] = run2
        t3 = new_ticket(project, status="needs_human", title=key + " human")
        tickets[t3["ref"]] = t3
        t4 = new_ticket(project, status="blocked", title=key + " blocked",
                        blocked_reason=key + " reason text")
        tickets[t4["ref"]] = t4
        t5 = new_ticket(project, title=key + " open", priority="high",
                        type="bug")
        tickets[t5["ref"]] = t5
    return {
        "member": member,
        "projects": projects,
        "tickets": tickets,
        "agents": agents,
        "runs": runs,
    }


def element(text, element_id):
    needle = 'id="' + element_id + '"'
    n = text.count(needle)
    assert n == 1, "id=\"{}\" occurs {} times".format(element_id, n)
    return text[text.find(needle):]


def column(text, status):
    start = text.find('data-status="' + status + '"')
    assert start >= 0, "no data-status=\"{}\"" .format(status)
    end = text.find("</section>", start)
    assert end >= 0, "no </section> after data-status=\"{}\"" .format(status)
    return text[start:end]


def rows(text):
    return text.split('<tr class="ticket"')[1:]


def label(store, ticket, names):
    with store.transaction("system") as tx:
        tx.replace_labels(ticket["id"], names)


def many(new_ticket, project, n, **columns):
    return [new_ticket(project, **columns) for _ in range(n)]



# --- AC-78: the session -------------------------------------------------------

def test_ac_78_no_session_redirects(client, new_agent, new_user):
    for url in ("/ui/activity", "/ui/tickets", "/ui/",
                "/ui/fragments/activity", "/ui/fragments/tickets"):
        r = client.get(url, follow_redirects=False)
        to_login(r)
    r = client.post("/ui/logout", follow_redirects=False)
    to_login(r)
    r = client.get("/ui/activity",
                   headers={"Cookie": "cwk_session=cwk_nonsense"},
                   follow_redirects=False)
    to_login(r)
    agent = new_agent()
    r = client.get("/ui/activity",
                   headers={"Cookie": "cwk_session=" + agent["token"]},
                   follow_redirects=False)
    to_login(r)
    inactive = new_user(is_active=False)
    r = client.get("/ui/activity", headers=ui(inactive),
                   follow_redirects=False)
    to_login(r)


def test_ac_78_login_page_is_public(client):
    r = client.get("/ui/login", follow_redirects=False)
    assert r.status_code == 200, r.text[:300]
    assert r.headers["content-type"].startswith("text/html")
    for needle in ('method="post"', 'action="/ui/login"', 'name="email"',
                   'name="password"', 'type="password"'):
        assert needle in r.text, needle
    assert 'href="/ui/tickets"' not in r.text


def test_ac_78_login_sets_cookie(client, new_user):
    user = new_user()
    r = client.post("/ui/login",
                    data={"email": user["email"], "password": user["password"]},
                    follow_redirects=False)
    assert r.status_code == 303, r.text[:300]
    assert r.headers["location"] == "/ui/activity", r.headers["location"]
    c = r.headers["set-cookie"]
    assert c.startswith("cwk_session=cwk_"), c
    cl = c.lower()
    for needle in ("httponly", "samesite=strict", "path=/", "max-age=604800"):
        assert needle in cl, (needle, c)
    assert "secure" not in cl, c
    token = c.split(";")[0].split("=", 1)[1]
    r = client.get("/api/v1/auth/me",
                   headers={"Authorization": "Bearer " + token})
    assert r.status_code == 200, r.text[:300]
    assert r.json()["user"]["id"] == user["id"]
    r = client.get("/ui/activity", follow_redirects=False)
    assert r.status_code == 200, r.text[:300]
    r = client.post("/ui/login",
                    data={"email": user["email"].upper(),
                          "password": user["password"]},
                    follow_redirects=False)
    assert r.status_code == 303, r.text[:300]
    assert r.headers["location"] == "/ui/activity"


def test_ac_78_cookie_follows_settings(client, new_user, monkeypatch):
    monkeypatch.setattr(runtime.get_settings(), "cookie_secure", True)
    monkeypatch.setattr(runtime.get_settings(), "session_ttl_hours", 1)
    clock.set_for_tests(T0)
    user = new_user()
    r = client.post("/ui/login",
                    data={"email": user["email"], "password": user["password"]},
                    follow_redirects=False)
    assert r.status_code == 303, r.text[:300]
    c = r.headers["set-cookie"]
    cl = c.lower()
    assert "secure" in cl, c
    assert "max-age=3600" in cl, c
    token = c.split(";")[0].split("=", 1)[1]
    clock.set_for_tests(T0 + timedelta(minutes=61))
    r = client.get("/ui/activity",
                   headers={"Cookie": "cwk_session=" + token},
                   follow_redirects=False)
    to_login(r)


def test_ac_78_wrong_password(client, new_user):
    user = new_user()
    inactive = new_user(is_active=False)
    r1 = client.post("/ui/login",
                     data={"email": user["email"], "password": "wrong"},
                     follow_redirects=False)
    r2 = client.post("/ui/login",
                     data={"email": "nobody@example.com",
                           "password": "wrong"},
                     follow_redirects=False)
    r3 = client.post("/ui/login",
                     data={"email": inactive["email"],
                           "password": inactive["password"]},
                     follow_redirects=False)
    for r in (r1, r2, r3):
        assert r.status_code == 200, r.status_code
        assert "Wrong email or password." in r.text
        assert 'action="/ui/login"' in r.text
        assert "set-cookie" not in r.headers
    assert r1.text == r2.text == r3.text


def test_ac_78_logout(client, new_user):
    user = new_user()
    r = client.post("/ui/login",
                    data={"email": user["email"], "password": user["password"]},
                    follow_redirects=False)
    assert r.status_code == 303, r.text[:300]
    token = r.headers["set-cookie"].split(";")[0].split("=", 1)[1]
    r = client.post("/ui/logout", follow_redirects=False)
    assert r.status_code == 303, r.status_code
    assert r.headers["location"] == "/ui/login", r.headers["location"]
    c = r.headers["set-cookie"]
    assert c.startswith("cwk_session="), c
    assert "max-age=0" in c.lower(), c
    r = client.get("/api/v1/auth/me",
                   headers={"Authorization": "Bearer " + token})
    assert r.status_code == 401, r.status_code
    client.cookies.clear()
    r = client.get("/ui/activity",
                   headers={"Cookie": "cwk_session=" + token},
                   follow_redirects=False)
    to_login(r)


def test_ac_78_root_redirects(client, new_user):
    user = new_user()
    r = client.get("/ui/", headers=ui(user), follow_redirects=False)
    assert r.status_code == 303, r.status_code
    assert r.headers["location"] == "/ui/activity", r.headers["location"]


# --- 7.1 / 7.2: the frame -----------------------------------------------------

def test_s72_navigation(client, new_user):
    for role in ("member", "viewer", "none"):
        user = new_user(role=role)
        text = page(client, user, "/ui/activity")
        for href in ('href="/ui/activity"', 'href="/ui/tickets"',
                     'href="/ui/costs"', 'href="/ui/agents"',
                     'href="/ui/endpoints"', 'href="/ui/projects"',
                     'href="/ui/tokens"'):
            assert href in text, (role, href)
        assert 'action="/ui/logout"' in text, role
        assert "Log out" in text, role
        assert 'href="/ui/users"' not in text, role
    for role in ("admin", "owner"):
        user = new_user(role=role)
        text = page(client, user, "/ui/activity")
        assert 'href="/ui/users"' in text, role


def test_s71_error_banner_is_escaped(client, new_user):
    member = new_user(role="member")
    text = page(client, member, "/ui/activity",
                error="<script>alert(1)</script> & co")
    assert 'id="error-banner"' in text
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co" in text
    assert "<script>alert(1)" not in text
    text = page(client, member, "/ui/activity")
    assert 'id="error-banner"' not in text


def test_s71_static_files(client):
    r = client.get("/ui/static/htmx.min.js", follow_redirects=False)
    assert r.status_code == 200, r.status_code
    spec_line = open("spec/07-web-ui.md").readlines()[24]
    expected = spec_line.split("sha384:", 1)[1].strip()
    got = base64.b64encode(hashlib.sha384(r.content).digest()).decode()
    assert got == expected, (got, expected)
    r = client.get("/ui/static/app.css", follow_redirects=False)
    assert r.status_code == 200, r.status_code
    assert r.headers["content-type"].startswith("text/css"), \
        r.headers["content-type"]
    assert r.text.strip() != ""
    r = client.get("/ui/static/nothing.js", follow_redirects=False)
    assert r.status_code == 404, r.status_code


def test_s71_no_script_from_another_host(client, new_user):
    member = new_user(role="member")
    text = page(client, member, "/ui/activity")
    assert 'src="/ui/static/htmx.min.js"' in text
    assert 'href="/ui/static/app.css"' in text
    values = re.findall(r'(?:src|href|action|hx-get)="([^"]*)"', text)
    for value in values:
        assert value.startswith("/ui/"), value
    assert "http://" not in text
    assert "https://" not in text
    assert text.count("<script") == 1


# --- AC-79: the activity page --------------------------------------------------

def test_ac_79_running(client, store, new_user, new_agent, new_project,
                       new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    clock.set_for_tests(T0 + timedelta(seconds=90))
    b = block(page(client, member, "/ui/activity"), "running")
    assert "VIS-001" in b
    assert "OTH-001" in b
    assert agent_name(client, member, s["agents"]["VIS-001"]) in b
    assert "qwen3.8:27b" in b
    assert "&lt;b&gt;bold&lt;/b&gt;" in b
    assert "<td class=\"heartbeat stale\">90</td>" in b
    assert "2026-12-01 12:00" in b
    assert "$0.0000" in b
    assert "<b>bold</b>" not in b
    assert b.index("VIS-001") < b.index("OTH-001")
    assert refs(b) == {"VIS-001", "OTH-001"}
    clock.set_for_tests(T0 + timedelta(seconds=30))
    b = block(page(client, member, "/ui/activity"), "running")
    assert "<td class=\"heartbeat\">30</td>" in b
    assert "stale" not in b
    clock.set_for_tests(T0 + timedelta(seconds=60))
    b = block(page(client, member, "/ui/activity"), "running")
    assert "<td class=\"heartbeat\">60</td>" in b
    assert "stale" not in b


def test_ac_79_waiting_for_review(client, store, new_user, new_agent,
                                  new_project, new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    vis = s["projects"]["VIS"]
    t6 = new_ticket(vis, title="VIS check verdict", requires_verdict=True,
                    machine_check_command="pytest -q")
    t7 = new_ticket(vis, title="VIS check only", requires_verdict=False,
                    machine_check_command="pytest -q")
    a6 = new_agent()
    run6 = claim(client, a6, t6)
    complete(client, a6, run6)
    a7 = new_agent()
    run7 = claim(client, a7, t7)
    complete(client, a7, run7)
    text = page(client, member, "/ui/activity")
    b = block(text, "needs-you") + block(text, "ai-review")
    rows = b.split("<tr")
    def reason(ref):
        row = next(r for r in rows if ref in r)
        return re.search(r'data-reason="(\w+)"', row).group(1), row
    key, row = reason("VIS-002")
    assert key == "verdict" and "VIS review" in row and "Decide" in row
    assert reason("OTH-002")[0] == "verdict"
    key, row = reason("VIS-006")
    assert key == "check" and "then a verdict" in row
    key, row = reason("VIS-007")
    assert key == "check" and "then a verdict" not in row
    assert "<h3>Verdict" in block(text, "needs-you")
    assert "<h3>Machine check" in block(text, "ai-review")
    assert "No AI reviewer for task" in block(text, "needs-you")


def test_ac_79_needs_attention(client, store, new_user, new_agent,
                               new_project, new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    b = block(page(client, s["member"], "/ui/activity"), "needs-you")
    assert refs(b) == {"VIS-002", "OTH-002", "VIS-003", "VIS-004", "OTH-003", "OTH-004"}
    rows = b.split("<tr")
    row3 = next(r for r in rows if "VIS-003" in r)
    assert 'data-reason="timed_out"' in row3
    assert "VIS human" in row3
    row4 = next(r for r in rows if "VIS-004" in r)
    assert 'data-reason="blocked"' in row4
    assert "VIS reason text" in row4
    assert "<h3>Timed out or failed" in b and "<h3>Blocked" in b


def test_ac_79_recent_events(client, store, new_user, new_agent,
                             new_project, new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    b = block(page(client, member, "/ui/activity"), "events")
    assert "claimed" in b
    assert "run_completed" in b
    assert "VIS-001" in b
    assert "2026-12-01 12:00" in b
    assert "agent:" + s["agents"]["VIS-001"]["id"] in b
    assert "HID" not in b
    rows = b.split('<tr class="event"')
    first = rows[1].split("</tr>")[0]
    assert "OTH-002" in first
    assert "run_completed" in first
    for n in range(55):
        r = client.post(
            "/api/v1/tickets/{}/comments".format(s["tickets"]["VIS-005"]["id"]),
            headers=member["headers"], json={"body": "note {}".format(n)})
        assert r.status_code == 201, r.text[:300]
    b = block(page(client, member, "/ui/activity"), "events")
    assert b.count('<tr class="event"') == 50
    for row in b.split('<tr class="event"')[1:]:
        row = row.split("</tr>")[0]
        assert "VIS-005" in row
        assert "commented" in row


def test_ac_79_hidden_project(client, store, new_user, new_agent,
                              new_project, new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    text = page(client, member, "/ui/activity")
    assert "HID" not in text
    hid = s["projects"]["HID"]
    owner = new_user(role="owner")
    hide(store, hid, owner)
    text = page(client, owner, "/ui/activity")
    b = block(text, "running")
    assert "HID-001" in b
    b = block(text, "needs-you")
    assert "HID-002" in b
    assert "HID-003" in b
    assert "HID-004" in b
    nobody = new_user(role="none")
    r = client.get("/ui/activity", headers=ui(nobody),
                   follow_redirects=False)
    assert r.status_code == 200, r.text[:300]
    assert refs(r.text) == set()


def test_ac_79_empty(client, new_user):
    member = new_user(role="member")
    r = client.get("/ui/activity", headers=ui(member),
                   follow_redirects=False)
    assert r.status_code == 200, r.text[:300]
    assert r.headers["content-type"].startswith("text/html")
    text = r.text
    positions = []
    for heading in HEADINGS:
        marker = "<h2>" + heading + "</h2>"
        assert marker in text, marker
        positions.append(text.index(marker))
    assert positions == sorted(positions)
    for section_id in ("needs-you", "running", "events"):
        assert '<section id="' + section_id + '">' in text, section_id
    assert refs(text) == set()


# --- AC-80: the tickets table -------------------------------------------------

def test_ac_80_table_lists_refs(client, store, new_user, new_agent,
                                new_project, new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    label(store, s["tickets"]["VIS-005"], ["alpha", "beta"])
    with store.transaction("system") as tx:
        tx.update("tickets", {"id": s["tickets"]["VIS-005"]["id"]},
                  {"assignee_agent_id": s["agents"]["VIS-001"]["id"]})
    t = page(client, member, "/ui/tickets")
    assert refs(element(t, "tickets")) == {
        "VIS-001", "VIS-002", "VIS-003", "VIS-004", "VIS-005",
        "OTH-001", "OTH-002", "OTH-003", "OTH-004", "OTH-005"}
    assert "HID" not in t
    assert 'id="ticket-table"' in t
    assert 'id="board"' not in t
    row = [piece for piece in rows(t) if "VIS-005" in piece]
    assert len(row) == 1, len(row)
    row = row[0]
    assert '<a href="/ui/tickets/VIS-005">VIS-005</a>' in row
    for needle in ("VIS open", "bug", "open", "high", "0 of 3", "alpha",
                   "beta", "2026-12-01 12:00"):
        assert needle in row, needle
    assert agent_name(client, member, s["agents"]["VIS-001"]) in row
    row1 = [piece for piece in rows(t) if "VIS-001" in piece][0]
    assert "&lt;b&gt;bold&lt;/b&gt;" in row1
    assert "<b>bold</b>" not in row1
    assert t.index("OTH-005") < t.index("VIS-001")


def test_ac_80_filters(client, store, new_user, new_agent, new_project,
                       new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    label(store, s["tickets"]["VIS-005"], ["alpha"])
    label(store, s["tickets"]["HID-005"], ["alpha"])
    with store.transaction("system") as tx:
        tx.update("tickets", {"id": s["tickets"]["VIS-005"]["id"]},
                  {"assignee_agent_id": s["agents"]["VIS-001"]["id"]})
        tx.update("tickets", {"id": s["tickets"]["HID-005"]["id"]},
                  {"assignee_agent_id": s["agents"]["VIS-001"]["id"]})
    vis = {"VIS-001", "VIS-002", "VIS-003", "VIS-004", "VIS-005"}
    oth = {"OTH-001", "OTH-002", "OTH-003", "OTH-004", "OTH-005"}
    cases = [
        ({"project": "VIS"}, vis),
        ({"project": s["projects"]["VIS"]["id"]}, vis),
        ({"status": "blocked"}, {"VIS-004", "OTH-004"}),
        ({"type": "bug"}, {"VIS-005", "OTH-005"}),
        ({"priority": "high"}, {"VIS-005", "OTH-005"}),
        ({"label": "alpha"}, {"VIS-005"}),
        ({"assignee": s["agents"]["VIS-001"]["id"]}, {"VIS-005"}),
        ({"ready": "true"}, {"VIS-005", "OTH-005"}),
        ({"ready": "false"}, (vis | oth) - {"VIS-005", "OTH-005"}),
        ({"project": "OTH", "status": "in_review"}, {"OTH-002"}),
        ({"project": "VIS", "status": ""}, vis),
        ({"status": "bogus"}, set()),
        ({"project": "NOPE"}, set()),
        ({"project": "HID"}, set()),
        ({"project": s["projects"]["HID"]["id"]}, set()),
    ]
    for params, want in cases:
        t = page(client, member, "/ui/tickets", **params)
        assert refs(element(t, "tickets")) == want, (params, want)
        assert "HID" not in t, (params, t[:300])
        assert 'id="filters"' in t, params
    t = page(client, member, "/ui/tickets", project="VIS")
    opt = re.search(r'<option[^>]*value="VIS"[^>]*>', t)
    assert opt is not None
    assert re.search(r'<option[^>]*value="VIS"[^>]*selected', opt.group(0)) \
        or re.search(r'<option[^>]*selected[^>]*value="VIS"[^>]*>', opt.group(0))


def test_ac_80_paging(client, store, new_user, new_agent, new_project,
                      new_ticket):
    member = new_user(role="member")
    pag = new_project(key="PAG", grants={member["id"]: "member"})
    oth = new_project(key="OTH", grants={member["id"]: "member"})
    many(new_ticket, pag, 55)
    many(new_ticket, oth, 3)
    t1 = page(client, member, "/ui/tickets", project="PAG")
    assert len(rows(t1)) == 50
    m = re.search(r'id="next-page" href="([^"]+)"', t1)
    assert m is not None
    url = html.unescape(m.group(1))
    assert url.startswith("/ui/tickets?")
    assert "project=PAG" in url
    assert "cursor=" in url
    r = client.get(url, headers=ui(member), follow_redirects=False)
    assert r.status_code == 200, r.text[:300]
    t2 = r.text
    assert len(rows(t2)) == 5
    assert 'id="next-page"' not in t2
    all_refs = refs(element(t1, "tickets")) | refs(element(t2, "tickets"))
    assert len(all_refs) == 55
    assert all(r.startswith("PAG-") for r in all_refs)
    t = page(client, member, "/ui/tickets")
    assert len(rows(t)) == 50


def test_ac_80_board(client, store, new_user, new_agent, new_project,
                     new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    t = page(client, member, "/ui/tickets", layout="board")
    assert re.findall(r'data-status="([a-z_]+)"', t) == STATUSES
    assert 'id="board"' in t
    assert 'id="ticket-table"' not in t
    assert refs(column(t, "open")) == {"VIS-005", "OTH-005"}
    assert refs(column(t, "in_progress")) == {"VIS-001", "OTH-001"}
    assert refs(column(t, "in_review")) == {"VIS-002", "OTH-002"}
    assert refs(column(t, "needs_human")) == {"VIS-003", "OTH-003"}
    assert refs(column(t, "blocked")) == {"VIS-004", "OTH-004"}
    assert refs(column(t, "done")) == set()
    assert refs(column(t, "cancelled")) == set()
    open_col = column(t, "open")
    assert "VIS open" in open_col
    assert "high" in open_col
    assert "HID" not in t
    board = element(t, "board")
    assert "<form" not in board
    assert "draggable" not in board
    assert "<button" not in board
    t = page(client, member, "/ui/tickets", layout="board", project="VIS")
    union = set()
    for status in STATUSES:
        union |= refs(column(t, status))
    assert union == {"VIS-001", "VIS-002", "VIS-003", "VIS-004", "VIS-005"}
    t = page(client, member, "/ui/tickets", layout="bogus")
    assert 'id="ticket-table"' in t
    assert 'id="board"' not in t


def test_ac_80_board_limit(client, store, new_user, new_agent, new_project,
                           new_ticket):
    member = new_user(role="member")
    big = new_project(key="BIG", grants={member["id"]: "member"})
    many(new_ticket, big, 200)
    t = page(client, member, "/ui/tickets", layout="board", project="BIG")
    assert len(refs(element(t, "board"))) == 200
    assert 'id="board-more"' not in t
    new_ticket(big)
    t = page(client, member, "/ui/tickets", layout="board", project="BIG")
    assert len(refs(element(t, "board"))) == 200
    assert '<p id="board-more">Showing 200 tickets; more exist.</p>' in t


def test_ac_80_no_form_works_a_ticket(client, store, new_user, new_agent,
                                      new_project, new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    texts = []
    r = client.get("/ui/login", follow_redirects=False)
    assert r.status_code == 200
    texts.append(r.text)
    texts.append(page(client, member, "/ui/activity"))
    texts.append(page(client, member, "/ui/tickets"))
    texts.append(page(client, member, "/ui/tickets", layout="board"))
    texts.append(page(client, member, "/ui/fragments/activity"))
    texts.append(page(client, member, "/ui/fragments/tickets"))
    combined = "\n".join(texts)
    for form in re.findall(r"<form[^>]*>", combined):
        if 'method="post"' in form:
            assert 'action="/ui/login"' in form or 'action="/ui/logout"' in form, form
    for attr in ("action", "hx-post", "hx-put", "hx-delete", "formaction"):
        for value in re.findall(attr + r'="([^"]*)"', combined):
            assert not re.search(r"claim|complete|fail|heartbeat|usage", value), \
                (attr, value)
    assert "hx-post" not in combined


def test_ac_80_roles_can_watch(client, store, new_user, new_agent,
                               new_project, new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    vis_refs = {"VIS-001", "VIS-002", "VIS-003", "VIS-004", "VIS-005"}
    viewer = new_user(role="viewer")
    t = page(client, viewer, "/ui/tickets")
    assert refs(element(t, "tickets")) == set(s["tickets"])
    outsider = new_user(role="none")
    with store.transaction("system") as tx:
        tx.insert("project_permissions", {
            "project_id": s["projects"]["VIS"]["id"],
            "user_id": outsider["id"],
            "role": "viewer",
        })
    t = page(client, outsider, "/ui/tickets")
    assert refs(element(t, "tickets")) == vis_refs
    t = page(client, outsider, "/ui/activity")
    assert refs(t) <= vis_refs
    assert "VIS-001" in refs(t)


# --- AC-81: fragments, hidden projects, locks ---------------------------------

def test_ac_81_activity_fragment_is_the_page_markup(client, store, new_user,
                                                    new_agent, new_project,
                                                    new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    clock.set_for_tests(T0 + timedelta(seconds=90))
    full = page(client, member, "/ui/activity")
    frag = page(client, member, "/ui/fragments/activity")
    assert frag.strip() != ""
    assert frag.strip() in full
    assert "VIS-001" in frag
    for section_id in ("needs-you", "running", "events"):
        assert '<section id="' + section_id + '">' in frag, section_id
    for needle in ("<html", "<nav", "<form", "<script"):
        assert needle not in frag, needle
    assert re.search(
        r'<div id="activity" hx-get="/ui/fragments/activity" '
        r'hx-trigger="every 10s" hx-swap="innerHTML">', full)


def test_ac_81_tickets_fragment_is_the_page_markup(client, store, new_user,
                                                   new_agent, new_project,
                                                   new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    for params in ({},
                   {"layout": "board"},
                   {"project": "VIS", "status": "open"},
                   {"project": "VIS", "layout": "board", "priority": "high"}):
        full = page(client, member, "/ui/tickets", **params)
        frag = page(client, member, "/ui/fragments/tickets", **params)
        assert frag.strip() != ""
        assert frag.strip() in full
        assert refs(frag) == refs(element(full, "tickets"))
        for needle in ("<form", "<nav", "<html"):
            assert needle not in frag, needle
        tag = re.search(r'<div id="tickets"[^>]*>', full).group(0)
        hx = html.unescape(re.search(r'hx-get="([^"]*)"', tag).group(1))
        assert "?" in hx, hx
        got = urllib.parse.parse_qs(hx.split("?", 1)[1])
        assert got == {k: [v] for k, v in params.items()}, (got, params)
        assert 'hx-trigger="every 30s"' in tag
        assert 'hx-swap="innerHTML"' in tag


def test_ac_81_hidden_project_never_appears(client, store, new_user, new_agent,
                                             new_project, new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    label(store, s["tickets"]["HID-005"], ["alpha"])
    label(store, s["tickets"]["VIS-005"], ["alpha"])
    hid_id = s["projects"]["HID"]["id"]
    param_sets = [
        {"layout": "board"},
        {"project": "HID"},
        {"project": hid_id},
        {"label": "alpha"},
        {"status": "needs_human"},
        {"type": "bug"},
    ]
    for url in ("/ui/activity", "/ui/fragments/activity", "/ui/tickets",
                "/ui/fragments/tickets"):
        t = page(client, member, url)
        assert "HID" not in t, (url, t[:300])
    for params in param_sets:
        for url in ("/ui/tickets", "/ui/fragments/tickets"):
            t = page(client, member, url, **params)
            assert "HID" not in t, (url, params, t[:300])
    with store.transaction("system") as tx:
        tx.delete("project_permissions", {
            "project_id": hid_id,
            "user_id": member["id"],
        })
    t = page(client, member, "/ui/tickets", project="HID")
    assert refs(element(t, "tickets")) == {
        "HID-001", "HID-002", "HID-003", "HID-004", "HID-005"}
    t = page(client, member, "/ui/activity")
    assert "HID-001" in t


def test_ac_81_fragments_need_a_session(client, store, new_user, new_agent,
                                        new_project, new_ticket):
    scene(client, store, new_user, new_agent, new_project, new_ticket)
    r = client.get("/ui/fragments/tickets", params={"layout": "board"},
                   follow_redirects=False)
    to_login(r)
    assert "VIS" not in r.text
    r = client.get("/ui/tickets", params={"project": "VIS"},
                   follow_redirects=False)
    to_login(r)
    assert "VIS" not in r.text


def test_ac_81_pages_take_no_row_lock(client, store, new_user, new_agent,
                                      new_project, new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    ticket_id = s["tickets"]["VIS-001"]["id"]
    run_id = s["runs"]["VIS-001"]["id"]
    locked = threading.Event()
    release = threading.Event()

    def worker():
        with store.transaction("system") as tx:
            tx.get("tickets", {"id": ticket_id}, for_update=True)
            tx.get("runs", {"id": run_id}, for_update=True)
            locked.set()
            assert release.wait(timeout=10)

    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        future = pool.submit(worker)
        assert locked.wait(timeout=10)
        t = page(client, member, "/ui/activity")
        assert "VIS-001" in t
        t = page(client, member, "/ui/tickets")
        assert "VIS-001" in t
        t = page(client, member, "/ui/tickets", layout="board")
        assert "VIS-001" in t
        t = page(client, member, "/ui/fragments/activity")
        assert "VIS-001" in t
        t = page(client, member, "/ui/fragments/tickets")
        assert "VIS-001" in t
        assert not future.done()
        release.set()
        future.result(timeout=30)


def test_ac_81_pages_write_nothing(client, store, new_user, new_agent,
                                   new_project, new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    r = client.get("/api/v1/events", params={"after": "latest"},
                   headers=member["headers"])
    assert r.status_code == 200, r.text[:300]
    n = r.json()["next_after"]
    r = client.get("/api/v1/tickets/VIS-001", headers=member["headers"])
    assert r.status_code == 200, r.text[:300]
    u = r.json()["updated_at"]
    page(client, member, "/ui/activity")
    page(client, member, "/ui/tickets")
    page(client, member, "/ui/tickets", layout="board")
    page(client, member, "/ui/fragments/activity")
    page(client, member, "/ui/fragments/tickets")
    r = client.get("/api/v1/events", params={"after": "latest"},
                   headers=member["headers"])
    assert r.status_code == 200, r.text[:300]
    assert r.json()["next_after"] == n
    r = client.get("/api/v1/tickets/VIS-001", headers=member["headers"])
    assert r.status_code == 200, r.text[:300]
    assert r.json()["updated_at"] == u


def test_needs_you_nav_count(client, store, new_user, new_agent, new_project,
                             new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    text = page(client, member, "/ui/tickets")
    total = block(page(client, member, "/ui/activity"), "needs-you").count("<tr data-reason=")
    assert total == 6
    assert re.search(r'Activity <span class="nav-count"[^>]*>6</span>', text)
    nobody = new_user(role="none")
    assert 'class="nav-count"' not in page(client, nobody, "/ui/tickets")


def test_needs_you_counts_past_one_page_and_caps_rows_per_type(
        client, store, new_user, new_agent, new_project, new_ticket, monkeypatch):
    from clockwork.ui import routes
    monkeypatch.setattr(routes, "NEEDS_YOU_SHOWN", 2)
    member = new_user(role="member")
    p = new_project(key="BIG")
    for n in range(4):
        t = new_ticket(p, title="big render {}".format(n), type="render",
                       requires_verdict=True)
        a = new_agent()
        complete(client, a, claim(client, a, t))
    t = new_ticket(p, title="one canon", type="canon", requires_verdict=True)
    a = new_agent()
    complete(client, a, claim(client, a, t))
    text = page(client, member, "/ui/activity")
    b = block(text, "needs-you")
    assert re.search(r'<h3>Verdict <span class="count">5</span>', b)
    assert b.index("<h4>canon") < b.index("<h4>render")
    assert b.count('<tr data-reason="verdict">') == 3
    assert "2 more render" in b
    assert 'href="/ui/tickets?status=in_review&amp;type=render"' in b
    assert re.search(r'Activity <span class="nav-count"[^>]*>5</span>', text)


# --- layout is a view toggle, not a filter (owner, 2026-12-11) -------------------

def test_layout_toggle_is_outside_the_filter_form(client, store, new_user, new_agent,
                                                  new_project, new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    t = page(client, s["member"], "/ui/tickets", project="VIS", status="open")
    form = t[t.index('<form method="get" action="/ui/tickets" id="filters">'):]
    form = form[:form.index("</form>")]
    assert 'name="layout"' not in form
    toggle = re.search(r'<div class="layout-toggle"[^>]*>(.*?)</div>', t, re.S).group(1)
    hrefs = [html.unescape(h) for h in re.findall(r'href="([^"]*)"', toggle)]
    back = urllib.parse.quote("/ui/tickets?project=VIS&status=open", safe="/")
    assert hrefs == ["/ui/layout?to=table&back=" + back, "/ui/layout?to=board&back=" + back]


def test_layout_toggle_keeps_filters_and_filters_keep_layout(
        client, store, new_user, new_agent, new_project, new_ticket):
    s = scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    r = client.get("/ui/layout", params={"to": "board",
                                         "back": "/ui/tickets?project=VIS&status=open"},
                   headers=ui(member), follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/ui/tickets?project=VIS&status=open"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("cwk_layout=board")
    headers = {"Cookie": ui(member)["Cookie"] + "; cwk_layout=board"}
    # the filtered list comes back as a board; a new filter keeps the board
    for params in ({"project": "VIS", "status": "open"}, {"project": "OTH"}):
        t = client.get("/ui/tickets", params=params, headers=headers).text
        assert 'id="board"' in t and 'id="ticket-table"' not in t
        assert "layout=" not in re.search(r'<div id="tickets"[^>]*>', t).group(0)
        frag = client.get("/ui/fragments/tickets", params=params, headers=headers).text
        assert 'id="board"' in frag
    # an explicit ?layout= wins and is remembered
    r = client.get("/ui/tickets", params={"layout": "table"}, headers=headers)
    assert 'id="ticket-table"' in r.text
    assert r.headers["set-cookie"].startswith("cwk_layout=table")


def test_layout_toggle_returns_only_to_the_tickets_list(client, new_user):
    member = new_user(role="member")
    for back in ("https://evil.example/", "//evil.example/ui/tickets", "/ui/users"):
        r = client.get("/ui/layout", params={"to": "board", "back": back},
                       headers=ui(member), follow_redirects=False)
        assert r.headers["location"] == "/ui/tickets", back
    to_login(client.get("/ui/layout", params={"to": "board"}, follow_redirects=False))


# --- D29: AI review vs needs you ------------------------------------------------------

_VERIFIERS = iter(range(1, 1000))


def _verifier(client, owner):
    """A verifier agent with a token, made through the API."""
    name = "d29-reviewer-{}".format(next(_VERIFIERS))
    r = client.post("/api/v1/agents", headers=owner["headers"],
                    json={"name": name, "role": "verifier"})
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    r = client.post("/api/v1/auth/tokens", headers=owner["headers"],
                    json={"principal": "agent:" + aid, "name": "t"})
    assert r.status_code == 201, r.text
    token = r.json()["token"]
    return {"id": aid, "name": name, "headers": {"Authorization": "Bearer " + token}}


def test_d29_ai_review_routes_by_grade_and_hand_off(client, store, new_user, new_agent,
                                                   new_project, new_ticket):
    owner = new_user(role="owner")
    p = new_project(key="AIR")
    reviewer = _verifier(client, owner)
    rname = reviewer["name"]
    r = client.patch("/api/v1/projects/AIR", headers=owner["headers"],
                     json={"ai_review": {"canon": {"reviewer": rname, "human_at_or_below": 75}}})
    assert r.status_code == 200, r.text
    assert r.json()["ai_review"] == {"canon": {"reviewer": rname, "human_at_or_below": 75.0}}
    worker = new_agent()
    bad = client.patch("/api/v1/projects/AIR", headers=owner["headers"],
                       json={"ai_review": {"canon": {"reviewer": agent_name(client, owner, worker),
                                                     "human_at_or_below": 75}}})
    assert bad.status_code == 422, bad.text

    def run_with(title, type_, confidence):
        t = new_ticket(p, title=title, type=type_, requires_verdict=True)
        a = new_agent()
        run = claim(client, a, t)
        body = {"result_summary": "done"}
        if confidence is not None:
            body["confidence"] = confidence
        rr = client.post("/api/v1/runs/{}/complete".format(run["id"]),
                         headers=a["headers"], json=body)
        assert rr.status_code == 200, rr.text
        return t, run, a

    high, _, _ = run_with("canon high", "canon", 82)
    low, _, _ = run_with("canon low", "canon", 65)
    edge, _, _ = run_with("canon edge", "canon", 75)
    nograde, _, _ = run_with("canon none", "canon", None)
    other, _, _ = run_with("render any", "render", 90)
    handed, hrun, hagent = run_with("canon handed", "canon", 95)

    # the run's own agent may not hand off; the reviewer may, once
    r = client.post("/api/v1/runs/{}/handoff".format(hrun["id"]), headers=hagent["headers"],
                    json={"reason": "x"})
    assert r.status_code == 403, r.text
    r = client.post("/api/v1/runs/{}/handoff".format(hrun["id"]), headers=reviewer["headers"],
                    json={"reason": "hands look wrong in the quote"})
    assert r.status_code == 200, r.text
    assert r.json()["run"]["handoff_reason"] == "hands look wrong in the quote"
    assert r.json()["ticket"]["status"] == "in_review"
    r = client.post("/api/v1/runs/{}/handoff".format(hrun["id"]), headers=reviewer["headers"],
                    json={"reason": "again"})
    assert r.status_code == 409, r.text

    text = page(client, owner, "/ui/activity")
    you, ai = block(text, "needs-you"), block(text, "ai-review")
    assert refs(ai) == {high["ref"]}
    assert "Grade 82 &gt; 75; waiting on " + rname in ai
    for t, why in ((low, "Grade 65 ≤ 75"), (edge, "Grade 75 ≤ 75"),
                   (nograde, "No grade reported"), (other, "No AI reviewer for render"),
                   (handed, "Handed to you by " + rname + " (grade 95): hands look wrong")):
        row = next(x for x in you.split("<tr") if t["ref"] in x)
        assert why in html.unescape(row), (t["ref"], row)
    assert re.search(r'Activity <span class="nav-count"[^>]*>5</span>', text)

    # the reviewer passes the high one: it leaves both lists
    r = client.post("/api/v1/runs/{}/verdict".format(
        client.get("/api/v1/tickets/" + high["ref"], headers=owner["headers"]).json()["claimant_run_id"]),
        headers=reviewer["headers"], json={"passed": True})
    assert r.status_code == 201, r.text
    text = page(client, owner, "/ui/activity")
    assert high["ref"] not in block(text, "needs-you") + block(text, "ai-review")


def test_d29_project_page_edits_ai_review(client, new_user, new_agent, new_project):
    owner = new_user(role="owner")
    new_project(key="AIE")
    rname = _verifier(client, owner)["name"]
    r = client.post("/ui/projects/AIE/edit", headers=ui(owner), follow_redirects=False,
                    data={"description": "", "ai_review": "canon={}:75".format(rname),
                          "next": "/ui/projects/AIE"})
    assert r.status_code == 303, r.text
    got = client.get("/api/v1/projects/AIE", headers=owner["headers"]).json()["ai_review"]
    assert got == {"canon": {"reviewer": rname, "human_at_or_below": 75.0}}
    t = page(client, owner, "/ui/projects/AIE")
    assert "canon → {}, you decide at or below 75".format(rname) in html.unescape(t)
