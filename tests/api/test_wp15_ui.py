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
    list_params = params.pop("params", None)
    r = client.get(url, headers=ui(user),
                   params=list_params if list_params is not None else params,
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

def release(client, agent, run):
    r = client.post("/api/v1/runs/{}/release".format(run["id"]),
                    headers=agent["headers"], json={"reason": "test"})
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
        if status in ("in_progress", "in_review"):
            # claim needs status open (4.6: other status is 409
            # ticket_not_open), so a store-built ticket goes back to open
            # first; the previous run is released to free the one-running
            # run index (3.9).
            agent = new_agent()
            with store.transaction("system") as tx:
                tx.update("tickets", {"id": t["id"]},
                          {"status": "open", "claimant_run_id": None})
            run = claim(client, agent, t)
            if status == "in_review":
                complete(client, agent, run)
        p = page(client, s["member"], "/ui/tickets/{}".format(t["ref"]))
        assert 'href="/ui/tickets/{}/edit"'.format(t["ref"]) in p
        actions = set()
        for action in forms(p):
            if action == "/ui/logout":
                continue
            m = re.match(r"^/ui/tickets/[^/]+/([a-z-]+)$", action)
            if m:
                actions.add(m.group(1))
                continue
            m = re.match(r"^/ui/runs/[^/]+/([a-z-]+)$", action)
            assert m, action
            actions.add(m.group(1))
        assert actions == expected[status], (status, actions)
        for m in re.finditer(r"<form\b[^>]*>.*?</form>", p, re.DOTALL):
            tag = m.group(0)
            if 'method="post"' in tag and 'action="/ui/logout"' not in tag:
                assert ('<input type="hidden" name="next" '
                        'value="/ui/tickets/{}"').format(t["ref"]) in tag, tag
    t = new_ticket(vis, status="in_review", title="no check",
                   machine_check_command=None)
    agent = new_agent()
    with store.transaction("system") as tx:
        tx.update("tickets", {"id": t["id"]},
                  {"status": "open", "claimant_run_id": None})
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
            # claim needs status open (4.6: other status is 409
            # ticket_not_open), so a store-built ticket goes back to open
            # first.
            agent = new_agent()
            with store.transaction("system") as tx:
                tx.update("tickets", {"id": t["id"]},
                          {"status": "open", "claimant_run_id": None})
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
    assert r.json()["verdict"]["notes"] == ""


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
        refused(r, N)
        assert ticket_json(client, member, t["ref"]) == before
        assert seq(client, member) == n
    r = post(client, member, "/ui/tickets/{}/comments".format(t["ref"]),
             body="", next=N)
    refused(r, N)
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
    before2 = ticket_json(client, member, t2["ref"])
    for fields in ({"exit_code": "zero", "next": N},
                   {"exit_code": "", "next": N},
                   {"exit_code": "1.5", "next": N}):
        r = post(client, member,
                 "/ui/runs/{}/check-result".format(run2["id"]), **fields)
        refused(r, N)
    assert ticket_json(client, member, t2["ref"]) == before2
    # in_review() (claim + complete) appends the 2 events after n; the 3
    # refused check-result POSTs record none (07-web-ui.md 7.4 step 1-3),
    # so no further events may appear.
    assert seq(client, member) == n + 2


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


def post_fail_urls():
    """The fail target of each of the ten posts of 7.4, in order.

    Every action form redirects back to its next field (spec
    07-web-ui.md 7.3), which the test always posts as N, except the
    new-ticket form, which returns to the new page keeping the chosen
    project (brief Step 3).
    """
    return [N] * 6 + ["/ui/tickets/new"] + [N] * 3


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
    fails = post_fail_urls()
    for i, (do, rest) in enumerate(pairs):
        e = refused(do(), fails[i])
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
    fails = post_fail_urls()
    for i, (do, rest) in enumerate(pairs):
        e = refused(do(), fails[i])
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


# ---------------------------------------------------------------------------
# Job A3: AC-85 costs, AC-86 tokens and administration.
# Helpers copied from tests/api/test_wp12_reports.py (RANGE, METRIC_KEYS,
# finished, seed_96, seed_other) with T0 renamed to T0_96.
# ---------------------------------------------------------------------------

from clockwork import ids
from tests.store.conftest import make_agent, make_project, make_run, make_ticket

RANGE = {"from": "2026-11-28T00:00:00Z", "to": "2026-11-30T00:00:00Z"}

METRIC_KEYS = [
    "runs", "runs_completed", "runs_failed", "runs_released", "runs_abandoned",
    "runs_passed", "runs_rejected", "pass_rate", "checks_recorded", "checks_passed",
    "check_pass_rate", "verdicts_recorded", "verdicts_passed", "verdict_pass_rate",
    "verdict_score_avg", "cost_usd", "cost_per_run_usd", "cost_per_pass_usd",
    "tokens_input", "tokens_output", "tokens_cache_read", "cost_per_mtok",
    "latency_p50_ms", "latency_p95_ms", "mismatch_count", "runs_verified", "runs_unverified",
]

T0_96 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)


def finished(tx, ticket, agent, endpoint, state, at, **columns):
    row = make_run(tx, ticket, agent, endpoint, state=state)
    vals = {"finished_at": at}
    vals.update(columns)
    return tx.update("runs", {"id": row["id"]}, vals)


