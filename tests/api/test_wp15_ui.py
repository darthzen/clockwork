"""WP-15 web UI: ticket detail, costs, administration. Job A1 part 1
(helpers, AC-82, AC-84 page side).

The only spec is ../spec/. Every UI request passes follow_redirects=False;
pages are checked as status, headers and strings, no browser.
"""
import html
import re
import urllib.parse
from datetime import datetime, timedelta, timezone

import pytest

from clockwork import clock, runtime

T0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)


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


def element(text, element_id):
    needle = 'id="' + element_id + '"'
    n = text.count(needle)
    assert n == 1, "id=\"{}\" occurs {} times".format(element_id, n)
    return text[text.find(needle):]


def post(client, user, url, **fields):
    return client.post(url, headers=ui(user), data=fields,
                       follow_redirects=False)


def went(r, url):
    assert r.status_code == 303, (r.status_code, r.text[:300])
    assert r.headers["location"] == url, r.headers["location"]


def refused(r, url):
    assert r.status_code == 303, (r.status_code, r.text[:300])
    path, _, query = r.headers["location"].partition("?")
    assert path == url, (path, url)
    error = urllib.parse.parse_qs(query).get("error")
    assert error, "no error query in " + r.headers["location"]
    return error[0]


def api(client, who, method, path, body=None):
    return client.request(method, "/api/v1" + path, headers=who["headers"],
                          json=body)


def ticket_json(client, user, ref):
    r = api(client, user, "GET", "/tickets/" + ref)
    assert r.status_code == 200, r.text[:300]
    return r.json()


def forms(text):
    out = []
    for m in re.finditer(r"<form\b[^>]*>", text):
        tag = m.group(0)
        if 'method="post"' in tag:
            am = re.search(r'action="([^"]*)"', tag)
            assert am, "post form without action: " + tag
            out.append(am.group(1))
    return out


def story(client, store, new_user, new_agent, new_project, new_ticket):
    clock.set_for_tests(T0)
    owner = new_user(role="owner")
    member = new_user(role="member")
    viewer = new_user(role="viewer")
    outsider = new_user(role="member")
    projects = {"VIS": new_project(key="VIS"),
                "OTH": new_project(key="OTH"),
                "HID": new_project(key="HID")}
    hide(store, projects["HID"], outsider)
    hide(store, projects["VIS"], outsider)
    t1 = new_ticket(projects["VIS"], title="Fix <em>login</em>",
                    description="desc & more",
                    acceptance_criteria="users can <log> in",
                    requires_verdict=True,
                    machine_check_command="pytest -q",
                    priority="urgent")
    agent_a = new_agent()
    run_a = claim(client, agent_a, t1)
    r = client.post("/api/v1/runs/{}/fail".format(run_a["id"]),
                    headers=agent_a["headers"],
                    json={"error": "boom <x>"})
    assert r.status_code == 200, r.text[:300]
    assert r.json()["ticket"]["status"] == "open"
    agent_b = new_agent()
    run_b = claim(client, agent_b, t1)
    r = client.post("/api/v1/runs/{}/complete".format(run_b["id"]),
                    headers=agent_b["headers"],
                    json={"result_summary": "all <green>",
                          "artifacts": [
                              {"label": "PR", "url": "https://example.com/pr/1"},
                              {"label": "bad", "url": "javascript:alert(1)"}],
                          "usage": {"model_used": "qwen3.8:27b",
                                    "tokens": {"input": 1000, "output": 200,
                                               "cache_read": 50},
                                    "inference_time_s": 10,
                                    "latency_ms": 12000,
                                    "rounds": 3}})
    assert r.status_code == 200, r.text[:300]
    assert r.json()["ticket"]["status"] == "in_review"
    r = client.post("/api/v1/runs/{}/check-result".format(run_b["id"]),
                    headers=member["headers"],
                    json={"exit_code": 0, "output_tail": "3 passed"})
    assert r.status_code == 201, r.text[:300]
    assert r.json()["ticket"]["status"] == "in_review"
    r = client.post("/api/v1/tickets/{}/comments".format(t1["id"]),
                    headers=member["headers"],
                    json={"body": "first <b>comment</b>"})
    assert r.status_code == 201, r.text[:300]
    r = client.post("/api/v1/tickets/{}/comments".format(t1["id"]),
                    headers=member["headers"],
                    json={"body": "second comment"})
    assert r.status_code == 201, r.text[:300]
    with store.transaction("system") as tx:
        tx.update("runs", {"id": run_a["id"]},
                  {"cost_verified_usd": 0.5, "cost_usd": 0.5,
                   "verification_state": "verified", "mismatch": True,
                   "mismatch_reasons": ["model", "cost"]})
    new_ticket(projects["HID"], title="HID secret")
    new_ticket(projects["OTH"], title="OTH other")
    return {"owner": owner, "member": member, "viewer": viewer,
            "outsider": outsider, "projects": projects,
            "ticket": t1, "run_a": run_a["id"], "run_b": run_b["id"],
            "agent_a": agent_a, "agent_b": agent_b}


