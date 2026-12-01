"""WP-14 web UI: frame, login, activity. Job A1 part 1 (helpers, AC-78, 7.1/7.2 frame, AC-79).

The only spec is ../spec/. Every UI request passes follow_redirects=False;
pages are checked as status, headers and strings, no browser.
"""
import base64
import hashlib
import html
import re
from datetime import datetime, timedelta, timezone

import pytest

from clockwork import clock, runtime

T0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)

# spec/02-conventions.md line 157: ticket statuses, in order.
STATUSES = ["open", "in_progress", "in_review", "blocked", "done",
            "needs_human", "cancelled"]

HEADINGS = ["Running", "Waiting for review", "Needs attention", "Recent events"]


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