def seed_96(store):
    clock.set_for_tests(T0_96)
    with store.transaction("system") as tx:
        project = make_project(tx, key="PRJ")
        cloud = tx.insert("model_endpoints", {
            "id": ids.new_id(), "name": "cloud-a", "kind": "cloud", "provider_api": "openrouter"})
        local = tx.insert("model_endpoints", {
            "id": ids.new_id(), "name": "local-a", "kind": "local",
            "per_gpu_hour_usd": 0.35, "gpu_count": 1})
        agent_x = make_agent(tx, cloud, name="agent-x", tier=3)
        agent_q = make_agent(tx, local, name="agent-q", tier=2)
        tickets = []
        for n in range(1, 7):
            t = make_ticket(tx, project, number=n)
            if n in (3, 5):
                t = tx.update("tickets", {"id": t["id"]}, {"type": "bug"})
            tickets.append(t)
        # (ticket_num, agent, state, result, cost, tin, tout, tcache, latency, verif, mismatch, finished_at)
        R = [
            (1, agent_x, "completed", "passed", 0.0200, 10000, 2000, 5000, 60000, "verified", False, datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)),
            (2, agent_x, "completed", "rejected", 0.0300, 15000, 3000, 0, 90000, "verified", True, datetime(2026, 11, 28, 11, 0, tzinfo=timezone.utc)),
            (3, agent_x, "failed", None, 0.0100, 5000, 500, 0, 30000, "failed", False, datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)),
            (3, agent_x, "completed", "passed", 0.0250, 12000, 2500, 6000, 120000, "verified", False, datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc)),
            (2, agent_q, "completed", "passed", 0.00875, 12500, 3200, 0, 90000, "not_applicable", False, datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)),
            (4, agent_q, "completed", "rejected", 0.0050, 8000, 1500, 0, 52000, "not_applicable", False, datetime(2026, 11, 28, 13, 0, tzinfo=timezone.utc)),
            (4, agent_q, "abandoned", None, 0, 2000, 100, 0, None, "not_applicable", False, datetime(2026, 11, 28, 14, 0, tzinfo=timezone.utc)),
            (5, agent_q, "released", None, 0.0010, 1000, 200, 0, 10000, "not_applicable", False, datetime(2026, 11, 29, 11, 0, tzinfo=timezone.utc)),
            (5, agent_q, "completed", "passed", 0.0070, 10000, 2500, 0, 72000, "not_applicable", False, datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)),
            (6, agent_x, "completed", None, 0.0150, 7000, 1500, 0, 45000, "pending", False, datetime(2026, 11, 29, 13, 0, tzinfo=timezone.utc)),
            (4, agent_q, "running", None, 0, 500, 50, 0, None, "not_applicable", False, None),
        ]
        runs = []
        for tnum, agent, state, result, cost, tin, tout, tcache, lat, verif, mismatch, at in R:
            model = "vendor/model-x" if agent["id"] == agent_x["id"] else "qwen3.8-27b"
            ep = cloud if agent["id"] == agent_x["id"] else local
            cols = {"result": result, "cost_usd": cost, "tokens_input": tin,
                    "tokens_output": tout, "tokens_cache_read": tcache,
                    "latency_ms": lat, "verification_state": verif,
                    "mismatch": mismatch, "model_used": model}
            run = finished(tx, tickets[tnum - 1], agent, ep, state, at, **cols)
            runs.append(run)
        for ri, ec in [(0, 0), (4, 0), (5, 2)]:
            tx.insert("check_results", {"id": ids.new_id(), "run_id": runs[ri]["id"],
                                        "exit_code": ec, "passed": ec == 0})
        for ri, p, s in [(0, True, 90), (1, False, 40), (3, True, 80),
                         (4, True, 85), (8, True, 95)]:
            tx.insert("verdicts", {"id": ids.new_id(), "run_id": runs[ri]["id"],
                                   "passed": p, "score": s})
        return {"project": project, "cloud": cloud, "local": local,
                "agent_x": agent_x, "agent_q": agent_q, "tickets": tickets, "runs": runs}


def seed_other(store, key, *, model="vendor/model-x", at=None, cost=1.0):
    with store.transaction("system") as tx:
        project = make_project(tx, key=key)
        endpoint = tx.insert("model_endpoints", {
            "id": ids.new_id(), "name": "ep-" + key.lower(), "kind": "local",
            "per_gpu_hour_usd": 0.35, "gpu_count": 1})
        agent = make_agent(tx, endpoint, name="ag-" + key.lower(), tier=2)
        ticket = make_ticket(tx, project, number=1)
        at = at or datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)
        runs = []
        for _ in range(2):
            run = finished(tx, ticket, agent, endpoint, "completed", at,
                           result="passed", cost_usd=cost, tokens_input=1000,
                           tokens_output=100, tokens_cache_read=0,
                           latency_ms=1000, model_used=model)
            runs.append(run)
        return {"project": project, "endpoint": endpoint, "agent": agent, "runs": runs}


def row_of(text, cls, needle):
    parts = [p for p in text.split('<tr class="' + cls + '"')[1:] if needle in p]
    assert len(parts) == 1, (cls, needle, len(parts))
    return parts[0]


def new_token_in(text):
    toks = re.findall(r"cwk_[A-Za-z0-9_-]{43}", text)
    assert len(set(toks)) == 1, toks
    return toks[0]


