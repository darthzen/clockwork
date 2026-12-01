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
    headers = ui(user) if user is not None else None
    return client.post(url, headers=headers, data=fields,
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


def test_ac_83_comment(client, store, new_user, new_agent, new_project,
                       new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    r = post(client, member, N + "/comments", body="via <form>", next=N)
    went(r, N)
    r = api(client, member, "GET", "/tickets/VIS-001/comments")
    assert r.status_code == 200, r.text[:300]
    items = r.json()["items"]
    assert items[0]["body"] == "via <form>"
    assert items[0]["created_by"] == member["ref"]
    t = page(client, member, "/ui/tickets/VIS-001")
    assert "via &lt;form&gt;" in t


def test_ac_83_block_and_unblock(client, store, new_user, new_agent,
                                 new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    vis = s["projects"]["VIS"]
    t = new_ticket(vis, title="to block")
    r = post(client, member, "/ui/tickets/{}/block".format(t["ref"]),
             reason="waiting on <x>", next=N)
    went(r, N)
    tj = ticket_json(client, member, t["ref"])
    assert tj["status"] == "blocked"
    assert tj["blocked_reason"] == "waiting on <x>"
    r = post(client, member, "/ui/tickets/{}/unblock".format(t["ref"]),
             next=N)
    went(r, N)
    tj = ticket_json(client, member, t["ref"])
    assert tj["status"] == "open"
    assert tj["blocked_reason"] is None


def test_ac_83_cancel_and_reopen(client, store, new_user, new_agent,
                                 new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    vis = s["projects"]["VIS"]
    t = new_ticket(vis, title="to cancel")
    r = post(client, member, "/ui/tickets/{}/cancel".format(t["ref"]), next=N)
    went(r, N)
    assert ticket_json(client, member, t["ref"])["status"] == "cancelled"
    r = post(client, member, "/ui/tickets/{}/reopen".format(t["ref"]), next=N)
    went(r, N)
    tj = ticket_json(client, member, t["ref"])
    assert tj["status"] == "open"
    assert tj["attempt_count"] == 0
    t2 = new_ticket(vis, title="to cancel running")
    agent = new_agent()
    run = claim(client, agent, t2)
    r = post(client, member, "/ui/tickets/{}/cancel".format(t2["ref"]), next=N)
    went(r, N)
    assert ticket_json(client, member, t2["ref"])["status"] == "cancelled"
    r = api(client, member, "GET", "/runs/{}".format(run["id"]))
    assert r.status_code == 200, r.text[:300]
    assert r.json()["state"] == "released"


def test_ac_83_release_run(client, store, new_user, new_agent, new_project,
                           new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    vis = s["projects"]["VIS"]
    t = new_ticket(vis, title="to release")
    agent = new_agent()
    run = claim(client, agent, t)
    r = post(client, member, "/ui/runs/{}/release".format(run["id"]),
             reason="stuck", next=N)
    went(r, N)
    r = api(client, member, "GET", "/runs/{}".format(run["id"]))
    assert r.status_code == 200, r.text[:300]
    assert r.json()["state"] == "released"
    assert r.json()["release_reason"] == "stuck"
    tj = ticket_json(client, member, t["ref"])
    assert tj["status"] == "open"
    assert tj["attempt_count"] == 0
    t2 = new_ticket(vis, title="to release empty")
    agent2 = new_agent()
    run2 = claim(client, agent2, t2)
    r = post(client, member, "/ui/runs/{}/release".format(run2["id"]),
             reason="", next=N)
    went(r, N)


def test_ac_83_verdict(client, store, new_user, new_agent, new_project,
                       new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    vis = s["projects"]["VIS"]
    r = post(client, member, "/ui/runs/{}/verdict".format(s["run_b"]),
             passed="yes", score="85", notes="fine <ok>", next=N)
    went(r, N)
    tj = ticket_json(client, member, "VIS-001")
    assert tj["status"] == "done"
    r = api(client, member, "GET", "/runs/{}".format(s["run_b"]))
    assert r.status_code == 200, r.text[:300]
    v = r.json()["verdict"]
    assert v["passed"] is True
    assert v["score"] == 85
    assert v["notes"] == "fine <ok>"
    assert v["created_by"] == member["ref"]
    t2, run2 = in_review(client, new_agent, new_ticket, vis,
                         machine_check_command=None, title="no check")
    r = post(client, member, "/ui/runs/{}/verdict".format(run2["id"]),
             passed="no", score="10", notes="", next=N)
    went(r, N)
    tj = ticket_json(client, member, t2["ref"])
    assert tj["status"] == "open"
    assert tj["attempt_count"] == 1
    r = api(client, member, "GET", "/runs/{}".format(run2["id"]))
    assert r.status_code == 200, r.text[:300]
    assert r.json()["result"] == "rejected"
    assert r.json()["verdict"]["notes"] is None


def test_ac_83_check_result(client, store, new_user, new_agent, new_project,
                            new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    vis = s["projects"]["VIS"]
    t, run = in_review(client, new_agent, new_ticket, vis,
                       machine_check_command="make test",
                       title="check one")
    r = post(client, member, "/ui/runs/{}/check-result".format(run["id"]),
             exit_code="1", output_tail="2 failed", next=N)
    went(r, N)
    r = api(client, member, "GET", "/runs/{}".format(run["id"]))
    assert r.status_code == 200, r.text[:300]
    c = r.json()["check_result"]
    assert c["exit_code"] == 1
    assert c["passed"] is False
    assert c["output_tail"] == "2 failed"
    assert ticket_json(client, member, t["ref"])["status"] == "open"
    t2, run2 = in_review(client, new_agent, new_ticket, vis,
                         machine_check_command="make test",
                         title="check two")
    r = post(client, member, "/ui/runs/{}/check-result".format(run2["id"]),
             exit_code="0", output_tail="", next=N)
    went(r, N)
    r = api(client, member, "GET", "/runs/{}".format(run2["id"]))
    assert r.status_code == 200, r.text[:300]
    assert r.json()["check_result"]["passed"] is True
    assert ticket_json(client, member, t2["ref"])["status"] == "in_review"


def test_ac_83_service_error_comes_back(client, store, new_user, new_agent,
                                         new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    r = post(client, member, N + "/unblock", next=N)
    e = refused(r, N)
    assert e == rest_error(client, member, "POST", "/tickets/VIS-001/unblock",
                           {})
    r = client.get(r.headers["location"], headers=ui(member),
                   follow_redirects=False)
    assert r.status_code == 200, r.text[:300]
    assert 'id="error-banner"' in r.text
    assert html.escape(e) in r.text
    r = post(client, member,
             "/ui/runs/{}/check-result".format(s["run_b"]),
             exit_code="0", output_tail="", next=N)
    e = refused(r, N)
    assert e == rest_error(client, member, "POST",
                           "/runs/{}/check-result".format(s["run_b"]),
                           {"exit_code": 0, "output_tail": ""})
    r = post(client, member,
             "/ui/runs/{}/release".format(s["run_b"]),
             reason="again", next=N)
    refused(r, N)


def test_ac_83_bad_fields_are_refused_not_422(client, store, new_user,
                                              new_agent, new_project,
                                              new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    vis = s["projects"]["VIS"]
    t = new_ticket(vis, title="bad fields")
    url = "/ui/tickets/{}/block".format(t["ref"])
    before = ticket_json(client, member, t["ref"])
    n = seq(client, member)
    for fields in ({"reason": "", "next": N},
                   {"reason": "x" * 4001, "next": N}):
        r = post(client, member, url, **fields)
        refused(r, t["ref"])
        assert ticket_json(client, member, t["ref"]) == before
        assert seq(client, member) == n
    r = post(client, member, "/ui/tickets/{}/comments".format(t["ref"]),
             body="", next=N)
    refused(r, t["ref"])
    assert ticket_json(client, member, t["ref"]) == before
    assert seq(client, member) == n
    for fields in ({"score": "abc", "passed": "yes", "next": N},
                   {"score": "101", "passed": "yes", "next": N},
                   {"score": "50", "passed": "maybe", "next": N},
                   {"score": "50", "next": N}):
        r = post(client, member,
                 "/ui/runs/{}/verdict".format(s["run_b"]), **fields)
        refused(r, N)
    t2, run2 = in_review(client, new_agent, new_ticket, vis,
                         machine_check_command="make test",
                         title="bad check")
    for fields in ({"exit_code": "zero", "next": N},
                   {"exit_code": "", "next": N},
                   {"exit_code": "1.5", "next": N}):
        r = post(client, member,
                 "/ui/runs/{}/check-result".format(run2["id"]), **fields)
        refused(r, t2["ref"])
    before2 = ticket_json(client, member, t2["ref"])
    assert ticket_json(client, member, t2["ref"]) == before2
    assert seq(client, member) == n


def test_ac_83_next_field(client, store, new_user, new_agent, new_project,
                          new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    r = post(client, member, N + "/comments", body="a",
             next="/ui/activity")
    went(r, "/ui/activity")
    r = post(client, member, N + "/comments", body="b",
             next="/ui/tickets?status=open")
    went(r, "/ui/tickets?status=open")
    for nxt in ("https://evil.example/", "//evil.example/ui/",
                "/api/v1/tickets", "ui/tickets"):
        r = post(client, member, N + "/comments", body="c", next=nxt)
        went(r, "/ui/activity")
    r = post(client, member, N + "/comments", body="d")
    went(r, "/ui/activity")
    r = post(client, member, N + "/comments", body="",
             next="/ui/tickets?status=open")
    assert r.status_code == 303, (r.status_code, r.text[:300])
    path, _, query = r.headers["location"].partition("?")
    assert path == "/ui/tickets", r.headers["location"]
    q = urllib.parse.parse_qs(query)
    assert q["status"] == ["open"]
    assert q.get("error"), r.headers["location"]


def test_ac_83_edit_form(client, store, new_user, new_agent, new_project,
                         new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    vis = s["projects"]["VIS"]
    t = page(client, member, N + "/edit")
    assert N + "/edit" in forms(t)
    for name in ("title", "acceptance_criteria", "description", "type",
                 "priority", "parent_id", "due_at", "estimate", "labels",
                 "depends_on", "assignee_agent_id", "machine_check_command",
                 "requires_verdict", "min_tier", "max_attempts",
                 "metadata"):
        assert 'name="{}"'.format(name) in t, name
    assert 'value="Fix &lt;em&gt;login&lt;/em&gt;"' in t
    assert "pytest -q" in t
    t2 = new_ticket(vis, title="the dependency")
    n0 = seq(client, member)
    r = post(client, member, N + "/edit",
             title="New title", acceptance_criteria="still works",
             description="d2", type="bug", priority="low", parent_id="",
             due_at="2026-12-24T00:00:00Z", estimate="2.5",
             labels="beta, alpha", depends_on="VIS-002",
             assignee_agent_id="", machine_check_command="",
             requires_verdict="false", min_tier="3", max_attempts="7",
             metadata='{"k": 1}', next=N)
    went(r, N)
    tj = ticket_json(client, member, "VIS-001")
    assert tj["title"] == "New title"
    assert tj["type"] == "bug"
    assert tj["priority"] == "low"
    assert tj["due_at"] == "2026-12-24T00:00:00.000Z"
    assert tj["estimate"] == 2.5
    assert sorted(tj["labels"]) == ["alpha", "beta"]
    assert tj["depends_on"] == [t2["id"]]
    assert tj["machine_check_command"] is None
    assert tj["requires_verdict"] is False
    assert tj["min_tier"] == 3
    assert tj["max_attempts"] == 7
    assert tj["metadata"] == {"k": 1}
    assert tj["status"] == "in_review"
    n1 = seq(client, member)
    assert n1 == n0 + 1
    r = post(client, member, N + "/edit",
             title="New title", acceptance_criteria="still works",
             description="d2", type="bug", priority="low", parent_id="",
             due_at="2026-12-24T00:00:00Z", estimate="2.5",
             labels="beta, alpha", depends_on="VIS-002",
             assignee_agent_id="", machine_check_command="",
             requires_verdict="false", min_tier="3", max_attempts="7",
             metadata='{"k": 1}', next=N)
    went(r, N)
    assert seq(client, member) == n1


def test_ac_83_edit_errors(client, store, new_user, new_agent, new_project,
                           new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    before = ticket_json(client, member, "VIS-001")
    n = seq(client, member)
    base = {"title": "t", "acceptance_criteria": "a", "description": "d",
            "type": "task", "priority": "medium", "parent_id": "",
            "due_at": "", "estimate": "", "labels": "", "depends_on": "",
            "assignee_agent_id": "", "machine_check_command": "",
            "requires_verdict": "true", "min_tier": "2", "max_attempts": "3",
            "metadata": "{}", "next": N}
    bad = ({"title": ""}, {"metadata": "not json"}, {"min_tier": "9"},
           {"labels": "Bad Label"}, {"depends_on": "OTH-001"},
           {"due_at": "tomorrow"})
    for one in bad:
        fields = dict(base)
        fields.update(one)
        r = post(client, member, N + "/edit", **fields)
        refused(r, N)
        assert ticket_json(client, member, "VIS-001") == before
        assert seq(client, member) == n


def test_ac_83_new_form(client, store, new_user, new_agent, new_project,
                        new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    vis = s["projects"]["VIS"]
    t = page(client, member, "/ui/tickets/new", project="VIS")
    assert "/ui/tickets/new" in forms(t)
    assert 'name="project"' in t
    for name in ("title", "acceptance_criteria", "description", "type",
                 "priority", "parent_id", "due_at", "estimate", "labels",
                 "depends_on", "assignee_agent_id", "machine_check_command",
                 "requires_verdict", "min_tier", "max_attempts",
                 "metadata"):
        assert 'name="{}"'.format(name) in t, name
    t = page(client, s["outsider"], "/ui/tickets/new", project="OTH")
    assert "OTH" in t
    assert "VIS" not in t
    assert "HID" not in t
    r = post(client, member, "/ui/tickets/new", project="VIS",
             title="Made in <UI>", acceptance_criteria="works")
    assert r.status_code == 303, (r.status_code, r.text[:300])
    m = re.match(r"^/ui/tickets/VIS-\d{3}$", r.headers["location"])
    assert m, r.headers["location"]
    ref = m.group(0).split("/")[-1]
    r = api(client, member, "GET", "/projects/VIS")
    assert r.status_code == 200, r.text[:300]
    default_verdict = r.json()["default_requires_verdict"]
    tj = ticket_json(client, member, ref)
    assert tj["title"] == "Made in <UI>"
    assert tj["status"] == "open"
    assert tj["created_by"] == member["ref"]
    assert tj["type"] == "task"
    assert tj["priority"] == "medium"
    assert tj["labels"] == []
    assert tj["requires_verdict"] == default_verdict
    r = api(client, member, "GET", "/tickets/{}/events".format(tj["id"]))
    assert r.status_code == 200, r.text[:300]
    events = r.json()["items"]
    assert len(events) == 1
    assert events[0]["kind"] == "created"


def test_ac_83_new_errors(client, store, new_user, new_agent, new_project,
                          new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    owner, member = s["owner"], s["member"]
    vis, oth = s["projects"]["VIS"], s["projects"]["OTH"]

    def count():
        r = api(client, owner, "GET",
                "/projects/{}/tickets?limit=200".format(vis["id"]))
        assert r.status_code == 200, r.text[:300]
        return len(r.json()["items"])

    def lists():
        out = {}
        for p in (vis, oth):
            r = api(client, owner, "GET",
                    "/projects/{}/tickets?limit=200".format(p["id"]))
            assert r.status_code == 200, r.text[:300]
            out[p["key"]] = [i["id"] for i in r.json()["items"]]
        return out

    c0 = count()
    l0 = lists()
    r = post(client, member, "/ui/tickets/new", project="VIS", title="",
             acceptance_criteria="works")
    refused(r, "/ui/tickets/new")
    path, _, query = r.headers["location"].partition("?")
    assert urllib.parse.parse_qs(query).get("project") == ["VIS"], \
        r.headers["location"]
    assert count() == c0
    for key in ("VIS", "HID"):
        r = post(client, s["outsider"], "/ui/tickets/new", project=key,
                 title="x", acceptance_criteria="y")
        e = refused(r, "/ui/tickets/new")
        assert e == "No such resource."
    assert lists() == l0
    r = post(client, member, "/ui/tickets/new", project="",
             title="x", acceptance_criteria="y")
    refused(r, "/ui/tickets/new")
    r = api(client, owner, "PATCH", "/projects/{}".format(oth["id"]),
            {"status": "archived"})
    assert r.status_code == 200, r.text[:300]
    r = post(client, member, "/ui/tickets/new", project="OTH",
             title="x", acceptance_criteria="y")
    refused(r, "/ui/tickets/new")
    assert count() == c0

def refused(r, url):
    assert r.status_code == 303, (r.status_code, r.text[:300])
    path, _, query = r.headers["location"].partition("?")
    assert path == url, (path, url)
    error = urllib.parse.parse_qs(query).get("error")
    assert error, "no error query in " + r.headers["location"]
    return error[0]




def make_ten(client, new_agent, new_ticket, vis):
    """The five tickets and the two runs of the ten posts, made in VIS."""
    o = new_ticket(vis, title="ten open")
    b = new_ticket(vis, status="blocked", title="ten blocked")
    d = new_ticket(vis, status="done", title="ten done")
    p = new_ticket(vis, title="ten claimed")
    rp = claim(client, new_agent(), p)
    t2, r2 = in_review(client, new_agent, new_ticket, vis,
                       machine_check_command="make test",
                       title="ten check")
    return o, b, d, p, rp, r2


def posts_for(client, who, s, ten):
    """The ten posts of 7.4, as (post, rest) pairs, in order."""
    o, b, d, p, rp, r2 = ten
    vis = s["projects"]["VIS"]
    return [
        (lambda: post(client, who, N + "/comments", body="x", next=N),
         lambda: rest_error(client, who, "POST",
                            "/tickets/VIS-001/comments", {"body": "x"})),
        (lambda: post(client, who,
                      "/ui/tickets/{}/block".format(o["ref"]),
                      reason="x", next=N),
         lambda: rest_error(client, who, "POST",
                            "/tickets/{}/block".format(o["id"]),
                            {"reason": "x"})),
        (lambda: post(client, who,
                      "/ui/tickets/{}/cancel".format(o["ref"]), next=N),
         lambda: rest_error(client, who, "POST",
                            "/tickets/{}/cancel".format(o["id"]), {})),
        (lambda: post(client, who,
                      "/ui/tickets/{}/unblock".format(b["ref"]), next=N),
         lambda: rest_error(client, who, "POST",
                            "/tickets/{}/unblock".format(b["id"]), {})),
        (lambda: post(client, who,
                      "/ui/tickets/{}/reopen".format(d["ref"]), next=N),
         lambda: rest_error(client, who, "POST",
                            "/tickets/{}/reopen".format(d["id"]), {})),
        (lambda: post(client, who, N + "/edit",
                      title="hacked", acceptance_criteria="x", next=N),
         lambda: rest_error(client, who, "PATCH", "/tickets/VIS-001",
                            {"title": "hacked",
                             "acceptance_criteria": "x"})),
        (lambda: post(client, who, "/ui/tickets/new", project="VIS",
                      title="hacked", acceptance_criteria="x"),
         lambda: rest_error(client, who, "POST",
                            "/projects/{}/tickets".format(vis["id"]),
                            {"title": "hacked",
                             "acceptance_criteria": "x"})),
        (lambda: post(client, who,
                      "/ui/runs/{}/release".format(rp["id"]),
                      reason="x", next=N),
         lambda: rest_error(client, who,
                            "POST", "/runs/{}/release".format(rp["id"]),
                            {"reason": "x"})),
        (lambda: post(client, who,
                      "/ui/runs/{}/verdict".format(s["run_b"]),
                      passed="yes", score="100", next=N),
         lambda: rest_error(client, who,
                            "POST", "/runs/{}/verdict".format(s["run_b"]),
                            {"passed": True, "score": 100})),
        (lambda: post(client, who,
                      "/ui/runs/{}/check-result".format(r2["id"]),
                      exit_code="0", next=N),
         lambda: rest_error(client, who,
                            "POST",
                            "/runs/{}/check-result".format(r2["id"]),
                            {"exit_code": 0})),
    ]


def test_ac_84_viewer_posts_are_refused(client, store, new_user, new_agent,
                                        new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    vis = s["projects"]["VIS"]
    viewer = s["viewer"]
    ten = make_ten(client, new_agent, new_ticket, vis)
    o, b, d, p, rp, r2 = ten
    refs = ["VIS-001", o["ref"], b["ref"], d["ref"], p["ref"]]
    before = [ticket_json(client, viewer, ref) for ref in refs]
    n = seq(client, viewer)
    r = api(client, viewer, "GET",
            "/projects/{}/tickets?limit=200".format(vis["id"]))
    assert r.status_code == 200, r.text[:300]
    c0 = len(r.json()["items"])
    pairs = posts_for(client, viewer, s, ten)
    for i, (do, rest) in enumerate(pairs):
        e = refused(do(), N)
        assert e != "No such resource."
        if i == 0:
            assert e == rest()
    for i, ref in enumerate(refs):
        assert ticket_json(client, viewer, ref) == before[i]
    assert seq(client, viewer) == n
    r = api(client, viewer, "GET",
            "/projects/{}/tickets?limit=200".format(vis["id"]))
    assert r.status_code == 200, r.text[:300]
    assert len(r.json()["items"]) == c0
    r = api(client, viewer, "GET", "/runs/{}".format(rp["id"]))
    assert r.status_code == 200, r.text[:300]
    assert r.json()["state"] == "running"


def test_ac_84_hidden_project_posts_are_404_first(client, store, new_user,
                                                  new_agent, new_project,
                                                  new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    vis = s["projects"]["VIS"]
    outsider, member = s["outsider"], s["member"]
    ten = make_ten(client, new_agent, new_ticket, vis)
    o, b, d, p, rp, r2 = ten
    refs = ["VIS-001", o["ref"], b["ref"], d["ref"], p["ref"]]
    before = [ticket_json(client, member, ref) for ref in refs]
    n = seq(client, member)
    r = api(client, member, "GET",
            "/projects/{}/tickets?limit=200".format(vis["id"]))
    assert r.status_code == 200, r.text[:300]
    c0 = len(r.json()["items"])
    pairs = posts_for(client, outsider, s, ten)
    for do, rest in pairs:
        e = refused(do(), N)
        assert e == "No such resource."
    for i, ref in enumerate(refs):
        assert ticket_json(client, member, ref) == before[i]
    assert seq(client, member) == n
    r = api(client, member, "GET",
            "/projects/{}/tickets?limit=200".format(vis["id"]))
    assert r.status_code == 200, r.text[:300]
    assert len(r.json()["items"]) == c0
    r = api(client, member, "GET", "/runs/{}".format(rp["id"]))
    assert r.status_code == 200, r.text[:300]
    assert r.json()["state"] == "running"
    pairs = posts_for(client, member, s, ten)
    r = pairs[0][0]()
    went(r, N)
    r = pairs[1][0]()
    went(r, N)
    assert ticket_json(client, member, o["ref"])["status"] == "blocked"


def test_ac_84_no_session_posts_do_nothing(client, store, new_user,
                                           new_agent, new_project,
                                           new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    vis = s["projects"]["VIS"]
    ten = make_ten(client, new_agent, new_ticket, vis)
    o, b, d, p, rp, r2 = ten
    member = s["member"]
    refs = ["VIS-001", o["ref"], b["ref"], d["ref"], p["ref"]]
    before = [ticket_json(client, member, ref) for ref in refs]
    n = seq(client, member)
    r = api(client, member, "GET",
            "/projects/{}/tickets?limit=200".format(vis["id"]))
    assert r.status_code == 200, r.text[:300]
    c0 = len(r.json()["items"])
    for headers in (None, {"Cookie": "cwk_session=" + s["agent_b"]["token"]}):
        for do, rest in posts_for(client, None, s, ten):
            to_login(do())
    for i, ref in enumerate(refs):
        assert ticket_json(client, member, ref) == before[i]
    assert seq(client, member) == n
    r = api(client, member, "GET",
            "/projects/{}/tickets?limit=200".format(vis["id"]))
    assert r.status_code == 200, r.text[:300]
    assert len(r.json()["items"]) == c0
    r = api(client, member, "GET", "/runs/{}".format(rp["id"]))
    assert r.status_code == 200, r.text[:300]
    assert r.json()["state"] == "running"


def test_ac_84_form_routes_are_post_only(client, store, new_user, new_agent,
                                         new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    for url in (N + "/block", N + "/comments",
                "/ui/runs/{}/verdict".format(s["run_b"])):
        r = client.get(url, headers=ui(member), follow_redirects=False)
        assert r.status_code == 404, (url, r.status_code, r.text[:300])
        assert r.json()["error"]["code"] == "not_found", r.text[:300]
