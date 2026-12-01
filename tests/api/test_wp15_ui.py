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