def admin_scene(client, store, new_user, new_agent, new_project, new_ticket):
    clock.set_for_tests(T0)
    owner = new_user(role="owner")
    admin = new_user(role="admin")
    member = new_user(role="member")
    viewer = new_user(role="viewer")
    vis = new_project(key="VIS")
    oth = new_project(key="OTH")
    hid = new_project(key="HID")
    hide(store, hid, member)
    hide(store, hid, viewer)
    t1 = new_ticket(vis, title="vis one")
    t2 = new_ticket(vis, title="vis two")
    agent = new_agent()
    run = claim(client, agent, t2)
    # The test is written for the scene the tests brief describes ("two open
    # tickets and one claimed"), so release t2's run: back to open.
    release(client, agent, run)
    t5 = new_ticket(vis, title="vis three")
    run = claim(client, agent, t5)
    new_ticket(oth, title="oth one")
    t3 = new_ticket(hid, title="hid one")
    t4 = new_ticket(hid, title="hid two")
    # t4 is only claimed, so the second agent may be the same fixture agent;
    # a second new_agent() would make a second endpoint and break row_of.
    agent2 = agent
    run2 = claim(client, agent2, t4)
    # The test is written for the scene the tests brief describes ("two open
    # tickets and one claimed"), so release t4's run: back to open.
    release(client, agent2, run2)
    t6 = new_ticket(hid, title="hid three")
    run2 = claim(client, agent2, t6)
    return {"owner": owner, "admin": admin, "member": member,
            "viewer": viewer, "projects": {"VIS": vis, "OTH": oth, "HID": hid},
            "agent": agent, "agent2": agent2}


def ac85_scene(client, store, new_user):
    clock.set_for_tests(T0_96)
    member = new_user(role="member")
    seed_96(store)
    hid = seed_other(store, "HID")
    hide(store, hid["project"], member)
    return member, hid


def test_ac_85_models_and_totals(client, store, new_user):
    member, hid = ac85_scene(client, store, new_user)
    t = page(client, member, "/ui/costs", group_by="model", **RANGE)
    assert t.count('<tr class="group"') == 2
    first = t.find("vendor/model-x")
    second = t.find("qwen3.8-27b")
    assert 0 <= first < second, (first, second)
    row_x = row_of(t, "group", "vendor/model-x")
    row_q = row_of(t, "group", "qwen3.8-27b")
    assert "$0.1000" in row_x
    assert "width: 100.0%" in row_x
    assert re.search(r"width: 21\.[78]%", row_q), row_q[:400]
    totals = t[t.find('<tr id="totals"'):]
    assert ">10<" in totals
    assert re.search(r"\$0\.121[78]", totals), totals[:400]
    header = t[:t.find('<tr class="group"')]
    for key in METRIC_KEYS:
        assert key in header, key
    r = client.get("/api/v1/reports/cost", headers=member["headers"],
                   params={"group_by": "model", **RANGE})
    assert r.status_code == 200, r.text[:300]
    for row in r.json()["rows"]:
        model = row["group"]["model"]
        assert ">{}<".format(row["metrics"]["runs"]) in t, model
    assert ">5<" in row_x
    assert "$0.1000" in row_x
    assert ">7<" not in row_x
    assert "$2.1000" not in row_x


def test_ac_85_seven_presets(client, store, new_user):
    member, hid = ac85_scene(client, store, new_user)
    t = page(client, member, "/ui/costs", group_by="model", **RANGE)
    entries = re.findall(r'<a class="preset" href="([^"]+)">([^<]+)</a>', t)
    assert len(entries) == 7, entries
    questions = [
        "Which model gives the best result for the money?",
        "Which parameter settings pay off?",
        "Which agent burns the most per accepted result?",
        "Where does each project's money go?",
        "Which kinds of work are expensive?",
        "Local or cloud for the same kind of work?",
        "How is it trending?",
    ]
    group_bys = ["model", "model,parameters", "agent", "project,agent",
                 "ticket_type,model", "endpoint_kind,ticket_type", "day,model"]
    for i, (href, text) in enumerate(entries):
        assert html.unescape(text) == questions[i], (i, text)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(html.unescape(href)).query)
        assert query["group_by"] == [group_bys[i]], (i, href)
        r = client.get(href, headers=ui(member), follow_redirects=False)
        assert r.status_code == 200, (i, r.status_code, r.text[:300])


def test_ac_85_default_range_filters_and_labels(client, store, new_user):
    member, hid = ac85_scene(client, store, new_user)
    t = page(client, member, "/ui/costs")
    assert t.count('<tr class="group"') == 2
    totals = t[t.find('<tr id="totals"'):]
    assert ">10<" in totals
    t = page(client, member, "/ui/costs", group_by="model", type="bug", **RANGE)
    totals = t[t.find('<tr id="totals"'):]
    assert ">4<" in totals
    t = page(client, member, "/ui/costs", group_by="model",
             project_id="PRJ", **RANGE)
    totals = t[t.find('<tr id="totals"'):]
    assert ">10<" in totals
    t = page(client, member, "/ui/costs",
             params=[("group_by", "ticket_type"), ("group_by", "model"),
                     ("from", RANGE["from"]), ("to", RANGE["to"])])
    assert t.count('<tr class="group"') == 4
    t = page(client, member, "/ui/costs", group_by="agent", **RANGE)
    assert "agent-x" in t
    assert "agent-q" in t
    assert 'value="bug"' in t