def test_ac_82_header(client, store, new_user, new_agent, new_project,
                      new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    t = page(client, s["member"], "/ui/tickets/VIS-001")
    h = block(t, "header")
    for needle in ("VIS-001", "Fix &lt;em&gt;login&lt;/em&gt;", "in_review",
                   "task", "urgent", "1 of 3"):
        assert needle in h, (needle, h[:400])
    assert "<em>login</em>" not in h
    d = block(t, "description")
    assert "desc &amp; more" in d
    assert "users can &lt;log&gt; in" in d
    c = block(t, "check")
    assert "pytest -q" in c
    assert "verdict required: yes" in c


def test_ac_82_runs_with_cost_and_source(client, store, new_user, new_agent,
                                         new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    t = page(client, s["member"], "/ui/tickets/VIS-001")
    r = block(t, "runs")
    assert r.count('<article class="run"') == 2
    a_start = r.find('id="run-{}"'.format(s["run_a"]))
    b_start = r.find('id="run-{}"'.format(s["run_b"]))
    assert 0 <= a_start < b_start, (a_start, b_start)
    parts = r.split('<article class="run"')
    a = parts[1]
    b = parts[2]
    assert agent_name(client, s["member"], s["agent_a"]) in a
    for needle in ("failed", "$0.5000 (verified)",
                   "mismatch: yes (model, cost)", "boom &lt;x&gt;",
                   "verified"):
        assert needle in a, (needle, a[:400])
    assert agent_name(client, s["member"], s["agent_b"]) in b
    for needle in ("completed", "qwen3.8:27b", "1000", "200", "50",
                   "$0.0014 (computed)", "mismatch: no", "12000", "3",
                   "all &lt;green&gt;", "not_applicable"):
        assert needle in b, (needle, b[:400])
    t2 = new_ticket(s["projects"]["VIS"], title="reported cost")
    agent_c = new_agent()
    run_c = claim(client, agent_c, t2)
    r = client.post("/api/v1/runs/{}/usage".format(run_c["id"]),
                    headers=agent_c["headers"],
                    json={"usage": {"cost_reported_usd": 0.25}})
    assert r.status_code == 200, r.text[:300]
    r = client.get("/api/v1/runs/{}".format(run_c["id"]),
                   headers=s["member"]["headers"])
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert body["cost_verified_usd"] is None
    assert body["cost_reported_usd"] == 0.25
    assert body["cost_usd"] == 0.25
    p = page(client, s["member"], "/ui/tickets/{}".format(t2["ref"]))
    assert "$0.2500 (reported)" in p


def test_ac_82_artifacts(client, store, new_user, new_agent, new_project,
                         new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    t = page(client, s["member"], "/ui/tickets/VIS-001")
    assert '<a href="https://example.com/pr/1">PR</a>' in t
    assert "javascript:alert(1)" in t
    assert 'href="javascript:' not in t


def test_ac_82_check_result_and_verdict(client, store, new_user, new_agent,
                                        new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    t = page(client, s["member"], "/ui/tickets/VIS-001")
    b = block(t, "runs")
    b = b[b.find('id="run-{}"'.format(s["run_b"])):]
    for needle in ("exit code 0", "passed: yes", "3 passed"):
        assert needle in b, (needle, b[:400])
    r = api(client, s["owner"], "POST",
            "/runs/{}/verdict".format(s["run_b"]),
            {"passed": True, "score": 85, "notes": "looks <fine>"})
    assert r.status_code == 201, r.text[:300]
    assert r.json()["ticket"]["status"] == "done"
    t = page(client, s["member"], "/ui/tickets/VIS-001")
    b = block(t, "runs")
    b = b[b.find('id="run-{}"'.format(s["run_b"])):]
    for needle in ("score: 85", "looks &lt;fine&gt;",
                   "user:" + s["owner"]["id"], "passed"):
        assert needle in b, (needle, b[:400])
    assert "done" in block(t, "header")


def test_ac_82_comments_and_events(client, store, new_user, new_agent,
                                   new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    t = page(client, s["member"], "/ui/tickets/VIS-001")
    c = block(t, "comments")
    assert c.count('<div class="comment"') == 2
    first = c.find("first &lt;b&gt;comment&lt;/b&gt;")
    second = c.find("second comment")
    assert 0 <= first < second, (first, second)
    assert "<b>comment</b>" not in c
    assert "user:" + s["member"]["id"] in c
    assert "2026-12-01 12:00" in c
    r = client.get("/api/v1/tickets/VIS-001/events?limit=200",
                   headers=s["member"]["headers"])
    assert r.status_code == 200, r.text[:300]
    events = r.json()["items"]
    e = block(t, "history")
    assert e.count('<tr class="event"') == len(events)
    rows = [row for row in e.split('<tr class="event"')[1:]]
    kinds = [ev["kind"] for ev in events]
    for kind, row in zip(kinds, rows):
        assert kind in row, (kind, row[:200])
    assert kinds[0] == "commented"
    assert kinds[-1] == "claimed"


def test_ac_82_fragment_is_the_page_markup(client, store, new_user, new_agent,
                                           new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    t = page(client, s["member"], "/ui/tickets/VIS-001")
    frag = page(client, s["member"], "/ui/fragments/tickets/VIS-001")
    assert frag.strip() in t
    for sid in ("header", "description", "check", "runs", "comments",
                "history"):
        assert '<section id="{}"'.format(sid) in frag, sid
    assert "<form" not in frag
    assert "<nav" not in frag
    assert "<html" not in frag
    assert 'id="actions"' not in frag
    assert ('<div id="ticket" hx-get="/ui/fragments/tickets/VIS-001"'
            ' hx-trigger="every 10s" hx-swap="innerHTML">') in t


def test_ac_82_ref_forms(client, store, new_user, new_agent, new_project,
                         new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    for url in ("/ui/tickets/VIS-1", "/ui/tickets/VIS-001",
                "/ui/tickets/{}".format(s["ticket"]["id"])):
        t = page(client, s["member"], url)
        assert "VIS-001" in t


def test_ac_82_hidden_and_unknown_are_404(client, store, new_user, new_agent,
                                          new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    for url in ("/ui/tickets/VIS-001", "/ui/tickets/HID-001",
                "/ui/fragments/tickets/VIS-001",
                "/ui/tickets/VIS-001/edit"):
        r = client.get(url, headers=ui(s["outsider"]),
                       follow_redirects=False)
        assert r.status_code == 404, (url, r.status_code, r.text[:300])
        assert r.json()["error"]["code"] == "not_found", r.text[:300]
        assert "Fix" not in r.text
    r = client.get("/ui/tickets/NOPE-9", headers=ui(s["member"]),
                   follow_redirects=False)
    assert r.status_code == 404, r.text[:300]
    r = client.get("/ui/tickets/OTH-001", headers=ui(s["outsider"]),
                   follow_redirects=False)
    assert r.status_code == 200, r.text[:300]
    r = client.get("/ui/tickets/VIS-001", follow_redirects=False)
    to_login(r)
    r = client.get("/ui/fragments/tickets/VIS-001", follow_redirects=False)
    to_login(r)


def test_ac_82_dependencies_and_parent(client, store, new_user, new_agent,
                                       new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    t2 = new_ticket(s["projects"]["VIS"], status="done", title="dep done")
    t3 = new_ticket(s["projects"]["VIS"], status="open", title="dep open")
    r = api(client, s["member"], "PATCH",
            "/tickets/VIS-001",
            {"depends_on": [t2["ref"], t3["ref"]],
             "parent_id": t3["ref"], "labels": ["alpha"]})
    assert r.status_code == 200, r.text[:300]
    t = page(client, s["member"], "/ui/tickets/VIS-001")
    h = block(t, "header")
    for needle in (t2["ref"], "done", t3["ref"], "alpha"):
        assert needle in h, (needle, h[:400])
    for ref in (t2["ref"], t3["ref"]):
        assert 'href="/ui/tickets/{}">'.format(ref) in h, ref


def test_ac_84_viewer_sees_no_form(client, store, new_user, new_agent,
                                   new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    t = page(client, s["viewer"], "/ui/tickets/VIS-001")
    assert "VIS-001" in t
    for sid in ("header", "description", "check", "runs", "comments",
                "history"):
        assert '<section id="{}"'.format(sid) in t, sid
    assert forms(t) == ["/ui/logout"]
    assert 'id="actions"' not in t
    assert "<textarea" not in t
    assert 'href="/ui/tickets/VIS-001/edit"' not in t
    viewer2 = new_user(role="viewer")
    with store.transaction("system") as tx:
        tx.insert("project_permissions", {
            "project_id": s["projects"]["VIS"]["id"],
            "user_id": viewer2["id"], "role": "member"})
    t = page(client, viewer2, "/ui/tickets/VIS-001")
    assert 'id="actions"' in t
    member2 = new_user(role="member")
    with store.transaction("system") as tx:
        tx.insert("project_permissions", {
            "project_id": s["projects"]["VIS"]["id"],
            "user_id": member2["id"], "role": "viewer"})
    t = page(client, member2, "/ui/tickets/VIS-001")
    assert 'id="actions"' not in t


def test_ac_84_forms_follow_the_status(client, store, new_user, new_agent,
                                       new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    vis = s["projects"]["VIS"]
    expected = {
        "open": {"block", "cancel", "comments"},
        "in_progress": {"block", "cancel", "comments", "release"},
        "in_review": {"cancel", "comments", "verdict", "check-result"},
        "blocked": {"unblock", "cancel", "comments"},
        "needs_human": {"cancel", "reopen", "comments"},
        "done": {"reopen", "comments"},
        "cancelled": {"reopen", "comments"},
    }
    for status in ("open", "in_progress", "in_review", "blocked",
                   "needs_human", "done", "cancelled"):
        fields = {"title": "status " + status}
        if status == "in_review":
            fields["machine_check_command"] = "pytest -q"
        t = new_ticket(vis, status=status, **fields)
        if status == "in_progress":
            agent = new_agent()
            claim(client, agent, t)
        if status == "in_review":
            agent = new_agent()
            run = claim(client, agent, t)
            complete(client, agent, run)
        p = page(client, s["member"], "/ui/tickets/{}".format(t["ref"]))
        assert 'href="/ui/tickets/{}/edit"'.format(t["ref"]) in p
        actions = set()
        for action in forms(p):
            m = re.match(r"^/ui/tickets/[^/]+/([a-z-]+)$", action)
            if m:
                actions.add(m.group(1))
            else:
                assert re.match(r"^/ui/runs/[^/]+/([a-z-]+)$", action), action
        assert actions == expected[status], (status, actions)
        for m in re.finditer(r"<form\b[^>]*>", p):
            tag = m.group(0)
            if 'method="post"' in tag and 'action="/ui/logout"' not in tag:
                assert ('<input type="hidden" name="next" '
                        'value="/ui/tickets/{}"').format(t["ref"]) in tag, tag
    t = new_ticket(vis, status="in_review", title="no check",
                   machine_check_command=None)
    agent = new_agent()
    run = claim(client, agent, t)
    complete(client, agent, run)
    p = page(client, s["member"], "/ui/tickets/{}".format(t["ref"]))
    assert "check-result" not in p


def test_ac_84_no_form_works_a_ticket(client, store, new_user, new_agent,
                                      new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    vis = s["projects"]["VIS"]
    for status in ("open", "in_progress", "in_review", "blocked",
                   "needs_human", "done", "cancelled"):
        fields = {"title": "d9 " + status}
        if status == "in_review":
            fields["machine_check_command"] = "pytest -q"
        t = new_ticket(vis, status=status, **fields)
        if status in ("in_progress", "in_review"):
            agent = new_agent()
            run = claim(client, agent, t)
            if status == "in_review":
                complete(client, agent, run)
        p = page(client, s["member"], "/ui/tickets/{}".format(t["ref"]))
        for action in forms(p):
            for word in ("claim", "complete", "fail", "heartbeat", "usage"):
                assert word not in action, (status, action)
        assert "hx-post" not in p


def seq(client, user):
    r = api(client, user, "GET", "/events?after=latest")
    assert r.status_code == 200, r.text[:300]
    return r.json()["next_after"]


def in_review(client, new_agent, new_ticket, project, **columns):
    t = new_ticket(project, requires_verdict=True, **columns)
    agent = new_agent()
    run = claim(client, agent, t)
    complete(client, agent, run)
    return t, run


def rest_error(client, who, method, path, body=None):
    r = api(client, who, method, path, body)
    assert r.status_code >= 400, (r.status_code, r.text[:300])
    return r.json()["error"]["message"]


N = "/ui/tickets/VIS-001"