def test_ac_85_bad_report_request(client, store, new_user):
    member, hid = ac85_scene(client, store, new_user)
    cases = [
        {"group_by": "model", "from": "2026-11-30T00:00:00Z",
         "to": "2026-11-28T00:00:00Z"},
        {"group_by": ["model", "agent", "project", "tier"], **RANGE},
        {"group_by": "bogus", **RANGE},
        {"group_by": ["model", "model"], **RANGE},
    ]
    for params in cases:
        r = client.get("/ui/costs", headers=ui(member), params=params,
                       follow_redirects=False)
        assert r.status_code == 200, (params, r.status_code, r.text[:300])
        assert 'id="error-banner"' in r.text, params
        assert '<tr class="group"' not in r.text, params
        assert len(re.findall(r'<a class="preset"', r.text)) == 7, params


def test_ac_85_empty_and_hidden(client, store, new_user):
    clock.set_for_tests(T0_96)
    seed_96(store)
    hid = seed_other(store, "HID")
    nobody = new_user(role="none")
    t = page(client, nobody, "/ui/costs")
    assert '<tr class="group"' not in t
    totals = t[t.find('<tr id="totals"'):]
    assert ">0<" in totals
    assert "model-x" not in t
    owner = new_user(role="owner")
    t = page(client, owner, "/ui/costs", group_by="model", **RANGE)
    totals = t[t.find('<tr id="totals"'):]
    assert ">12<" in totals


def no_secret(t, *, token=False):
    for needle in ("password_hash", "token_hash", "argon2"):
        assert needle not in t, needle
    if not token:
        assert "cwk_" not in t


def test_ac_86_token_shown_once(client, store, new_user, new_agent,
                                new_project, new_ticket):
    s = admin_scene(client, store, new_user, new_agent, new_project, new_ticket)
    member = s["member"]
    t = page(client, member, "/ui/tokens")
    assert "fixture" in t
    assert "cwk_" not in t
    r = post(client, member, "/ui/tokens", name="laptop <1>", next="/ui/tokens")
    assert r.status_code == 200, (r.status_code, r.text[:300])
    for needle in ("Copy this token now. It cannot be shown again.",
                   'id="new-token"', "laptop &lt;1&gt;"):
        assert needle in r.text, needle
    tok = new_token_in(r.text)
    r = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + tok})
    assert r.status_code == 200, r.text[:300]
    assert r.json()["user"]["id"] == member["id"]
    t = page(client, member, "/ui/tokens")
    assert "laptop &lt;1&gt;" in t
    assert "cwk_" not in t
    assert "Copy this token" not in t


def test_ac_86_token_revoke_and_isolation(client, store, new_user, new_agent,
                                          new_project, new_ticket):
    s = admin_scene(client, store, new_user, new_agent, new_project, new_ticket)
    member, viewer = s["member"], s["viewer"]
    r = post(client, member, "/ui/tokens", name="laptop", next="/ui/tokens")
    assert r.status_code == 200, r.text[:300]
    tok = new_token_in(r.text)
    r = client.get("/api/v1/auth/tokens", headers=member["headers"])
    assert r.status_code == 200, r.text[:300]
    ids = [row for row in r.json()["items"] if row["name"] == "laptop"]
    assert len(ids) == 1, r.text[:300]
    tid = ids[0]["id"]
    r = post(client, member, "/ui/tokens/{}/revoke".format(tid),
             next="/ui/tokens")
    went(r, "/ui/tokens")
    r = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + tok})
    assert r.status_code == 401, (r.status_code, r.text[:300])
    r = post(client, member, "/ui/tokens", name="", next="/ui/tokens")
    refused(r, "/ui/tokens")
    t = page(client, viewer, "/ui/tokens")
    assert "laptop" not in t
    r = client.get("/api/v1/auth/tokens", headers=member["headers"])
    assert r.status_code == 200, r.text[:300]
    fix = [row for row in r.json()["items"] if row["name"] == "fixture"][0]
    r = post(client, viewer, "/ui/tokens/{}/revoke".format(fix["id"]),
             next="/ui/tokens")
    refused(r, "/ui/tokens")
    r = client.get("/api/v1/auth/me", headers=member["headers"])
    assert r.status_code == 200, r.text[:300]


def test_ac_86_agents_page(client, store, new_user, new_agent, new_project,
                           new_ticket):
    clock.set_for_tests(T0_96)
    viewer = new_user(role="viewer")
    seed_96(store)
    t = page(client, viewer, "/ui/agents")
    row = row_of(t, "agent", "agent-x")
    r = client.get("/api/v1/reports/cost", headers=viewer["headers"],
                   params={"group_by": "agent"})
    assert r.status_code == 200, r.text[:300]
    rows = {row["group"]["agent"]: row["metrics"]
            for row in r.json()["rows"]}
    x = rows[agent_id_for(client, viewer, "agent-x")]
    assert "worker" in row
    assert "3" in row
    assert "cloud-a" in row
    assert "$0.1000" in row
    assert "{:.1%}".format(x["pass_rate"]) in row
    no_secret(t)
    agent = new_agent()
    name = agent_name(client, viewer, agent)
    t = page(client, viewer, "/ui/agents")
    row = row_of(t, "agent", name)
    assert "$0.0000" in row
    assert "-" in row
    no_secret(t)


def agent_id_for(client, viewer, name):
    r = client.get("/api/v1/agents", headers=viewer["headers"])
    assert r.status_code == 200, r.text[:300]
    for row in r.json()["items"]:
        if row["name"] == name:
            return row["id"]
    raise AssertionError(name + " not listed")


def test_ac_86_agent_detail_and_forms(client, store, new_user, new_agent,
                                      new_project, new_ticket):
    s = admin_scene(client, store, new_user, new_agent, new_project, new_ticket)
    member, admin = s["member"], s["admin"]
    agent = s["agent"]
    name = agent_name(client, member, agent)
    t = page(client, member, "/ui/agents/" + name)
    assert name in t
    assert "qwen3.8:27b" in t
    assert forms(t) == ["/ui/logout"]
    t = page(client, admin, "/ui/agents/" + name)
    for action in ("/ui/agents/{}/edit".format(name),
                   "/ui/agents/{}/tokens".format(name)):
        assert action in forms(t), action
    r = client.get("/api/v1/agents/{}".format(agent["id"]),
                   headers=member["headers"])
    assert r.status_code == 200, r.text[:300]
    before = r.json()
    r = post(client, admin, "/ui/agents/{}/edit".format(name),
             tier="3", model="new-model", is_active="false",
             parameters='{"temperature": 0.2}', tools="",
             endpoint_id=before["endpoint_id"],
             next="/ui/agents/" + name)
    went(r, "/ui/agents/" + name)
    r = client.get("/api/v1/agents/{}".format(agent["id"]),
                   headers=member["headers"])
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert body["tier"] == 3
    assert body["model"] == "new-model"
    assert body["is_active"] is False
    assert body["parameters"] == {"temperature": 0.2}
    r = post(client, admin, "/ui/agents/{}/tokens".format(name), name="ci",
             next="/ui/agents/" + name)
    assert r.status_code == 200, r.text[:300]
    tok = new_token_in(r.text)
    r = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + tok})
    assert r.status_code == 200, r.text[:300]
    assert r.json()["agent"]["id"] == agent["id"]
    r = client.get("/api/v1/auth/tokens", headers=admin["headers"],
                   params={"principal": "agent:" + agent["id"]})
    assert r.status_code == 200, r.text[:300]
    tid = [row for row in r.json()["items"] if row["name"] == "ci"][0]["id"]
    r = post(client, admin, "/ui/tokens/{}/revoke".format(tid),
             next="/ui/agents/" + name)
    went(r, "/ui/agents/" + name)
    r = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + tok})
    assert r.status_code == 401, (r.status_code, r.text[:300])
    r = post(client, member, "/ui/agents/{}/edit".format(name), tier="4",
             next="/ui/agents/" + name)
    refused(r, "/ui/agents/" + name)
    r = client.get("/api/v1/agents/{}".format(agent["id"]),
                   headers=member["headers"])
    assert r.json()["tier"] == 3
    r = post(client, admin, "/ui/agents/{}/edit".format(name), tier="9",
             next="/ui/agents/" + name)
    refused(r, "/ui/agents/" + name)
    r = client.get("/ui/agents/nobody", headers=ui(member),
                   follow_redirects=False)
    assert r.status_code == 404, (r.status_code, r.text[:300])
    assert r.json()["error"]["code"] == "not_found"


def test_ac_86_endpoint_pages_and_forms(client, store, new_user, new_agent,
                                        new_project, new_ticket):
    s = admin_scene(client, store, new_user, new_agent, new_project, new_ticket)
    viewer, admin, member = s["viewer"], s["admin"], s["member"]
    t = page(client, viewer, "/ui/endpoints")
    row = row_of(t, "endpoint", "fixture-endpoint")
    assert "local" in row
    assert "$0.5000" in row
    r = client.get("/api/v1/agents/{}".format(s["agent"]["id"]),
                   headers=viewer["headers"])
    assert r.status_code == 200, r.text[:300]
    # 5.7: GET /agents/{id} answers the agent, which carries endpoint_name,
    # not a nested endpoint object. The routes below accept the name.
    ep = {"name": r.json()["endpoint_name"], "id": r.json()["endpoint_id"]}
    t = page(client, viewer, "/ui/endpoints/" + ep["name"])
    assert forms(t) == ["/ui/logout"]
    t = page(client, admin, "/ui/endpoints/" + ep["name"])
    for action in ("/ui/endpoints/{}/edit".format(ep["name"]),
                   "/ui/endpoints/{}/prices".format(ep["name"])):
        assert action in forms(t), action
    r = post(client, admin, "/ui/endpoints/{}/edit".format(ep["name"]),
             per_gpu_hour_usd="0.75", gpu_count="2",
             next="/ui/endpoints/" + ep["name"])
    went(r, "/ui/endpoints/" + ep["name"])
    r = client.get("/api/v1/endpoints/{}".format(ep["id"]),
                   headers=viewer["headers"])
    assert r.status_code == 200, r.text[:300]
    assert r.json()["per_gpu_hour_usd"] == 0.75
    assert r.json()["gpu_count"] == 2
    r = post(client, admin, "/ui/endpoints/{}/prices".format(ep["name"]),
             model="vendor/m", input_per_mtok="0.5", output_per_mtok="1.5",
             cache_read_per_mtok="", next="/ui/endpoints/" + ep["name"])
    went(r, "/ui/endpoints/" + ep["name"])
    r = client.get("/api/v1/endpoints/{}/prices".format(ep["id"]),
                   headers=viewer["headers"])
    assert r.status_code == 200, r.text[:300]
    prices = [row for row in r.json()["items"] if row["model"] == "vendor/m"]
    assert len(prices) == 1, r.text[:300]
    assert prices[0]["input_per_mtok"] == 0.5
    assert prices[0]["output_per_mtok"] == 1.5
    t = page(client, viewer, "/ui/endpoints/" + ep["name"])
    assert "vendor/m" in t
    r = post(client, admin, "/ui/endpoints/{}/prices".format(ep["name"]),
             model="vendor/m", input_per_mtok="0.7", output_per_mtok="1.5",
             cache_read_per_mtok="", next="/ui/endpoints/" + ep["name"])
    went(r, "/ui/endpoints/" + ep["name"])
    r = client.get("/api/v1/endpoints/{}/prices".format(ep["id"]),
                   headers=viewer["headers"])
    assert r.status_code == 200, r.text[:300]
    prices = [row for row in r.json()["items"] if row["model"] == "vendor/m"]
    assert len(prices) == 1, r.text[:300]
    assert prices[0]["input_per_mtok"] == 0.7
    r = post(client, admin,
             "/ui/endpoints/{}/prices/{}/delete".format(ep["name"], prices[0]["id"]),
             next="/ui/endpoints/" + ep["name"])
    went(r, "/ui/endpoints/" + ep["name"])
    r = client.get("/api/v1/endpoints/{}/prices".format(ep["id"]),
                   headers=viewer["headers"])
    assert r.status_code == 200, r.text[:300]
    assert not [row for row in r.json()["items"] if row["model"] == "vendor/m"]
    r = post(client, admin, "/ui/endpoints/{}/prices".format(ep["name"]),
             model="vendor/m", input_per_mtok="abc", output_per_mtok="1.5",
             cache_read_per_mtok="", next="/ui/endpoints/" + ep["name"])
    refused(r, "/ui/endpoints/" + ep["name"])
    r = client.get("/api/v1/endpoints/{}/prices".format(ep["id"]),
                   headers=viewer["headers"])
    assert not [row for row in r.json()["items"] if row["model"] == "vendor/m"]
    r = post(client, member, "/ui/endpoints/{}/prices".format(ep["name"]),
             model="vendor/m2", input_per_mtok="0.5", output_per_mtok="1.5",
             cache_read_per_mtok="", next="/ui/endpoints/" + ep["name"])
    refused(r, "/ui/endpoints/" + ep["name"])
    r = client.get("/api/v1/endpoints/{}/prices".format(ep["id"]),
                   headers=viewer["headers"])
    assert not [row for row in r.json()["items"] if row["model"] == "vendor/m2"]


def test_ac_86_project_pages_and_forms(client, store, new_user, new_agent,
                                       new_project, new_ticket):
    s = admin_scene(client, store, new_user, new_agent, new_project, new_ticket)
    member, owner, viewer = s["member"], s["owner"], s["viewer"]
    t = page(client, member, "/ui/projects")
    row = row_of(t, "project", ">VIS<")
    assert '<td class="open-count">2</td>' in row
    assert '<td class="progress-count">1</td>' in row
    row = row_of(t, "project", ">OTH<")
    assert '<td class="open-count">1</td>' in row
    assert '<td class="progress-count">0</td>' in row
    assert "HID" not in t
    t = page(client, owner, "/ui/projects")
    row = row_of(t, "project", ">HID<")
    assert '<td class="open-count">2</td>' in row
    assert '<td class="progress-count">1</td>' in row
    t = page(client, viewer, "/ui/projects/VIS")
    assert "VIS" in t
    for needle in ("default_requires_verdict", "default_min_tier",
                   "default_max_attempts"):
        assert needle in t, needle
    assert forms(t) == ["/ui/logout"]
    r = client.get("/ui/projects/HID", headers=ui(member),
                   follow_redirects=False)
    assert r.status_code == 404, (r.status_code, r.text[:300])
    assert r.json()["error"]["code"] == "not_found"
    pa = new_user(role="viewer")
    with store.transaction("system") as tx:
        tx.insert("project_permissions", {
            "project_id": s["projects"]["VIS"]["id"],
            "user_id": pa["id"], "role": "admin"})
    t = page(client, pa, "/ui/projects/VIS")
    for action in ("/ui/projects/VIS/edit", "/ui/projects/VIS/permissions",
                   "/ui/projects/VIS/permissions/{}/delete".format(pa["id"])):
        assert action in forms(t), action
    r = post(client, pa, "/ui/projects/VIS/edit", name="Renamed",
             default_min_tier="3", status="paused",
             next="/ui/projects/VIS")
    went(r, "/ui/projects/VIS")
    r = client.get("/api/v1/projects/VIS", headers=owner["headers"])
    assert r.status_code == 200, r.text[:300]
    assert r.json()["name"] == "Renamed"
    assert r.json()["default_min_tier"] == 3
    assert r.json()["status"] == "paused"
    r = post(client, pa, "/ui/projects/VIS/permissions", user_id=member["id"],
             role="viewer", next="/ui/projects/VIS")
    went(r, "/ui/projects/VIS")
    r = client.get("/api/v1/projects/VIS/permissions", headers=owner["headers"])
    assert r.status_code == 200, r.text[:300]
    perms = [row for row in r.json()["items"] if row["user_id"] == member["id"]]
    assert len(perms) == 1 and perms[0]["role"] == "viewer"
    r = post(client, pa, "/ui/projects/VIS/permissions", user_id=member["id"],
             role="member", next="/ui/projects/VIS")
    went(r, "/ui/projects/VIS")
    r = client.get("/api/v1/projects/VIS/permissions", headers=owner["headers"])
    assert r.status_code == 200, r.text[:300]
    perms = [row for row in r.json()["items"] if row["user_id"] == member["id"]]
    assert len(perms) == 1 and perms[0]["role"] == "member"
    r = post(client, pa,
             "/ui/projects/VIS/permissions/{}/delete".format(member["id"]),
             next="/ui/projects/VIS")
    went(r, "/ui/projects/VIS")
    r = client.get("/api/v1/projects/VIS/permissions", headers=owner["headers"])
    assert r.status_code == 200, r.text[:300]
    assert not [row for row in r.json()["items"]
                if row["user_id"] == member["id"]]
    r = post(client, pa, "/ui/projects/VIS/permissions", user_id=member["id"],
             role="owner", next="/ui/projects/VIS")
    refused(r, "/ui/projects/VIS")
    r = client.get("/api/v1/projects/VIS/permissions", headers=owner["headers"])
    assert r.status_code == 200, r.text[:300]
    assert not [row for row in r.json()["items"]
                if row["user_id"] == member["id"]]
    r = post(client, member, "/ui/projects/VIS/edit", name="By Member",
             next="/ui/projects/VIS")
    refused(r, "/ui/projects/VIS")
    r = client.get("/api/v1/projects/VIS", headers=owner["headers"])
    assert r.json()["name"] == "Renamed"
    r = post(client, pa, "/ui/projects/OTH/edit", name="By PA",
             next="/ui/projects/OTH")
    refused(r, "/ui/projects/OTH")
    r = client.get("/api/v1/projects/OTH", headers=owner["headers"])
    assert r.status_code == 200, r.text[:300]
    assert r.json()["name"] != "By PA"


def test_ac_86_users_page_and_forms(client, store, new_user, new_agent,
                                    new_project, new_ticket):
    s = admin_scene(client, store, new_user, new_agent, new_project, new_ticket)
    admin, member, owner = s["admin"], s["member"], s["owner"]
    t = page(client, admin, "/ui/users")
    r = client.get("/api/v1/users", headers=admin["headers"])
    assert r.status_code == 200, r.text[:300]
    users = r.json()["items"]
    assert t.count('<tr class="user"') == len(users)
    for user in users:
        assert user["email"] in t, user["email"]
    no_secret(t)
    r = client.get("/ui/users", headers=ui(member), follow_redirects=False)
    assert r.status_code == 403, (r.status_code, r.text[:300])
    assert r.json()["error"]["code"] == "forbidden"
    r = post(client, admin, "/ui/users", email="New@Example.com",
             display_name="New <One>", password="correct-horse-battery",
             role="member", next="/ui/users")
    went(r, "/ui/users")
    r = client.post("/api/v1/auth/login",
                    json={"email": "new@example.com",
                          "password": "correct-horse-battery"})
    assert r.status_code == 200, r.text[:300]
    login_token = r.json()["token"]
    r = client.get("/api/v1/users", headers=admin["headers"])
    assert r.status_code == 200, r.text[:300]
    created = [row for row in r.json()["items"]
               if row["email"] == "new@example.com"]
    assert len(created) == 1, r.text[:300]
    uid = created[0]["id"]
    t = page(client, admin, "/ui/users")
    assert "New &lt;One&gt;" in t
    r = post(client, admin, "/ui/users/{}/edit".format(uid), role="viewer",
             next="/ui/users")
    went(r, "/ui/users")
    r = client.get("/api/v1/users", headers=admin["headers"])
    assert r.status_code == 200, r.text[:300]
    created = [row for row in r.json()["items"]
               if row["email"] == "new@example.com"][0]
    assert created["role"] == "viewer"
    r = post(client, admin, "/ui/users/{}/edit".format(uid), is_active="false",
             next="/ui/users")
    went(r, "/ui/users")
    r = client.get("/api/v1/users", headers=admin["headers"])
    assert r.status_code == 200, r.text[:300]
    created = [row for row in r.json()["items"]
               if row["email"] == "new@example.com"][0]
    assert created["is_active"] is False
    # A session token minted while the user was active: the login above (line
    # 1741) returned one, and /api/v1/auth/me rechecks is_active at request time
    # (clockwork/auth.py principal_from_token), so the 401 below is what
    # deactivation must cause. The helper cannot re-log in here: login itself
    # requires is_active (clockwork/services/users.py:18).
    tok = login_token
    r = client.get("/api/v1/auth/me",
                   headers={"Authorization": "Bearer " + tok})
    assert r.status_code == 401, (r.status_code, r.text[:300])
    r = post(client, admin, "/ui/users/{}/edit".format(uid), is_active="true",
             next="/ui/users")
    went(r, "/ui/users")
    r = client.get("/api/v1/users", headers=admin["headers"])
    assert r.status_code == 200, r.text[:300]
    created = [row for row in r.json()["items"]
               if row["email"] == "new@example.com"][0]
    assert created["is_active"] is True
    r = post(client, admin, "/ui/users", email="Boss@Example.com",
             display_name="Boss", password="correct-horse-battery",
             role="admin", next="/ui/users")
    refused(r, "/ui/users")
    r = client.get("/api/v1/users", headers=admin["headers"])
    assert r.status_code == 200, r.text[:300]
    assert not [row for row in r.json()["items"]
                if row["email"] == "boss@example.com"]
    r = post(client, admin, "/ui/users", email="Short@Example.com",
             display_name="Short", password="short", role="member",
             next="/ui/users")
    refused(r, "/ui/users")
    r = post(client, owner, "/ui/users/{}/edit".format(owner["id"]),
             role="member", next="/ui/users")
    refused(r, "/ui/users")
    r = client.get("/api/v1/users", headers=admin["headers"])
    assert r.status_code == 200, r.text[:300]
    me = [row for row in r.json()["items"] if row["id"] == owner["id"]][0]
    assert me["role"] == "owner"
    n0 = len(r.json()["items"])
    r = post(client, member, "/ui/users", email="M@Example.com",
             display_name="M", password="correct-horse-battery",
             role="member", next="/ui/users")
    refused(r, "/ui/users")
    r = client.get("/api/v1/users", headers=admin["headers"])
    assert r.status_code == 200, r.text[:300]
    assert len(r.json()["items"]) == n0


def r_new_token(client, email):
    r = client.post("/api/v1/auth/login",
                    json={"email": email, "password": "correct-horse-battery"})
    assert r.status_code == 200, r.text[:300]
    return r.json()["token"]


def test_ac_86_every_role_can_open_the_pages(client, store, new_user, new_agent,
                                             new_project, new_ticket):
    s = admin_scene(client, store, new_user, new_agent, new_project, new_ticket)
    viewer = s["viewer"]
    nobody = new_user(role="none")
    for user in (viewer, nobody):
        for url in ("/ui/costs", "/ui/agents", "/ui/endpoints",
                    "/ui/projects", "/ui/tokens"):
            t = page(client, user, url)
            assert "HID" not in t, (user["email"], url)
        r = client.get("/ui/users", headers=ui(user), follow_redirects=False)
        assert r.status_code == 403, (user["email"], r.status_code)
        assert r.json()["error"]["code"] == "forbidden"
    for url in ("/ui/costs", "/ui/agents", "/ui/endpoints", "/ui/projects",
                "/ui/tokens", "/ui/users", "/ui/agents/x", "/ui/endpoints/x",
                "/ui/projects/VIS"):
        r = client.get(url, follow_redirects=False)
        to_login(r)
    for url in ("/ui/tokens", "/ui/users"):
        r = client.post(url, follow_redirects=False)
        to_login(r)


def test_ac_86_no_secret_and_no_work_form_on_any_page(client, store, new_user,
                                                      new_agent, new_project,
                                                      new_ticket):
    s = admin_scene(client, store, new_user, new_agent, new_project, new_ticket)
    owner = s["owner"]
    vis = s["projects"]["VIS"]
    t = new_ticket(vis, title="the run ticket")
    agent = new_agent()
    run = claim(client, agent, t)
    complete(client, agent, run)
    r = client.get("/api/v1/endpoints", headers=owner["headers"])
    assert r.status_code == 200, r.text[:300]
    ep = [row for row in r.json()["items"]
          if row["name"].startswith("fixture-endpoint")][0]
    urls = ["/ui/activity", "/ui/tickets", "/ui/tickets/new",
            "/ui/tickets/{}".format(t["ref"]),
            "/ui/tickets/{}/edit".format(t["ref"]), "/ui/costs", "/ui/agents",
            "/ui/agents/" + agent_name(client, owner, agent),
            "/ui/endpoints", "/ui/endpoints/" + ep["name"], "/ui/projects",
            "/ui/projects/VIS", "/ui/users", "/ui/tokens"]
    for url in urls:
        r = client.get(url, headers=ui(owner), follow_redirects=False)
        assert r.status_code == 200, (url, r.status_code, r.text[:300])
        no_secret(r.text)
        for m in re.finditer(r'<form\b[^>]*>', r.text):
            am = re.search(r'action="([^"]*)"', m.group(0))
            assert am, m.group(0)
            for word in ("claim", "complete", "fail", "heartbeat", "usage"):
                assert word not in am.group(1), (url, am.group(1))
        assert "hx-post" not in r.text
        for attr in ("src", "href", "action", "hx-get"):
            for value in re.findall(attr + r'="([^"]+)"', r.text):
                assert value.startswith("/ui/"), (url, attr, value)


def test_ac_83_form_offers_priorities_and_edit_is_member_only(
        client, store, new_user, new_agent, new_project, new_ticket):
    s = story(client, store, new_user, new_agent, new_project, new_ticket)
    for url in ("/ui/tickets/new", "/ui/tickets/VIS-001/edit"):
        t = page(client, s["member"], url)
        for priority in ("urgent", "high", "medium", "low"):
            assert '<option value="{}"'.format(priority) in t, (url, priority)
    r = client.get("/ui/tickets/VIS-001/edit", headers=ui(s["viewer"]),
                   follow_redirects=False)
    assert r.status_code == 403, (r.status_code, r.text[:300])
    assert r.json()["error"]["code"] == "forbidden"
