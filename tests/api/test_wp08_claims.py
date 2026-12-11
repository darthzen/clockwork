"""WP-08: AC-37, AC-38, AC-40. Claims and the run lifecycle (14.9)."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from datetime import datetime, timezone

from clockwork import clock
from clockwork.present import ts

FIXED = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)

TICKET_KEYS = ["id", "project_id", "number", "title", "description",
               "acceptance_criteria", "type", "status", "priority",
               "assignee_agent_id", "claimant_run_id", "parent_id", "due_at",
               "estimate", "blocked_reason", "machine_check_command",
               "requires_verdict", "min_tier", "max_attempts", "attempt_count",
               "timeout_count", "started_at", "completed_at", "metadata",
               "created_by", "created_at", "updated_by", "updated_at", "ref",
               "project_key", "labels", "depends_on", "ready"]
GET_TICKET_KEYS = TICKET_KEYS + ["runs"]
EVENT_KEYS = ["seq", "project_id", "ticket_id", "run_id", "kind", "detail",
              "created_by", "created_at", "updated_by", "updated_at",
              "ticket_ref"]
RUN_KEYS = ["id", "ticket_id", "agent_id", "endpoint_id", "tier", "state",
            "result", "acceptance_criteria", "machine_check_command",
            "requires_verdict", "last_heartbeat_at", "model_requested",
            "model_used_reported", "model_used_verified", "model_used",
            "models_verified", "parameters", "parameters_hash", "tokens_input",
            "tokens_output", "tokens_cache_read", "tokens_input_verified",
            "tokens_output_verified", "tokens_cache_read_verified",
            "cost_reported_usd", "cost_computed_usd", "cost_verified_usd",
            "cost_usd", "verification_state", "verification_error",
            "verified_at", "mismatch", "mismatch_reasons", "latency_ms",
            "inference_time_s", "throughput_tps", "shadow_cost_per_mtok",
            "rounds", "error", "success_claimed", "result_summary", "artifacts",
            "release_reason", "started_at", "finished_at", "created_by",
            "created_at", "updated_by", "updated_at", "confidence", "handoff_reason",
            "handed_off_by", "handed_off_at", "ticket_ref",
            "agent_name", "check_result", "verdict"]


def expect_error(response, status, code):
    assert response.status_code == status
    body = response.json()
    assert body["error"]["code"] == code
    return body


def named_fields(body):
    return [f["field"] for f in body["error"]["details"]["fields"]]


def assert_ticket(obj):
    assert list(obj.keys()) == TICKET_KEYS
    return obj


def assert_get_ticket(obj):
    assert list(obj.keys()) == GET_TICKET_KEYS
    return obj


def assert_event(obj):
    assert list(obj.keys()) == EVENT_KEYS
    return obj


def assert_run(obj):
    assert list(obj.keys()) == RUN_KEYS
    return obj


_agent_counter = 0


def _next_agent_names(prefix):
    global _agent_counter
    _agent_counter += 1
    return "wp08-{}-ep-{}".format(prefix, _agent_counter), \
           "wp08-{}-agent-{}".format(prefix, _agent_counter)


def api_agent(client, admin, *, role="worker", tier=2, provider_api="none",
              parameters=None, is_active=True):
    """An agent with a working token, made entirely through the API."""
    body = {"role": role, "tier": tier}
    endpoint_id = None
    if role == "worker":
        ep_name, agent_name = _next_agent_names("w")
        ep_body = {"name": ep_name, "kind": "local",
                   "per_gpu_hour_usd": 0.35}
        if provider_api == "openrouter":
            ep_body = {"name": ep_name, "kind": "cloud",
                       "provider_api": "openrouter"}
        r = client.post("/api/v1/endpoints", headers=admin["headers"],
                        json=ep_body)
        assert r.status_code == 201, r.text
        endpoint_id = r.json()["id"]
        body["name"] = agent_name
        body["endpoint_id"] = endpoint_id
        body["model"] = "vendor/model-x"
        if parameters is not None:
            body["parameters"] = parameters
    else:
        _, agent_name = _next_agent_names(role)
        body["name"] = agent_name
    r = client.post("/api/v1/agents", headers=admin["headers"], json=body)
    assert r.status_code == 201, r.text
    agent = r.json()
    if parameters is not None:
        from clockwork import canonical
        assert agent["parameters_hash"] == canonical.parameters_hash(parameters)
    else:
        from clockwork import canonical
        assert agent["parameters_hash"] == canonical.parameters_hash({})
    if not is_active:
        r = client.patch("/api/v1/agents/{}".format(agent["id"]),
                         headers=admin["headers"],
                         json={"is_active": False})
        assert r.status_code == 200, r.text
    r = client.post("/api/v1/auth/tokens", headers=admin["headers"],
                    json={"name": "t",
                          "principal": "agent:{}".format(agent["id"])})
    assert r.status_code == 201, r.text
    token = r.json()["token"]
    return {"id": agent["id"], "ref": "agent:{}".format(agent["id"]),
            "name": agent["name"],
            "headers": {"Authorization": "Bearer " + token},
            "endpoint_id": endpoint_id, "tier": tier,
            "model": agent.get("model"),
            "parameters": agent["parameters"],
            "parameters_hash": agent["parameters_hash"]}


def api_ticket(client, user, project, **fields):
    body = {"title": "Do the thing", "acceptance_criteria": "it works"}
    body.update(fields)
    r = client.post("/api/v1/projects/{}/tickets".format(project["id"]),
                    headers=user["headers"], json=body)
    assert r.status_code == 201, r.text
    return assert_ticket(r.json())


def claim(client, agent, ticket):
    return client.post("/api/v1/tickets/{}/claim".format(ticket["id"]),
                       headers=agent["headers"], json={})


def claim_next(client, agent, **body):
    return client.post("/api/v1/claims/next", headers=agent["headers"],
                       json=body)


def store_update(store, table, row_id, **values):
    with store.transaction("system") as tx:
        return tx.update(table, {"id": row_id}, values)


def get_ticket(client, headers, ticket):
    r = client.get("/api/v1/tickets/{}".format(ticket["id"]),
                   headers=headers)
    assert r.status_code == 200, r.text
    return assert_get_ticket(r.json())


def events_of(client, headers, ticket):
    r = client.get("/api/v1/tickets/{}/events?limit=200".format(ticket["id"]),
                   headers=headers)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    return sorted(items, key=lambda e: e["seq"])


def list_project_tickets(client, headers, project, **params):
    r = client.get("/api/v1/projects/{}/tickets?limit=200".format(
        project["id"]), headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def make_project(client, admin, key, status="active"):
    r = client.post("/api/v1/projects", headers=admin["headers"],
                    json={"key": key, "name": key})
    assert r.status_code == 201, r.text
    if status != "active":
        r = client.patch("/api/v1/projects/{}".format(key),
                         headers=admin["headers"],
                         json={"status": status})
        assert r.status_code == 200, r.text
    return {"id": r.json()["id"], "key": key}


def build_tickets(store, project, specs):
    """specs: a list of (priority, type, min_tier, assignee_agent_id, deps).

    deps is a list of ticket ids this ticket depends on. Returns the ticket
    rows, in creation order.
    """
    from tests.store.conftest import make_ticket

    with store.transaction("system") as tx:
        row = tx.get("projects", {"id": project["id"]}, for_update=True)
        tickets = []
        for spec in specs:
            priority, ttype, min_tier, assignee, deps = spec
            t = make_ticket(tx, row, number=row["next_ticket_number"])
            row = tx.update("projects", {"id": row["id"]},
                            {"next_ticket_number": row["next_ticket_number"] + 1})
            updates = {"priority": priority, "type": ttype, "min_tier": min_tier}
            if assignee is not None:
                updates["assignee_agent_id"] = assignee
            t = tx.update("tickets", {"id": t["id"]}, updates)
            for dep in deps:
                tx.insert("ticket_dependencies",
                          {"ticket_id": t["id"],
                           "depends_on_ticket_id": dep})
            tickets.append(t)
        return tickets


# --- AC-37: POST /claims/next -------------------------------------------------


def test_ac_37_priority_then_oldest(client, store, new_user, new_project,
                                    new_agent):
    admin = new_user(role="admin")
    proj = new_project(key="AC37A")
    w = new_agent()
    tickets = build_tickets(store, proj, [
        ("low", "task", 1, None, []),
        ("urgent", "task", 1, None, []),
        ("medium", "task", 1, None, []),
        ("high", "task", 1, None, []),
        ("urgent", "task", 1, None, []),
    ])
    urgent = sorted([t for t, p in zip(tickets,
                 ["low", "urgent", "medium", "high", "urgent"])
                 if p == "urgent"], key=lambda t: t["id"])
    expected = [urgent[0]["id"], urgent[1]["id"], tickets[3]["id"],
                tickets[2]["id"], tickets[0]["id"]]
    for expected_id in expected:
        r = claim_next(client, w)
        assert r.status_code == 200, r.text
        body = r.json()
        assert list(body.keys()) == ["ticket", "run"]
        t = assert_ticket(body["ticket"])
        run = assert_run(body["run"])
        assert t["id"] == expected_id
        assert run["ticket_id"] == expected_id
        assert run["state"] == "running"
        store_update(store, "tickets", t["id"], status="blocked")
    r = claim_next(client, w)
    assert r.status_code == 204
    assert r.content == b""


def test_ac_37_none_eligible_is_204(client, store, new_user, new_project,
                                    new_agent):
    admin = new_user(role="admin")
    proj = new_project(key="AC37B")
    w = new_agent()
    from tests.store.conftest import make_ticket
    with store.transaction("system") as tx:
        row = tx.get("projects", {"id": proj["id"]}, for_update=True)
        t1 = make_ticket(tx, row, number=1)
        row = tx.update("projects", {"id": row["id"]},
                        {"next_ticket_number": row["next_ticket_number"] + 1})
        t2 = make_ticket(tx, row, number=2)
        tx.insert("ticket_dependencies",
                  {"ticket_id": t2["id"],
                   "depends_on_ticket_id": t1["id"]})
    # t1 is open and ready: control, it must be claimable
    r = claim_next(client, w)
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["id"] == t1["id"]
    store_update(store, "tickets", t1["id"], status="blocked")
    # now nothing is eligible (t2 waits on t1, t1 is blocked)
    r = claim_next(client, w)
    assert r.status_code == 204
    assert r.content == b""
    # t1 was blocked by the test itself; only t2 (waiting on t1) must be open
    with store.transaction("system") as tx:
        assert tx.get("tickets", {"id": t2["id"]})["status"] == "open"


def test_ac_37_body_filters(client, store, new_user, new_project, new_agent):
    admin = new_user(role="admin")
    proj = new_project(key="AC37C")
    oth = new_project(key="OTH")
    w = new_agent()
    # proj: a bug (older) and a task; oth: an open task (older, hidden)
    tickets = build_tickets(store, proj, [
        ("medium", "bug", 1, None, []),
        ("medium", "task", 1, None, []),
    ])
    oth_tickets = build_tickets(store, oth, [
        ("medium", "task", 1, None, []),
    ])
    # (a) project_id by id
    r = claim_next(client, w, project_id=proj["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert list(body.keys()) == ["ticket", "run"]
    assert body["ticket"]["id"] == tickets[0]["id"]
    store_update(store, "tickets", tickets[0]["id"], status="blocked")
    # (b) project_id by key
    r = claim_next(client, w, project_id=proj["key"])
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["id"] == tickets[1]["id"]
    store_update(store, "tickets", tickets[1]["id"], status="blocked")
    # the hidden ticket of OTH is untouched
    with store.transaction("system") as tx:
        assert tx.get("tickets", {"id": oth_tickets[0]["id"]})["status"] == "open"
    # (c) type: only the bug matches
    r = claim_next(client, w, project_id=proj["id"], type="bug")
    assert r.status_code == 204
    r = claim_next(client, w, project_id=proj["id"], type="task")
    assert r.status_code == 204
    # (d) min_tier_at_least: the ready ticket has min_tier 1, so 3 matches none
    r = claim_next(client, w, project_id=proj["id"], min_tier_at_least=3)
    assert r.status_code == 204
    # (e) unknown project: 204, the filter matched nothing, nothing consumed
    r = claim_next(client, w, project_id="NOPE")
    assert r.status_code == 204
    assert r.content == b""
    # (a) and (b) blocked proj's own tickets; only OTH's ticket must be
    #     untouched (a 204 consumed nothing)
    with store.transaction("system") as tx:
        assert tx.get("tickets", {"id": oth_tickets[0]["id"]})["status"] == "open"


def test_ac_37_who_and_validation(client, store, new_user, new_project,
                                  new_agent):
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC37D", grants={m["id"]: "member"})
    # one ready ticket, made through the API by the member
    t = api_ticket(client, m, proj, priority="medium")
    # (a) a verifier, a runner and a member user: 403, also with an unknown
    #     project_id (the right is checked before the body is used)
    v = api_agent(client, admin, role="verifier")
    rr = api_agent(client, admin, role="runner")
    for caller, body in ((v, {}), (rr, {}), (m, {}),
                         (v, {"project_id": "NOPE"}),
                         (rr, {"project_id": "NOPE"}),
                         (m, {"project_id": "NOPE"})):
        r = claim_next(client, caller, **body)
        expect_error(r, 403, "forbidden")
    # (b) an inactive worker: 409, the ticket is still open
    off = api_agent(client, admin, is_active=False)
    r = claim_next(client, off)
    body = expect_error(r, 409, "agent_inactive")
    assert body["error"]["details"] is None
    with store.transaction("system") as tx:
        assert tx.get("tickets", {"id": t["id"]})["status"] == "open"
    # (c) no token: 401
    r = client.post("/api/v1/claims/next", json={})
    expect_error(r, 401, "unauthenticated")
    # (d) 422, sent by a worker
    w = new_agent()
    for bad in ({"min_tier_at_least": 0}, {"min_tier_at_least": 5},
                {"type": "Bad"}, {"colour": "red"}):
        r = claim_next(client, w, **bad)
        body = expect_error(r, 422, "validation_failed")
        fields = named_fields(body)
        if "min_tier_at_least" in bad:
            assert "min_tier_at_least" in fields
        elif "type" in bad:
            assert "type" in fields
        else:
            assert "colour" in fields
    # (e) the control: an empty body from the worker claims the ticket
    r = claim_next(client, w)
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["id"] == t["id"]


def test_ac_37_twenty_at_once(client, store, new_user, new_project,
                              new_agent):
    admin = new_user(role="admin")
    proj = new_project(key="AC37E")
    tickets = build_tickets(store, proj, [
        ("medium", "task", 1, None, []) for _ in range(10)
    ])
    callers = [new_agent() for _ in range(20)]
    barrier = threading.Barrier(20)
    results = []
    lock = threading.Lock()

    def one(agent):
        barrier.wait(timeout=10)
        r = claim_next(client, agent)
        with lock:
            results.append(r)

    with ThreadPoolExecutor(max_workers=20) as pool:
        futures = [pool.submit(one, agent) for agent in callers]
        for f in futures:
            f.result(timeout=60)

    codes = sorted(r.status_code for r in results)
    assert codes == [200] * 10 + [204] * 10
    ok = [r for r in results if r.status_code == 200]
    got_tickets = {r.json()["ticket"]["id"] for r in ok}
    assert len(got_tickets) == 10
    assert got_tickets == {t["id"] for t in tickets}
    runs = [r.json()["run"] for r in ok]
    assert len({run["id"] for run in runs}) == 10
    assert len({run["agent_id"] for run in runs}) == 10
    items = list_project_tickets(client, admin["headers"], proj, status="open")
    assert items == []
    items = list_project_tickets(client, admin["headers"], proj,
                                 status="in_progress")
    assert len(items) == 10


def test_ac_37_type_and_tier_filters(client, store, new_user, new_project,
                                     new_agent):
    """5.5 lines 162-168: the type and min_tier_at_least body filters pick
    the ticket they say they pick, on open tickets."""
    admin = new_user(role="admin")
    proj = new_project(key="AC37T")
    oth = new_project(key="AC37U")
    w = api_agent(client, admin, tier=4)
    # P: an older task (min_tier 1), then a bug (min_tier 1), then a task
    #    (min_tier 3); all open.  Second project: one older bug.
    p_tickets = build_tickets(store, proj, [
        ("medium", "task", 1, None, []),
        ("medium", "bug", 1, None, []),
        ("medium", "task", 3, None, []),
    ])
    oth_tickets = build_tickets(store, oth, [
        ("medium", "bug", 1, None, []),
    ])
    # (1) type: only P's bug matches
    r = claim_next(client, w, project_id=proj["id"], type="bug")
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["id"] == p_tickets[1]["id"]
    store_update(store, "tickets", p_tickets[1]["id"], status="blocked")
    # (2) min_tier_at_least: the min_tier 3 task, not the older min_tier 1
    #     task
    r = claim_next(client, w, project_id=proj["id"], min_tier_at_least=3)
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["id"] == p_tickets[2]["id"]
    # the older task of P and the other project's bug were never touched
    with store.transaction("system") as tx:
        assert tx.get("tickets", {"id": p_tickets[0]["id"]})["status"] == "open"
        assert tx.get("tickets", {"id": oth_tickets[0]["id"]})["status"] == "open"


# --- AC-38: the guards of POST /tickets/{id}/claim ----------------------------


def refused(client, headers, ticket, status, runs_count):
    """After a refusal the ticket is unchanged: status, claimant, runs."""
    g = get_ticket(client, headers, ticket)
    assert g["status"] == status
    assert g["claimant_run_id"] is None
    assert len(g["runs"]) == runs_count


def test_ac_38_forbidden(client, store, new_user, new_project, new_agent):
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC38A", grants={m["id"]: "member"})
    t = api_ticket(client, m, proj)
    v = api_agent(client, admin, role="verifier")
    rr = api_agent(client, admin, role="runner")
    owner = new_user(role="owner")
    # users never claim (D9); neither do a verifier or a runner
    for caller in (v, rr, m, owner):
        r = claim(client, caller, t)
        body = expect_error(r, 403, "forbidden")
        assert body["error"]["details"] is None
        refused(client, admin["headers"], t, "open", 0)
    # no token: 401
    r = client.post("/api/v1/tickets/{}/claim".format(t["id"]), json={})
    expect_error(r, 401, "unauthenticated")
    refused(client, admin["headers"], t, "open", 0)
    # unknown ref: 404
    w = new_agent()
    r = client.post("/api/v1/tickets/PRJ-99/claim", headers=w["headers"],
                    json={})
    expect_error(r, 404, "not_found")
    # a user with a none grant on the ticket's own project: 404 (D16).
    # The grant must be on this project: with no grant here the user's
    # global member role applies and the claim 403s on the worker check.
    none_user = new_user(role="member")
    with store.transaction("system") as tx:
        tx.insert("project_permissions", {
            "project_id": proj["id"],
            "user_id": none_user["id"],
            "role": "none",
        })
    r = claim(client, none_user, t)
    expect_error(r, 404, "not_found")
    # a body with an unknown field: 422
    r = client.post("/api/v1/tickets/{}/claim".format(t["id"]),
                    headers=w["headers"], json={"x": 1})
    body = expect_error(r, 422, "validation_failed")
    assert "x" in named_fields(body)
    refused(client, admin["headers"], t, "open", 0)
    # the control: a worker's claim is 201, keys ticket and run
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    body = r.json()
    assert list(body.keys()) == ["ticket", "run"]
    assert_ticket(body["ticket"])
    assert_run(body["run"])
    # the path takes the ref too
    g = get_ticket(client, admin["headers"], t)
    assert g["status"] == "in_progress"
    store_update(store, "tickets", t["id"], status="open",
                 claimant_run_id=None)


def test_ac_38_not_assignee(client, store, new_user, new_project, new_agent):
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC38B", grants={m["id"]: "member"})
    b = new_agent()
    a = new_agent()
    t = api_ticket(client, m, proj, assignee_agent_id=b["id"])
    r = claim(client, a, t)
    body = expect_error(r, 403, "not_assignee")
    assert body["error"]["details"] is None
    refused(client, admin["headers"], t, "open", 0)
    r = claim(client, b, t)
    assert r.status_code == 201, r.text
    assert r.json()["run"]["agent_id"] == b["id"]


def test_ac_38_tier_too_low(client, store, new_user, new_project, new_agent):
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC38C", grants={m["id"]: "member"})
    low = api_agent(client, admin, tier=2)
    equal = api_agent(client, admin, tier=3)
    t = api_ticket(client, m, proj, min_tier=3)
    r = claim(client, low, t)
    body = expect_error(r, 403, "tier_too_low")
    assert body["error"]["details"] == {"min_tier": 3, "agent_tier": 2}
    refused(client, admin["headers"], t, "open", 0)
    # equal tier passes
    r = claim(client, equal, t)
    assert r.status_code == 201, r.text
    assert r.json()["run"]["agent_id"] == equal["id"]
    assert r.json()["run"]["tier"] == 3


def test_ac_38_agent_inactive(client, store, new_user, new_project, new_agent):
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC38D", grants={m["id"]: "member"})
    off = api_agent(client, admin, is_active=False)
    t = api_ticket(client, m, proj)
    r = claim(client, off, t)
    body = expect_error(r, 409, "agent_inactive")
    assert body["error"]["details"] is None
    refused(client, admin["headers"], t, "open", 0)
    # control: an active worker claims
    w = new_agent()
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    assert r.json()["run"]["agent_id"] == w["id"]


def test_ac_38_project_not_active(client, store, new_user, new_project,
                                  new_agent):
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC38E", grants={m["id"]: "member"})
    t = api_ticket(client, m, proj)
    w = new_agent()
    # the control first: on an active project the claim is 201
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    control_run_id = r.json()["run"]["id"]
    store_update(store, "tickets", t["id"], status="open",
                 claimant_run_id=None)
    # paused: 409 with the status in details
    r = client.patch("/api/v1/projects/{}".format(proj["id"]),
                     headers=admin["headers"], json={"status": "paused"})
    assert r.status_code == 200, r.text
    r = claim(client, w, t)
    body = expect_error(r, 409, "project_not_active")
    assert body["error"]["details"] == {"status": "paused"}
    refused(client, admin["headers"], t, "open", 1)
    # a second project, archived
    proj2 = new_project(key="AC38E2", grants={m["id"]: "member"})
    t2 = api_ticket(client, m, proj2)
    r = client.patch("/api/v1/projects/{}".format(proj2["id"]),
                     headers=admin["headers"], json={"status": "archived"})
    assert r.status_code == 200, r.text
    r = claim(client, w, t2)
    body = expect_error(r, 409, "project_not_active")
    assert body["error"]["details"] == {"status": "archived"}
    refused(client, admin["headers"], t2, "open", 0)
    # back to active: 201 (the control run is released first: the
    # unique running-run index on the ticket would otherwise collide)
    r = client.patch("/api/v1/projects/{}".format(proj["id"]),
                     headers=admin["headers"], json={"status": "active"})
    assert r.status_code == 200, r.text
    store_update(store, "runs", control_run_id, state="released")
    r = claim(client, w, t)
    assert r.status_code == 201, r.text


def test_ac_38_ticket_not_open(client, store, new_user, new_project,
                               new_agent, new_ticket):
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC38F", grants={m["id"]: "member"})
    w = new_agent()
    # in_progress by a real claim, then back to open
    t0 = api_ticket(client, m, proj)
    r = claim(client, w, t0)
    assert r.status_code == 201, r.text
    store_update(store, "tickets", t0["id"], status="open",
                 claimant_run_id=None)
    # one ticket per remaining status, made through the store
    for i, status in enumerate(["in_progress", "in_review", "blocked",
                                "done", "needs_human", "cancelled"]):
        t = new_ticket(proj, status=status)
        r = claim(client, w, t)
        body = expect_error(r, 409, "ticket_not_open")
        assert body["error"]["details"] == {"status": status}
        refused(client, admin["headers"], t, status, 0)


def test_ac_38_dependencies_unmet(client, store, new_user, new_project,
                                  new_agent, new_ticket):
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC38G", grants={m["id"]: "member"})
    w = new_agent()
    dep_open = new_ticket(proj, status="open")
    dep_done = new_ticket(proj, status="done")
    t = api_ticket(client, m, proj)
    with store.transaction("system") as tx:
        tx.insert("ticket_dependencies",
                  {"ticket_id": t["id"],
                   "depends_on_ticket_id": dep_open["id"]})
        tx.insert("ticket_dependencies",
                  {"ticket_id": t["id"],
                   "depends_on_ticket_id": dep_done["id"]})
    # the open dependency keeps t unready: only it is reported
    r = claim(client, w, t)
    body = expect_error(r, 409, "dependencies_unmet")
    assert body["error"]["details"] == {"unmet": [dep_open["ref"]]}
    refused(client, admin["headers"], t, "open", 0)
    # two unmet: add a second open dependency, compare sorted
    dep_open2 = new_ticket(proj, status="open")
    with store.transaction("system") as tx:
        tx.insert("ticket_dependencies",
                  {"ticket_id": t["id"],
                   "depends_on_ticket_id": dep_open2["id"]})
    r = claim(client, w, t)
    body = expect_error(r, 409, "dependencies_unmet")
    assert sorted(body["error"]["details"]["unmet"]) == sorted(
        [dep_open["ref"], dep_open2["ref"]])
    refused(client, admin["headers"], t, "open", 0)
    # a dependency on a cancelled ticket: 409
    dep_cancelled = new_ticket(proj, status="cancelled")
    with store.transaction("system") as tx:
        tx.insert("ticket_dependencies",
                  {"ticket_id": t["id"],
                   "depends_on_ticket_id": dep_cancelled["id"]})
    r = claim(client, w, t)
    body = expect_error(r, 409, "dependencies_unmet")
    assert len(body["error"]["details"]["unmet"]) == 3
    # D20: when the dependencies are done, the claim succeeds
    for dep in (dep_open, dep_open2, dep_cancelled):
        store_update(store, "tickets", dep["id"], status="done")
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    assert r.json()["run"]["agent_id"] == w["id"]


def test_ac_38_earlier_guard_wins(client, store, new_user, new_project,
                                  new_agent, new_ticket):
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC38H", grants={m["id"]: "member"})
    b = new_agent()
    # (1) a verifier on a ticket assigned to another: forbidden
    v = api_agent(client, admin, role="verifier")
    t1 = api_ticket(client, m, proj, assignee_agent_id=b["id"])
    r = claim(client, v, t1)
    expect_error(r, 403, "forbidden")
    # (2) wrong assignee and tier too low: not_assignee
    low = api_agent(client, admin, tier=2)
    t2 = api_ticket(client, m, proj, min_tier=3, assignee_agent_id=b["id"])
    r = claim(client, low, t2)
    expect_error(r, 403, "not_assignee")
    # (3) tier too low and inactive: tier_too_low
    off = api_agent(client, admin, tier=2, is_active=False)
    t3 = api_ticket(client, m, proj, min_tier=3)
    r = claim(client, off, t3)
    expect_error(r, 403, "tier_too_low")
    # (4) inactive and paused project: agent_inactive
    proj_p = new_project(key="AC38H2", grants={m["id"]: "member"})
    r = client.patch("/api/v1/projects/{}".format(proj_p["id"]),
                     headers=admin["headers"], json={"status": "paused"})
    assert r.status_code == 200, r.text
    t4 = api_ticket(client, m, proj_p)
    r = claim(client, off, t4)
    expect_error(r, 409, "agent_inactive")
    # (5) paused project and blocked ticket: project_not_active
    w = new_agent()
    t5 = new_ticket(proj_p, status="blocked")
    r = claim(client, w, t5)
    expect_error(r, 409, "project_not_active")
    # (6) blocked ticket with an unmet dependency: ticket_not_open
    dep = new_ticket(proj, status="open")
    t6 = new_ticket(proj, status="blocked")
    with store.transaction("system") as tx:
        tx.insert("ticket_dependencies",
                  {"ticket_id": t6["id"],
                   "depends_on_ticket_id": dep["id"]})
    r = claim(client, w, t6)
    expect_error(r, 409, "ticket_not_open")


# --- AC-40: one ticket, one running run ---------------------------------------


def test_ac_40_second_claim_is_409(client, store, new_user, new_project,
                                   new_agent):
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC40A", grants={m["id"]: "member"})
    t = api_ticket(client, m, proj)
    a = new_agent()
    b = new_agent()
    r = claim(client, a, t)
    assert r.status_code == 201, r.text
    run_a = r.json()["run"]
    r = claim(client, b, t)
    body = expect_error(r, 409, "ticket_not_open")
    assert body["error"]["details"] == {"status": "in_progress"}
    # the claimant itself gets the same 409
    r = claim(client, a, t)
    body = expect_error(r, 409, "ticket_not_open")
    assert body["error"]["details"] == {"status": "in_progress"}
    g = get_ticket(client, admin["headers"], t)
    assert len(g["runs"]) == 1
    assert g["claimant_run_id"] == run_a["id"]
    ev = events_of(client, admin["headers"], t)
    claimed = [e for e in ev if e["kind"] == "claimed"]
    assert len(claimed) == 1
    assert claimed[0]["run_id"] == run_a["id"]
    assert_event(claimed[0])


def test_ac_40_five_way_race(client, store, new_user, new_project,
                             new_agent):
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC40B", grants={m["id"]: "member"})
    t = api_ticket(client, m, proj)
    callers = [new_agent() for _ in range(5)]
    barrier = threading.Barrier(5)
    results = []
    lock = threading.Lock()

    def one(agent):
        barrier.wait(timeout=10)
        r = claim(client, agent, t)
        with lock:
            results.append((agent, r))

    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(one, agent) for agent in callers]
        for f in futures:
            f.result(timeout=30)

    codes = sorted(r.status_code for agent, r in results)
    assert codes == [201, 409, 409, 409, 409]
    winner_agent = None
    for agent, r in results:
        if r.status_code == 201:
            winner_agent = agent
        else:
            body = expect_error(r, 409, "ticket_not_open")
            assert body["error"]["details"] == {"status": "in_progress"}
    g = get_ticket(client, admin["headers"], t)
    assert len(g["runs"]) == 1
    assert g["runs"][0]["agent_id"] == winner_agent["id"]


def test_ac_40_db_refuses_second_running_run(client, store, new_user,
                                             new_project, new_agent):
    from clockwork.store import UniqueViolation
    from tests.store.conftest import make_run

    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC40C", grants={m["id"]: "member"})
    t = api_ticket(client, m, proj)
    w = new_agent()
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    with pytest.raises(UniqueViolation):
        with store.transaction("system") as tx:
            ticket = tx.get("tickets", {"id": t["id"]})
            agent = tx.get("agents", {"id": w["id"]})
            endpoint = tx.get("model_endpoints", {"id": agent["endpoint_id"]})
            make_run(tx, ticket, agent, endpoint)
    g = get_ticket(client, admin["headers"], t)
    assert len(g["runs"]) == 1
    assert g["runs"][0]["id"] == run_id


# --- Job A2 frame: usage objects and run helpers -----------------------------

# spec/08-cost.md lines 15-25, the 8.1 usage object, character for character.
USAGE_81 = """
{
  "model_requested": "openrouter/auto",
  "model_used": "vendor/model-x",
  "parameters": { "temperature": 0.8, "top_k": 40, "min_p": 0.05 },
  "tokens": { "input": 12500, "output": 3200, "cache_read": 8000 },
  "latency_ms": 184000,
  "inference_time_s": null,
  "rounds": 4,
  "cost_reported_usd": 0.01145,
  "generation_ids": ["gen-aaa", "gen-bbb", "gen-ccc", "gen-ddd"]
}
"""

# spec/03-data-model.md line 560: hash of the canonical form of 8.1's parameters.
PARAM_HASH_81 = "82a5dce1fef60147f31a02b68cc41bafe325eb5d31cccbca4ccbcdf80bb16674"

# spec/08-cost.md 8.4: a local usage report.
LOCAL_USAGE = {"tokens": {"input": 12500, "output": 3200},
               "inference_time_s": 90}

# spec/03-data-model.md 3.10, 3.11: the column names in table order.
GEN_KEYS = ["id", "run_id", "provider_generation_id", "state", "attempts",
            "next_attempt_at", "model", "cost_usd", "tokens_input",
            "tokens_output", "tokens_cache_read", "error", "verified_at",
            "created_by", "created_at", "updated_by", "updated_at"]
CHECK_KEYS = ["id", "run_id", "exit_code", "passed", "output_tail",
              "created_by", "created_at", "updated_by", "updated_at"]
VERDICT_KEYS = ["id", "run_id", "passed", "score", "notes",
                "created_by", "created_at", "updated_by", "updated_at"]


def openrouter_worker(client, admin):
    """A worker on an openrouter cloud endpoint with the 8.3 price row."""
    w = api_agent(client, admin, provider_api="openrouter")
    r = client.put("/api/v1/endpoints/{}/prices".format(w["endpoint_id"]),
                   headers=admin["headers"],
                   json={"model": "vendor/model-x", "input_per_mtok": 0.50,
                         "output_per_mtok": 1.50, "cache_read_per_mtok": 0.05})
    assert r.status_code == 200, r.text
    return w


def get_run(client, headers, run_id):
    r = client.get("/api/v1/runs/{}".format(run_id), headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert list(body.keys())[:-1] == RUN_KEYS
    assert list(body.keys())[-1] == "generations"
    return body


def run_action(client, caller, run_id, action, body):
    return client.post("/api/v1/runs/{}/{}".format(run_id, action),
                       headers=caller["headers"], json=body)


def assert_generation(obj):
    assert list(obj.keys()) == GEN_KEYS
    return obj


def assert_check_result(obj):
    assert list(obj.keys()) == CHECK_KEYS
    return obj


def assert_verdict(obj):
    assert list(obj.keys()) == VERDICT_KEYS
    return obj


# --- AC-39: what a claim creates ----------------------------------------------


def test_ac_39_claim_copies_and_ticket(client, store, new_user, new_project):
    """4.8 step 1-3, 3.9, 15 AC-39: the run copies the agent and the ticket."""
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC39A", grants={m["id"]: "member"})
    w = api_agent(client, admin, tier=3,
                  parameters={"temperature": 0.8, "top_k": 40, "min_p": 0.05})
    t = api_ticket(client, m, proj, acceptance_criteria="AC one",
                   machine_check_command="pytest -q", requires_verdict=True)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    body = r.json()
    assert list(body.keys()) == ["ticket", "run"]
    ticket = assert_ticket(body["ticket"])
    run = assert_run(body["run"])
    assert run["id"] is not None
    assert run["state"] == "running"
    assert run["ticket_id"] == t["id"]
    assert run["agent_id"] == w["id"]
    assert run["endpoint_id"] == w["endpoint_id"]
    assert run["tier"] == 3
    assert run["acceptance_criteria"] == "AC one"
    assert run["machine_check_command"] == "pytest -q"
    assert run["requires_verdict"] is True
    assert run["last_heartbeat_at"] == ts(FIXED)
    assert run["started_at"] == ts(FIXED)
    assert run["model_requested"] == "vendor/model-x"
    assert run["model_used"] == "vendor/model-x"
    assert run["parameters"] == w["parameters"]
    assert run["parameters_hash"] == w["parameters_hash"]
    assert run["verification_state"] == "not_applicable"
    for key in ("result", "model_used_reported", "finished_at", "error",
                "success_claimed", "result_summary", "release_reason",
                "cost_reported_usd", "cost_computed_usd", "latency_ms",
                "rounds", "check_result", "verdict"):
        assert run[key] is None
    assert run["tokens_input"] == 0
    assert run["tokens_output"] == 0
    assert run["tokens_cache_read"] == 0
    assert run["cost_usd"] == pytest.approx(0.0, abs=1e-8)
    assert run["mismatch"] is False
    assert run["mismatch_reasons"] == []
    assert run["artifacts"] == []
    assert run["ticket_ref"] == t["ref"]
    assert run["agent_name"] == w["name"]
    assert run["created_by"] == w["ref"]
    assert ticket["status"] == "in_progress"
    assert ticket["claimant_run_id"] == run["id"]
    assert ticket["started_at"] == ts(FIXED)
    got = get_run(client, admin["headers"], run["id"])
    assert got["id"] == run["id"]
    assert got["state"] == "running"
    assert got["acceptance_criteria"] == "AC one"
    assert got["started_at"] == ts(FIXED)
    assert got["generations"] == []


def test_ac_39_openrouter_run_is_pending(client, store, new_user,
                                         new_project):
    """4.8 step 1: an openrouter endpoint starts the run pending."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC39B", grants={m["id"]: "member"})
    w = openrouter_worker(client, admin)
    t = api_ticket(client, m, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run = assert_run(r.json()["run"])
    assert run["verification_state"] == "pending"


def test_ac_39_copies_do_not_follow_edits(client, store, new_user,
                                          new_project):
    """3.9: later edits of the ticket and the agent do not change the run."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC39C", grants={m["id"]: "member"})
    w = api_agent(client, admin, tier=3,
                  parameters={"temperature": 0.8, "top_k": 40, "min_p": 0.05})
    t = api_ticket(client, m, proj, acceptance_criteria="AC one",
                   machine_check_command="pytest -q", requires_verdict=True)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run = r.json()["run"]
    old_hash = run["parameters_hash"]
    r = client.patch("/api/v1/tickets/{}".format(t["id"]),
                     headers=m["headers"],
                     json={"acceptance_criteria": "AC two",
                           "machine_check_command": None,
                           "requires_verdict": False})
    assert r.status_code == 200, r.text
    r = client.patch("/api/v1/agents/{}".format(w["id"]),
                     headers=admin["headers"],
                     json={"tier": 4, "model": "other/model",
                           "parameters": {}})
    assert r.status_code == 200, r.text
    got = get_run(client, admin["headers"], run["id"])
    assert got["acceptance_criteria"] == "AC one"
    assert got["machine_check_command"] == "pytest -q"
    assert got["requires_verdict"] is True
    assert got["tier"] == 3
    assert got["model_requested"] == "vendor/model-x"
    assert got["parameters_hash"] == old_hash


def test_ac_39_ticket_started_at_first_claim_only(client, store, new_user,
                                                  new_project, new_agent):
    """4.8 step 2: the ticket's started_at is set by the first claim only."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC39D", grants={m["id"]: "member"})
    oth = new_project(key="AC39O", grants={m["id"]: "member"})
    w = new_agent()
    t = api_ticket(client, m, proj)
    other = api_ticket(client, m, oth)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run1 = r.json()["run"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = run_action(client, w, run1["id"], "release", {})
    assert r.status_code == 200, r.text
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run2 = r.json()["run"]
    assert run2["id"] != run1["id"]
    assert run2["started_at"] == ts(FIXED + timedelta(hours=2))
    g = get_ticket(client, admin["headers"], t)
    assert g["started_at"] == ts(FIXED)
    assert len(g["runs"]) == 2
    assert g["runs"][0]["id"] == run1["id"]
    assert g["runs"][1]["id"] == run2["id"]
    assert "generations" not in g["runs"][0]
    assert "generations" not in g["runs"][1]
    assert assert_run(g["runs"][0])["state"] == "released"
    assert assert_run(g["runs"][1])["state"] == "running"
    # a run of another ticket is in neither list
    r = claim(client, w, other)
    assert r.status_code == 201, r.text
    other_run = r.json()["run"]["id"]
    g = get_ticket(client, admin["headers"], t)
    assert other_run not in {x["id"] for x in g["runs"]}


# --- AC-41: heartbeat ---------------------------------------------------------


def test_ac_41_heartbeat_ok(client, store, new_user, new_project):
    """5.5 line 149: a heartbeat on a running run returns ok and moves last_heartbeat_at."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC41A", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = api_ticket(client, m, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    events_before = [e["seq"] for e in events_of(client, admin["headers"], t)]
    clock.set_for_tests(FIXED + timedelta(seconds=45))
    r = run_action(client, w, run_id, "heartbeat", {})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True}
    got = get_run(client, admin["headers"], run_id)
    assert got["last_heartbeat_at"] == ts(FIXED + timedelta(seconds=45))
    assert got["state"] == "running"
    assert got["started_at"] == ts(FIXED)
    events_after = events_of(client, admin["headers"], t)
    assert [e["seq"] for e in events_after] == events_before


def test_ac_41_heartbeat_with_usage(client, store, new_user, new_project):
    """5.5 line 149, 8.4: heartbeat with usage merges tokens and costs."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC41B", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = api_ticket(client, m, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "heartbeat", {"usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text
    got = get_run(client, admin["headers"], run_id)
    assert got["tokens_input"] == 12500
    assert got["tokens_output"] == 3200
    assert got["inference_time_s"] == 90
    assert got["cost_computed_usd"] == pytest.approx(0.00875, abs=1e-8)
    assert got["throughput_tps"] == pytest.approx(174.4444, abs=1e-4)
    assert got["shadow_cost_per_mtok"] == pytest.approx(0.55732484, abs=1e-8)
    assert got["cost_usd"] == pytest.approx(0.00875, abs=1e-8)
    assert got["state"] == "running"
    # null usage member is a no-op
    r = run_action(client, w, run_id, "heartbeat", {"usage": None})
    assert r.status_code == 200, r.text
    got = get_run(client, admin["headers"], run_id)
    assert got["tokens_input"] == 12500
    assert got["tokens_output"] == 3200
    assert got["cost_computed_usd"] == pytest.approx(0.00875, abs=1e-8)


def test_ac_41_late_heartbeat_ok(client, store, new_user, new_project):
    """D22: a heartbeat 10 minutes late is still accepted (sweeper is WP-10)."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC41C", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = api_ticket(client, m, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(minutes=10))
    r = run_action(client, w, run_id, "heartbeat", {})
    assert r.status_code == 200, r.text
    got = get_run(client, admin["headers"], run_id)
    assert got["last_heartbeat_at"] == ts(FIXED + timedelta(minutes=10))


def test_ac_41_who(client, store, new_user, new_project):
    """5.5 line 149, 11-auth 147-169: only the run's agent may heartbeat."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    owner = new_user(role="owner")
    proj = new_project(key="AC41D", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    other_w = api_agent(client, admin)
    verifier = api_agent(client, admin, role="verifier")
    t = api_ticket(client, m, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(seconds=45))
    # other worker, verifier, member, owner: 403
    for caller in (other_w, verifier, m, owner):
        r = run_action(client, caller, run_id, "heartbeat", {})
        expect_error(r, 403, "forbidden")
    # none grant: 404 (D16: a hidden resource is never 403; the grant is on
    # the run's own project, as in test_ac_45_usage_who)
    none_user = new_user(role="member")
    with store.transaction("system") as tx:
        tx.insert("project_permissions",
                  {"project_id": proj["id"], "user_id": none_user["id"],
                   "role": "none"})
    r = run_action(client, none_user, run_id, "heartbeat", {})
    expect_error(r, 404, "not_found")
    # unknown run id: 404
    r = run_action(client, w, "00000000-0000-0000-0000-000000000000", "heartbeat", {})
    expect_error(r, 404, "not_found")
    # no token: 401
    r = client.post("/api/v1/runs/{}/heartbeat".format(run_id), json={})
    expect_error(r, 401, "unauthenticated")
    # last_heartbeat_at unchanged
    got = get_run(client, admin["headers"], run_id)
    assert got["last_heartbeat_at"] == ts(FIXED)
    # control: the run's own agent
    r = run_action(client, w, run_id, "heartbeat", {})
    assert r.status_code == 200, r.text


def test_ac_41_on_released_run(client, store, new_user, new_project):
    """5.5: heartbeat on a released run is 409 run_not_running."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC41E", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = api_ticket(client, m, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "release", {})
    assert r.status_code == 200, r.text
    r = run_action(client, w, run_id, "heartbeat", {"usage": LOCAL_USAGE})
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "released"}
    got = get_run(client, admin["headers"], run_id)
    assert got["tokens_input"] == 0
    assert got["last_heartbeat_at"] == ts(FIXED)


def test_ac_41_validation(client, store, new_user, new_project):
    """5.5: heartbeat body validation: unknown fields and usage shape."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC41F", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = api_ticket(client, m, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "heartbeat", {"usage": {"bogus": 1}})
    body = expect_error(r, 422, "validation_failed")
    assert "usage.bogus" in named_fields(body)
    r = run_action(client, w, run_id, "heartbeat", {"extra": 1})
    body = expect_error(r, 422, "validation_failed")
    assert "extra" in named_fields(body)


# --- AC-42: release -----------------------------------------------------------


def test_ac_42_release_with_reason_and_usage(client, store, new_user,
                                             new_project, new_ticket):
    """5.5 line 155: release by the run's agent with reason and usage."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC42A", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = new_ticket(proj, attempt_count=2, timeout_count=1)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = run_action(client, w, run_id, "release",
                   {"reason": "provider outage", "usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text
    body = r.json()
    assert list(body.keys()) == ["ticket", "run"]
    ticket = assert_ticket(body["ticket"])
    run = assert_run(body["run"])
    assert ticket["status"] == "open"
    assert ticket["claimant_run_id"] is None
    assert ticket["attempt_count"] == 2
    assert ticket["timeout_count"] == 1
    assert run["state"] == "released"
    assert run["release_reason"] == "provider outage"
    assert run["finished_at"] == ts(FIXED + timedelta(hours=1))
    assert run["result"] is None
    assert run["success_claimed"] is None
    assert run["tokens_input"] == 12500
    assert run["cost_usd"] == pytest.approx(0.00875, abs=1e-8)
    events = events_of(client, admin["headers"], t)
    kinds = [e["kind"] for e in events]
    assert kinds == ["claimed", "released"]
    last = events[-1]
    assert last["run_id"] == run_id
    assert last["created_by"] == w["ref"]
    assert last["detail"] == {"reason": "provider outage",
                              "status_from": "in_progress",
                              "status_to": "open"}
    # re-claim: 201
    r = claim(client, w, t)
    assert r.status_code == 201, r.text


def test_ac_42_release_no_reason(client, store, new_user, new_project,
                                 new_ticket):
    """5.5: release with no reason: release_reason null, event detail.reason None."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC42B", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "release", {})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert run["release_reason"] is None
    events = events_of(client, admin["headers"], t)
    released_ev = [e for e in events if e["kind"] == "released"][-1]
    assert released_ev["detail"]["reason"] is None


def test_ac_42_member_releases_others_run(client, store, new_user,
                                          new_project, new_ticket):
    """5.5 line 155: a project member can release another agent's run."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC42C", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    other_w = api_agent(client, admin)
    verifier = api_agent(client, admin, role="verifier")
    viewer = new_user(role="member")
    new_project(key="AC42C2", grants={viewer["id"]: "none"})
    none_user = new_user(role="member")
    new_project(key="AC42C3", grants={none_user["id"]: "none"})
    t = new_ticket(proj)
    # D16: viewer and none_user need grants on the run's project; the none
    # grant hides the project (404), the viewer grant keeps it visible (403).
    with store.transaction("system") as tx:
        tx.insert("project_permissions",
                  {"project_id": proj["id"], "user_id": viewer["id"],
                   "role": "viewer"})
        tx.insert("project_permissions",
                  {"project_id": proj["id"], "user_id": none_user["id"],
                   "role": "none"})
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    # before M releases: other worker 403, verifier 403, none 404, viewer 403
    for caller in (other_w, verifier):
        r = run_action(client, caller, run_id, "release", {})
        expect_error(r, 403, "forbidden")
        got = get_run(client, admin["headers"], run_id)
        assert got["state"] == "running"
    r = run_action(client, none_user, run_id, "release", {})
    expect_error(r, 404, "not_found")
    r = run_action(client, viewer, run_id, "release", {})
    expect_error(r, 403, "forbidden")
    got = get_run(client, admin["headers"], run_id)
    assert got["state"] == "running"
    # M releases: 200
    r = run_action(client, m, run_id, "release", {})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert run["updated_by"] == m["ref"]
    events = events_of(client, admin["headers"], t)
    released_ev = [e for e in events if e["kind"] == "released"][-1]
    assert released_ev["created_by"] == m["ref"]


def test_ac_42_release_twice(client, store, new_user, new_project, new_ticket):
    """5.5: a second release is 409 run_not_running."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC42D", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "release", {})
    assert r.status_code == 200, r.text
    r = run_action(client, w, run_id, "release", {})
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "released"}
    events = events_of(client, admin["headers"], t)
    released_events = [e for e in events if e["kind"] == "released"]
    assert len(released_events) == 1


def test_ac_42_openrouter_no_gen_ids(client, store, new_user, new_project,
                                     new_ticket):
    """8.5, 4.3: an openrouter run released with no generation ids is failed."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC42E", grants={m["id"]: "member"})
    w = openrouter_worker(client, admin)
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "release", {})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert run["verification_state"] == "failed"
    assert run["verification_error"] == "no generation ids reported"
    events = events_of(client, admin["headers"], t)
    kinds = [e["kind"] for e in events]
    assert kinds == ["claimed", "cost_verified", "released"]
    cv = [e for e in events if e["kind"] == "cost_verified"][-1]
    assert cv["run_id"] == run_id
    assert cv["detail"] == {"verification_state": "failed",
                            "mismatch": False,
                            "mismatch_reasons": []}


def test_ac_42_openrouter_with_gen_ids(client, store, new_user, new_project,
                                       new_ticket):
    """8.5, 4.3: an openrouter run released with USAGE_81 goes pending."""
    import json as _json
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC42F", grants={m["id"]: "member"})
    w = openrouter_worker(client, admin)
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    usage = _json.loads(USAGE_81)
    r = run_action(client, w, run_id, "release", {"usage": usage})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert run["verification_state"] == "pending"
    assert run["cost_reported_usd"] == pytest.approx(0.01145, abs=1e-8)
    assert run["cost_computed_usd"] == pytest.approx(0.01145, abs=1e-8)
    assert run["model_used_reported"] == "vendor/model-x"
    assert run["model_used"] == "vendor/model-x"
    assert run["parameters_hash"] == PARAM_HASH_81
    got = get_run(client, admin["headers"], run_id)
    assert len(got["generations"]) == 4
    for g in got["generations"]:
        assert_generation(g)
    assert got["state"] == "released"
    assert got["verification_state"] == "pending"
    gen_ids = [g["provider_generation_id"] for g in got["generations"]]
    assert gen_ids == ["gen-aaa", "gen-bbb", "gen-ccc", "gen-ddd"]
    events = events_of(client, admin["headers"], t)
    kinds = [e["kind"] for e in events]
    assert kinds == ["claimed", "released"]


def test_ac_42_release_validation(client, store, new_user, new_project,
                                  new_ticket):
    """5.5: release body validation: reason too long, unknown field."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC42G", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "release",
                   {"reason": "x" * 4001})
    body = expect_error(r, 422, "validation_failed")
    assert "reason" in named_fields(body)
    r = run_action(client, w, run_id, "release", {"bogus": 1})
    body = expect_error(r, 422, "validation_failed")
    assert "bogus" in named_fields(body)
    got = get_run(client, admin["headers"], run_id)
    assert got["state"] == "running"


# --- AC-45: POST /runs/{id}/usage ---------------------------------------------


def test_ac_45_usage_after_release(client, store, new_user, new_project,
                                   new_ticket):
    """5.5 line 161: usage after the run has ended."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC45A", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "release", {})
    assert r.status_code == 200, r.text
    events_before = [e["seq"] for e in events_of(client, admin["headers"], t)]
    r = run_action(client, w, run_id, "usage", {"usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text
    run = assert_run(r.json())
    assert run["state"] == "released"
    assert run["tokens_input"] == 12500
    assert run["cost_computed_usd"] == pytest.approx(0.00875, abs=1e-8)
    assert run["throughput_tps"] == pytest.approx(174.4444, abs=1e-4)
    assert run["shadow_cost_per_mtok"] == pytest.approx(0.55732484, abs=1e-8)
    assert run["cost_usd"] == pytest.approx(0.00875, abs=1e-8)
    got = get_run(client, admin["headers"], run_id)
    assert got["tokens_input"] == 12500
    assert got["cost_usd"] == pytest.approx(0.00875, abs=1e-8)
    # ticket still open
    g = get_ticket(client, admin["headers"], t)
    assert g["status"] == "open"
    # no new event
    events_after = events_of(client, admin["headers"], t)
    assert [e["seq"] for e in events_after] == events_before


def test_ac_45_rerollup_on_failed_run(client, store, new_user, new_project,
                                      new_ticket):
    """8.5: the roll-up runs again when usage arrives for a failed run."""
    import json as _json
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC45B", grants={m["id"]: "member"})
    w = openrouter_worker(client, admin)
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "release", {})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert run["verification_state"] == "failed"
    events_before = events_of(client, admin["headers"], t)
    usage = _json.loads(USAGE_81)
    r = run_action(client, w, run_id, "usage", {"usage": usage})
    assert r.status_code == 200, r.text
    run = assert_run(r.json())
    assert run["verification_state"] == "pending"
    assert run["verification_error"] is None
    assert run["cost_usd"] == pytest.approx(0.01145, abs=1e-8)
    got = get_run(client, admin["headers"], run_id)
    assert len(got["generations"]) == 4
    # still four events
    events_after = events_of(client, admin["headers"], t)
    assert len(events_after) == len(events_before)


def test_ac_45_usage_on_running_run(client, store, new_user, new_project,
                                    new_ticket):
    """5.5, 8.4: usage on a running run; totals replace."""
    import json as _json
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC45C", grants={m["id"]: "member"})
    w = openrouter_worker(client, admin)
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    usage = _json.loads(USAGE_81)
    r = run_action(client, w, run_id, "usage", {"usage": usage})
    assert r.status_code == 200, r.text
    run = assert_run(r.json())
    assert run["state"] == "running"
    assert run["verification_state"] == "pending"
    assert run["rounds"] == 4
    # totals replace
    r = run_action(client, w, run_id, "usage",
                   {"usage": {"tokens": {"output": 4000}, "rounds": 5}})
    assert r.status_code == 200, r.text
    run = assert_run(r.json())
    assert run["tokens_output"] == 4000
    assert run["rounds"] == 5
    assert run["tokens_input"] == 12500
    got = get_run(client, admin["headers"], run_id)
    assert len(got["generations"]) == 4
    assert run["cost_computed_usd"] == pytest.approx(0.01265, abs=1e-8)
    # null member counts as absent
    r = run_action(client, w, run_id, "usage",
                   {"usage": {"rounds": None, "tokens": {"input": None}}})
    assert r.status_code == 200, r.text
    run = assert_run(r.json())
    assert run["rounds"] == 5
    assert run["tokens_input"] == 12500


def test_ac_45_usage_who(client, store, new_user, new_project, new_ticket):
    """5.5, 11-auth: only the run's agent may post usage."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    owner = new_user(role="owner")
    proj = new_project(key="AC45D", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    other_w = api_agent(client, admin)
    verifier = api_agent(client, admin, role="verifier")
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    for caller in (other_w, verifier, m, owner):
        r = run_action(client, caller, run_id, "usage",
                       {"usage": LOCAL_USAGE})
        expect_error(r, 403, "forbidden")
    none_user = new_user(role="member")
    # D16: the none grant must be on the run's project to hide it (404).
    with store.transaction("system") as tx:
        tx.insert("project_permissions",
                  {"project_id": proj["id"], "user_id": none_user["id"],
                   "role": "none"})
    r = run_action(client, none_user, run_id, "usage",
                   {"usage": LOCAL_USAGE})
    expect_error(r, 404, "not_found")
    r = run_action(client, w, "00000000-0000-0000-0000-000000000000",
                   "usage", {"usage": LOCAL_USAGE})
    expect_error(r, 404, "not_found")
    got = get_run(client, admin["headers"], run_id)
    assert got["tokens_input"] == 0
    # control: the run's own agent
    r = run_action(client, w, run_id, "usage", {"usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text


def test_ac_45_usage_validation(client, store, new_user, new_project,
                                new_ticket):
    """5.5, 8.4: usage body validation."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC45E", grants={m["id"]: "member"})
    w = openrouter_worker(client, admin)
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    # no usage member
    r = run_action(client, w, run_id, "usage", {})
    body = expect_error(r, 422, "validation_failed")
    assert "usage" in named_fields(body)
    # bogus field in usage
    r = run_action(client, w, run_id, "usage",
                   {"usage": {"bogus": 1}})
    body = expect_error(r, 422, "validation_failed")
    # tokens.total
    r = run_action(client, w, run_id, "usage",
                   {"usage": {"tokens": {"total": 1}}})
    body = expect_error(r, 422, "validation_failed")
    # 501 generation_ids
    import json as _json
    usage = _json.loads(USAGE_81)
    usage["generation_ids"] = usage["generation_ids"] + ["x"] * 500
    r = run_action(client, w, run_id, "usage", {"usage": usage})
    body = expect_error(r, 422, "validation_failed")
    assert "usage.generation_ids" in named_fields(body)
    # negative values
    for bad in ({"tokens": {"input": -1}}, {"latency_ms": -1},
                {"rounds": -1}, {"cost_reported_usd": -0.5},
                {"inference_time_s": -1}):
        r = run_action(client, w, run_id, "usage", {"usage": bad})
        expect_error(r, 422, "validation_failed")
    # still no generation, tokens_input 0
    got = get_run(client, admin["headers"], run_id)
    assert len(got["generations"]) == 0
    assert got["tokens_input"] == 0
    # exactly 500 generation_ids: ok
    usage = _json.loads(USAGE_81)
    usage["generation_ids"] = ["g-{:04d}".format(i) for i in range(500)]
    r = run_action(client, w, run_id, "usage", {"usage": usage})
    assert r.status_code == 200, r.text
    got = get_run(client, admin["headers"], run_id)
    assert len(got["generations"]) == 500


# --- 5.5: GET /runs and GET /runs/{id} ----------------------------------------

# A shared setup for the s55 list tests: two projects, two workers, four runs.
# R1: W1 on PRJ-1, released.  R2: W1 on PRJ-1 again, running.
# R3: W2 on PRJ-2, running.   R4: W2 on OTH-1, released with {} (failed).


def _setup_s55(client, store, new_user, new_project, new_ticket):
    admin = new_user(role="admin")
    m = new_user(role="member")
    prj = new_project(key="PRJ", grants={m["id"]: "member"})
    oth = new_project(key="OTH", grants={m["id"]: "member"})
    w1 = api_agent(client, admin)
    w2 = openrouter_worker(client, admin)
    t1 = new_ticket(prj)
    t2 = new_ticket(prj)
    t3 = new_ticket(prj)
    t4 = new_ticket(oth)
    # R1: W1 on PRJ-1, released
    r = claim(client, w1, t1)
    assert r.status_code == 201, r.text
    r1 = r.json()["run"]["id"]
    r = run_action(client, w1, r1, "release", {})
    assert r.status_code == 200, r.text
    # R2: W1 on PRJ-1 again, running
    r = claim(client, w1, t1)
    assert r.status_code == 201, r.text
    r2 = r.json()["run"]["id"]
    # R3: W2 on PRJ-1, running
    r = claim(client, w2, t2)
    assert r.status_code == 201, r.text
    r3 = r.json()["run"]["id"]
    # R4: W2 on OTH-1, released with {} (failed)
    r = claim(client, w2, t4)
    assert r.status_code == 201, r.text
    r4 = r.json()["run"]["id"]
    r = run_action(client, w2, r4, "release", {})
    assert r.status_code == 200, r.text
    return {"admin": admin, "m": m, "prj": prj, "oth": oth,
            "w1": w1, "w2": w2,
            "t1": t1, "t2": t2, "t3": t3, "t4": t4,
            "r1": r1, "r2": r2, "r3": r3, "r4": r4}


def _list_runs(client, headers, **params):
    r = client.get("/api/v1/runs", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_s55_get_run_detail(client, store, new_user, new_project, new_ticket):
    """5.5 line 151: GET /runs/{id} returns RUN_KEYS plus generations last."""
    from clockwork import ids
    s = _setup_s55(client, store, new_user, new_project, new_ticket)
    admin = s["admin"]
    run_id = s["r1"]
    # basic: RUN_KEYS + generations last
    got = get_run(client, admin["headers"], run_id)
    assert list(got.keys())[-1] == "generations"
    assert list(got.keys())[:-1] == RUN_KEYS
    # insert check_results and verdicts rows
    with store.transaction("system") as tx:
        check_row = {"id": ids.new_id(), "run_id": run_id,
                     "exit_code": 0, "passed": True}
        tx.insert("check_results", check_row)
        verdict_row = {"id": ids.new_id(), "run_id": run_id,
                       "passed": True, "score": 90}
        tx.insert("verdicts", verdict_row)
    got = get_run(client, admin["headers"], run_id)
    cr = assert_check_result(got["check_result"])
    assert cr["run_id"] == run_id
    assert cr["created_at"].endswith("Z")
    v = assert_verdict(got["verdict"])
    assert v["run_id"] == run_id
    assert v["created_at"].endswith("Z")
    # who: a project viewer gets 200
    viewer = new_user(role="member")
    new_project(key="S55A1", grants={viewer["id"]: "viewer"})
    r = client.get("/api/v1/runs/{}".format(run_id),
                   headers=viewer["headers"])
    assert r.status_code == 200, r.text
    # any agent gets 200
    r = client.get("/api/v1/runs/{}".format(run_id),
                   headers=s["w1"]["headers"])
    assert r.status_code == 200, r.text
    # none grant: 404 (D16: the grant must be on the run's project)
    none_user = new_user(role="member")
    with store.transaction("system") as tx:
        tx.insert("project_permissions",
                  {"project_id": s["prj"]["id"], "user_id": none_user["id"],
                   "role": "none"})
    r = client.get("/api/v1/runs/{}".format(run_id),
                   headers=none_user["headers"])
    expect_error(r, 404, "not_found")
    # unknown id: 404 (control first)
    r = client.get("/api/v1/runs/00000000-0000-0000-0000-000000000000",
                   headers=admin["headers"])
    expect_error(r, 404, "not_found")
    # no token: 401
    r = client.get("/api/v1/runs/{}".format(run_id))
    expect_error(r, 401, "unauthenticated")


def test_s55_list_filters(client, store, new_user, new_project, new_ticket):
    """5.5 line 150: GET /runs filters, asked by A."""
    s = _setup_s55(client, store, new_user, new_project, new_ticket)
    admin = s["admin"]
    h = admin["headers"]
    r1, r2, r3, r4 = s["r1"], s["r2"], s["r3"], s["r4"]
    all_ids = {r1, r2, r3, r4}
    # no filter: all four
    body = _list_runs(client, h)
    assert {x["id"] for x in body["items"]} == all_ids
    # ticket_id by id and by ref
    body = _list_runs(client, h, ticket_id=s["t1"]["id"])
    assert {x["id"] for x in body["items"]} == {r1, r2}
    body = _list_runs(client, h, ticket_id=s["t1"]["ref"])
    assert {x["id"] for x in body["items"]} == {r1, r2}
    # project_id by id and by key
    body = _list_runs(client, h, project_id=s["prj"]["id"])
    assert {x["id"] for x in body["items"]} == {r1, r2, r3}
    body = _list_runs(client, h, project_id=s["prj"]["key"])
    assert {x["id"] for x in body["items"]} == {r1, r2, r3}
    # agent_id
    body = _list_runs(client, h, agent_id=s["w1"]["id"])
    assert {x["id"] for x in body["items"]} == {r1, r2}
    # state
    body = _list_runs(client, h, state="running")
    assert {x["id"] for x in body["items"]} == {r2, r3}
    body = _list_runs(client, h, state="released")
    assert {x["id"] for x in body["items"]} == {r1, r4}
    # verification_state
    body = _list_runs(client, h, verification_state="failed")
    assert {x["id"] for x in body["items"]} == {r4}
    body = _list_runs(client, h, verification_state="pending")
    assert {x["id"] for x in body["items"]} == {r3}
    body = _list_runs(client, h, verification_state="not_applicable")
    assert {x["id"] for x in body["items"]} == {r1, r2}
    # mismatch
    store_update(store, "runs", r3, mismatch=True)
    body = _list_runs(client, h, mismatch="true")
    assert {x["id"] for x in body["items"]} == {r3}
    body = _list_runs(client, h, mismatch="false")
    assert {x["id"] for x in body["items"]} == {r1, r2, r4}
    # ticket_id=PRJ-99: 200, no item (a hidden ticket in a project A cannot see)
    hidden_proj = new_project(key="HIDDEN")
    t99 = new_ticket(hidden_proj)
    assert t99["ref"] == "HIDDEN-001"
    body = _list_runs(client, h, ticket_id="HIDDEN-001")
    assert body["items"] == []
    # project_id=NOPE: 200, no item
    body = _list_runs(client, h, project_id="NOPE")
    assert body["items"] == []
    # project_id=OTH: R4 only
    body = _list_runs(client, h, project_id=s["oth"]["key"])
    assert {x["id"] for x in body["items"]} == {r4}
    # combined: agent_id=W2 & project_id=PRJ: R3 only
    body = _list_runs(client, h, agent_id=s["w2"]["id"],
                      project_id=s["prj"]["key"])
    assert {x["id"] for x in body["items"]} == {r3}


def test_s55_agent_id_me(client, store, new_user, new_project, new_ticket):
    """12.1 line 31: agent_id=me returns the calling agent's runs."""
    s = _setup_s55(client, store, new_user, new_project, new_ticket)
    # W1 with state=running: exactly R2
    body = _list_runs(client, s["w1"]["headers"], agent_id="me",
                      state="running")
    assert {x["id"] for x in body["items"]} == {s["r2"]}
    # W2: R3, R4
    body = _list_runs(client, s["w2"]["headers"], agent_id="me")
    assert {x["id"] for x in body["items"]} == {s["r3"], s["r4"]}
    # A (a user): 200, no item
    body = _list_runs(client, s["admin"]["headers"], agent_id="me")
    assert body["items"] == []


def test_s55_paging(client, store, new_user, new_project, new_ticket):
    """5.5 line 150: GET /runs paging with limit and cursor."""
    s = _setup_s55(client, store, new_user, new_project, new_ticket)
    admin = s["admin"]
    h = admin["headers"]
    r1, r2, r3, r4 = s["r1"], s["r2"], s["r3"], s["r4"]
    body = _list_runs(client, h, limit=2)
    items = body["items"]
    assert len(items) == 2
    # descending id order
    assert items[0]["id"] > items[1]["id"]
    # next_cursor is the id of the last item
    assert body["next_cursor"] == items[-1]["id"]
    page1_ids = [x["id"] for x in items]
    # each item has RUN_KEYS and no generations
    for item in items:
        assert list(item.keys()) == RUN_KEYS
        assert "generations" not in item
    # ticket_ref and agent_name are right
    for item in items:
        rid = item["id"]
        if rid in (r1, r2):
            assert item["agent_name"] == s["w1"]["name"]
        elif rid in (r3, r4):
            assert item["agent_name"] == s["w2"]["name"]
    # page 2
    body2 = _list_runs(client, h, limit=2, cursor=body["next_cursor"])
    items2 = body2["items"]
    assert len(items2) == 2
    assert body2["next_cursor"] is None
    page2_ids = [x["id"] for x in items2]
    # no id twice
    assert set(page1_ids).isdisjoint(set(page2_ids))
    # all four accounted for
    assert set(page1_ids) | set(page2_ids) == {r1, r2, r3, r4}


def test_s55_visibility(client, store, new_user, new_project, new_ticket):
    """5.5 line 150: GET /runs shows only projects the caller can see."""
    s = _setup_s55(client, store, new_user, new_project, new_ticket)
    admin = s["admin"]
    # control: A gets four
    body = _list_runs(client, admin["headers"])
    assert len(body["items"]) == 4
    # a member with a none grant on OTH gets R1, R2, R3 and not R4
    restricted = new_user(role="member")
    # D16: the none grant is on OTH (hides R4); the member grant is on PRJ
    # (shows R1-R3).
    with store.transaction("system") as tx:
        tx.insert("project_permissions", {
            "project_id": s["oth"]["id"],
            "user_id": restricted["id"],
            "role": "none",
        })
        tx.insert("project_permissions", {
            "project_id": s["prj"]["id"],
            "user_id": restricted["id"],
            "role": "member",
        })
    body = _list_runs(client, restricted["headers"])
    got_ids = {x["id"] for x in body["items"]}
    assert got_ids == {s["r1"], s["r2"], s["r3"]}
    # project_id=OTH gives that member 200 and no item
    body = _list_runs(client, restricted["headers"],
                      project_id=s["oth"]["key"])
    assert body["items"] == []
    # an agent gets all four
    body = _list_runs(client, s["w1"]["headers"])
    assert len(body["items"]) == 4
    # a user whose global role is none: 200, no item
    none_global = new_user(role="member")
    # make them a global none by giving them no project grants at all
    # (the new_user fixture creates a user with role=member by default;
    #  we need a user with global role none)
    from clockwork import auth, ids as _ids
    from tests.store.conftest import make_user
    with store.transaction("system") as tx:
        email = "none-global-{}@example.com".format(_ids.new_id()[:8].lower())
        u = make_user(tx, email=email, role="none")
        token = auth.new_token()
        tx.update("users", {"id": u["id"]},
                  {"password_hash": auth.hash_password("x"),
                   "is_active": True})
        tx.insert("api_tokens", {
            "id": _ids.new_id(),
            "token_hash": auth.hash_token(token),
            "kind": "api",
            "principal": "user:{}".format(u["id"]),
            "name": "fixture",
        })
    h_none = {"Authorization": "Bearer " + token}
    body = _list_runs(client, h_none)
    assert body["items"] == []


def test_s55_list_validation(client, store, new_user, new_project, new_ticket):
    """5.5 line 150: GET /runs parameter validation."""
    s = _setup_s55(client, store, new_user, new_project, new_ticket)
    admin = s["admin"]
    h = admin["headers"]
    for params in ({"state": "bogus"}, {"verification_state": "bogus"},
                   {"mismatch": "maybe"}, {"limit": "0"}, {"limit": "201"}):
        r = client.get("/api/v1/runs", headers=h, params=params)
        expect_error(r, 422, "validation_failed")
    # no token: 401
    r = client.get("/api/v1/runs")
    expect_error(r, 401, "unauthenticated")


# --- Job A3 frame: ticket status actions -------------------------------------


def ticket_action(client, caller, ticket, action, body=None):
    """POST /tickets/{id}/<action> with a JSON body ({} when body is None)."""
    return client.post("/api/v1/tickets/{}/{}".format(ticket["id"], action),
                       headers=caller["headers"], json=body or {})


def to_in_review(store, ticket_id, run_id):
    """No endpoint puts a ticket in in_review before WP-09: the store does it."""
    with store.transaction("system") as tx:
        tx.update("runs", {"id": run_id},
                  {"state": "completed", "success_claimed": True,
                   "finished_at": tx.now})
        tx.update("tickets", {"id": ticket_id}, {"status": "in_review"})


# --- AC-43: block -------------------------------------------------------------


def test_ac_43_block_by_agent_releases_and_merges(client, store, new_user,
                                                  new_project, new_ticket):
    """4.2, 5.4: the run's agent blocks; the run is released and usage merged."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    proj = new_project(key="AC43A")
    w = api_agent(client, admin)
    t = new_ticket(proj, attempt_count=2)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = ticket_action(client, w, t, "block",
                      {"reason": "needs PRJ-002 first", "usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json())
    assert ticket["status"] == "blocked"
    assert ticket["blocked_reason"] == "needs PRJ-002 first"
    assert ticket["claimant_run_id"] is None
    assert ticket["attempt_count"] == 2
    got = get_run(client, admin["headers"], run_id)
    assert got["state"] == "released"
    assert got["release_reason"] == "blocked: needs PRJ-002 first"
    assert got["finished_at"] == ts(FIXED + timedelta(hours=1))
    assert got["result"] is None
    assert got["tokens_input"] == 12500
    assert got["cost_computed_usd"] == pytest.approx(0.00875, abs=1e-8)
    events = events_of(client, admin["headers"], t)
    assert [e["kind"] for e in events] == ["claimed", "blocked"]
    last = events[-1]
    assert_event(last)
    assert last["run_id"] == run_id
    assert last["created_by"] == w["ref"]
    assert last["detail"] == {"reason": "needs PRJ-002 first",
                              "status_from": "in_progress",
                              "status_to": "blocked"}
    r = run_action(client, w, run_id, "heartbeat", {})
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "released"}


def test_ac_43_block_by_member_on_in_progress(client, store, new_user,
                                              new_project, new_ticket):
    """4.2, 5.4: a member blocks an in_progress ticket; the run is released."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC43B", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = ticket_action(client, m, t, "block",
                      {"reason": "wait", "usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json())
    assert ticket["status"] == "blocked"
    got = get_run(client, admin["headers"], run_id)
    assert got["state"] == "released"
    assert got["release_reason"] == "blocked: wait"
    assert got["tokens_input"] == 12500
    events = events_of(client, admin["headers"], t)
    blocked = [e for e in events if e["kind"] == "blocked"][-1]
    assert blocked["run_id"] == run_id
    assert blocked["created_by"] == m["ref"]


def test_ac_43_block_open_ticket(client, store, new_user, new_project,
                                 new_ticket):
    """4.2, 5.4: a member blocks an open ticket; usage in the body is ignored."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    n = new_user(role="member")
    proj = new_project(key="AC43C", grants={m["id"]: "member",
                                            n["id"]: "member"})
    w = api_agent(client, admin)
    t = new_ticket(proj)
    r = ticket_action(client, m, t, "block",
                      {"reason": "waiting on infra", "usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json())
    assert ticket["status"] == "blocked"
    assert ticket["blocked_reason"] == "waiting on infra"
    assert ticket["updated_by"] == m["ref"]
    events = events_of(client, admin["headers"], t)
    blocked = [e for e in events if e["kind"] == "blocked"][-1]
    assert blocked["run_id"] is None
    assert blocked["detail"] == {"reason": "waiting on infra",
                                 "status_from": "open",
                                 "status_to": "blocked"}
    got = get_ticket(client, admin["headers"], t)
    assert got["runs"] == []
    r = claim(client, w, t)
    body = expect_error(r, 409, "ticket_not_open")
    assert body["error"]["details"] == {"status": "blocked"}


def test_ac_43_agent_cannot_block_ticket_it_does_not_hold(client, store,
                                                          new_user,
                                                          new_project,
                                                          new_ticket):
    """4.2, 11.4: an agent blocks only the ticket its run holds."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC43D", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    other = api_agent(client, admin)
    verifier = api_agent(client, admin, role="verifier")
    t1 = new_ticket(proj)
    r = claim(client, w, t1)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    t2 = new_ticket(proj)
    t3 = new_ticket(proj, status="done")
    # control: W blocks another ticket it holds
    t4 = new_ticket(proj)
    r = claim(client, w, t4)
    assert r.status_code == 201, r.text
    run4 = r.json()["run"]["id"]
    r = ticket_action(client, w, t4, "block", {"reason": "x"})
    assert r.status_code == 200, r.text
    # each of these is 403 forbidden
    r = ticket_action(client, other, t1, "block", {"reason": "x"})
    expect_error(r, 403, "forbidden")
    r = ticket_action(client, verifier, t1, "block", {"reason": "x"})
    expect_error(r, 403, "forbidden")
    r = ticket_action(client, w, t2, "block", {"reason": "x"})
    expect_error(r, 403, "forbidden")
    r = ticket_action(client, w, t3, "block", {"reason": "x"})
    expect_error(r, 403, "forbidden")
    # the block already released run4 (4.2), so a release is 409 (4.3);
    # then W tries to block again: 403 (no run holds the ticket)
    r = run_action(client, w, run4, "release", {})
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "released"}
    r = ticket_action(client, w, t4, "block", {"reason": "x"})
    expect_error(r, 403, "forbidden")
    # t1 unchanged, its run still running
    got = get_ticket(client, admin["headers"], t1)
    assert got["status"] == "in_progress"
    got_run = get_run(client, admin["headers"], run_id)
    assert got_run["state"] == "running"


def test_ac_43_block_from_status_that_does_not_allow(client, store, new_user,
                                                     new_project, new_ticket):
    """4.2: block from a status that does not allow it is 409, one per status."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC43E", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t1 = new_ticket(proj)
    r = claim(client, w, t1)
    assert r.status_code == 201, r.text
    run1 = r.json()["run"]["id"]
    to_in_review(store, t1["id"], run1)
    t2 = new_ticket(proj, status="blocked", blocked_reason="already")
    t3 = new_ticket(proj, status="done")
    t4 = new_ticket(proj, status="needs_human")
    t5 = new_ticket(proj, status="cancelled")
    for t, status in ((t1, "in_review"), (t2, "blocked"), (t3, "done"),
                      (t4, "needs_human"), (t5, "cancelled")):
        r = ticket_action(client, m, t, "block", {"reason": "x"})
        body = expect_error(r, 409, "invalid_transition")
        assert body["error"]["details"] == {"status": status}
        got = get_ticket(client, admin["headers"], t)
        assert got["blocked_reason"] == (
            "already" if t["id"] == t2["id"] else None)


def test_ac_43_block_who_and_validation(client, store, new_user, new_project,
                                        new_ticket):
    """5.4, 11.4, 2.10: who may block, and what the body must hold."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC43F", grants={m["id"]: "member"})
    viewer = new_user(role="viewer")
    new_project(key="AC43F2", grants={viewer["id"]: "viewer"})   # not proj
    # none_user's global role is none: the grant in the other project does
    # not apply in proj (11.3), so the effective role in proj is none.
    none_user = new_user(role="none")
    new_project(key="AC43F3", grants={none_user["id"]: "none"})   # not proj
    t = new_ticket(proj)
    # a project viewer: 403
    r = ticket_action(client, viewer, t, "block", {"reason": "x"})
    expect_error(r, 403, "forbidden")
    # a user with a none grant: 404 (D16: effective role none hides the
    # project, and a resource the caller cannot see is always 404, never 403)
    r = ticket_action(client, none_user, t, "block", {"reason": "x"})
    expect_error(r, 404, "not_found")
    # an unknown ref: 404
    r = ticket_action(client, m, {"id": "00000000-0000-0000-0000-000000000000"},
                      "block", {"reason": "x"})
    expect_error(r, 404, "not_found")
    # no token: 401
    r = client.post("/api/v1/tickets/{}/block".format(t["id"]),
                    json={"reason": "x"})
    expect_error(r, 401, "unauthenticated")
    # 422, sent by M
    r = ticket_action(client, m, t, "block", {})
    body = expect_error(r, 422, "validation_failed")
    assert "reason" in named_fields(body)
    r = ticket_action(client, m, t, "block", {"reason": ""})
    expect_error(r, 422, "validation_failed")
    r = ticket_action(client, m, t, "block", {"reason": "   "})
    expect_error(r, 422, "validation_failed")
    r = ticket_action(client, m, t, "block", {"reason": "x" * 4001})
    expect_error(r, 422, "validation_failed")
    r = ticket_action(client, m, t, "block",
                      {"reason": "x", "usage": {"bogus": 1}})
    body = expect_error(r, 422, "validation_failed")
    assert "usage.bogus" in named_fields(body)
    r = ticket_action(client, m, t, "block",
                      {"reason": "x", "bogus": 1})
    expect_error(r, 422, "validation_failed")
    # the ticket is still open
    got = get_ticket(client, admin["headers"], t)
    assert got["status"] == "open"
    # control
    r = ticket_action(client, m, t, "block", {"reason": "wait"})
    assert r.status_code == 200, r.text


def test_ac_43_block_openrouter_run(client, store, new_user, new_project):
    """8.5: blocking an openrouter run without usage fails verification."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC43G", grants={m["id"]: "member"})
    w = openrouter_worker(client, admin)
    t = api_ticket(client, m, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = ticket_action(client, w, t, "block", {"reason": "no ids"})
    assert r.status_code == 200, r.text
    got = get_run(client, admin["headers"], run_id)
    assert got["verification_state"] == "failed"
    events = events_of(client, admin["headers"], t)
    assert [e["kind"] for e in events] == ["created", "claimed",
                                           "cost_verified", "blocked"]


# --- AC-44: unblock, cancel, reopen -------------------------------------------


def test_ac_44_unblock(client, store, new_user, new_project, new_ticket):
    """4.2: unblock a blocked ticket back to open."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    n = new_user(role="member")
    proj = new_project(key="AC44A", grants={m["id"]: "member",
                                            n["id"]: "member"})
    w = api_agent(client, admin)
    t = new_ticket(proj)
    r = ticket_action(client, m, t, "block", {"reason": "waiting"})
    assert r.status_code == 200, r.text
    r = ticket_action(client, n, {"id": t["ref"]}, "unblock")
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json())
    assert ticket["status"] == "open"
    assert ticket["blocked_reason"] is None
    assert ticket["updated_by"] == n["ref"]
    events = events_of(client, admin["headers"], t)
    unblocked = [e for e in events if e["kind"] == "unblocked"][-1]
    assert unblocked["run_id"] is None
    assert unblocked["created_by"] == n["ref"]
    assert unblocked["detail"] == {"status_from": "blocked",
                                   "status_to": "open"}
    r = claim(client, w, t)
    assert r.status_code == 201, r.text


def test_ac_44_unblock_from_other_statuses(client, store, new_user,
                                           new_project, new_ticket):
    """4.2: unblock from a status that is not blocked is 409, one per status."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC44B", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t1 = new_ticket(proj)
    r = claim(client, w, t1)
    assert r.status_code == 201, r.text
    run1 = r.json()["run"]["id"]
    to_in_review(store, t1["id"], run1)
    t2 = new_ticket(proj, status="done")
    t3 = new_ticket(proj, status="needs_human")
    t4 = new_ticket(proj, status="cancelled")
    t5 = new_ticket(proj)
    r = ticket_action(client, m, t5, "block", {"reason": "x"})
    assert r.status_code == 200, r.text
    r = ticket_action(client, m, t5, "unblock")
    assert r.status_code == 200, r.text
    for t, status in ((t1, "in_review"), (t2, "done"), (t3, "needs_human"),
                      (t4, "cancelled"), (t5, "open")):
        before = get_ticket(client, admin["headers"], t)
        n_events = len(events_of(client, admin["headers"], t))
        r = ticket_action(client, m, t, "unblock")
        body = expect_error(r, 409, "invalid_transition")
        assert body["error"]["details"] == {"status": status}
        assert get_ticket(client, admin["headers"], t) == before
        assert len(events_of(client, admin["headers"], t)) == n_events


def test_ac_44_cancel_from_allowed_statuses(client, store, new_user,
                                            new_project, new_ticket):
    """4.2: cancel from open, blocked, needs_human and in_review."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC44C", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t1 = new_ticket(proj)
    t2 = new_ticket(proj)
    r = ticket_action(client, m, t2, "block", {"reason": "x"})
    assert r.status_code == 200, r.text
    t3 = new_ticket(proj, status="needs_human")
    t4 = new_ticket(proj)
    r = claim(client, w, t4)
    assert r.status_code == 201, r.text
    run4 = r.json()["run"]["id"]
    to_in_review(store, t4["id"], run4)
    for t, before in ((t1, "open"), (t2, "blocked"), (t3, "needs_human"),
                      (t4, "in_review")):
        r = ticket_action(client, m, t, "cancel")
        assert r.status_code == 200, r.text
        ticket = assert_ticket(r.json())
        assert ticket["status"] == "cancelled"
        assert ticket["claimant_run_id"] is None
        events = events_of(client, admin["headers"], t)
        cancelled = [e for e in events if e["kind"] == "cancelled"][-1]
        assert cancelled["run_id"] is None
        assert cancelled["detail"] == {"status_from": before,
                                       "status_to": "cancelled"}


def test_ac_44_cancel_in_progress_releases_run(client, store, new_user,
                                               new_project, new_ticket):
    """4.2, 4.3: cancelling an in_progress ticket releases its run."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC44D", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = ticket_action(client, m, t, "cancel")
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json())
    assert ticket["status"] == "cancelled"
    assert ticket["claimant_run_id"] is None
    got = get_run(client, admin["headers"], run_id)
    assert got["state"] == "released"
    assert got["release_reason"] == "cancelled"
    events = events_of(client, admin["headers"], t)
    cancelled = [e for e in events if e["kind"] == "cancelled"][-1]
    assert cancelled["run_id"] == run_id
    assert cancelled["detail"] == {"status_from": "in_progress",
                                   "status_to": "cancelled"}
    # 4.3: usage is accepted after a cancel
    r = run_action(client, w, run_id, "heartbeat", {})
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "released"}
    r = run_action(client, w, run_id, "usage", {"usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text
    got = get_run(client, admin["headers"], run_id)
    assert got["cost_usd"] == pytest.approx(0.00875, abs=1e-8)
    # the ticket is not open
    r = claim(client, w, t)
    body = expect_error(r, 409, "ticket_not_open")
    assert body["error"]["details"] == {"status": "cancelled"}


def test_ac_44_cancel_in_review_real_run(client, store, new_user, new_project,
                                         new_ticket):
    """4.2: cancel in review; only a running run is released."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC44E", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    to_in_review(store, t["id"], run_id)
    r = ticket_action(client, m, t, "cancel")
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json())
    assert ticket["status"] == "cancelled"
    assert ticket["claimant_run_id"] is None
    got = get_run(client, admin["headers"], run_id)
    assert got["state"] == "completed"
    assert got["release_reason"] is None
    events = events_of(client, admin["headers"], t)
    cancelled = [e for e in events if e["kind"] == "cancelled"][-1]
    assert cancelled["run_id"] is None


def test_ac_44_cancel_from_status_that_does_not_allow(client, store,
                                                      new_user, new_project,
                                                      new_ticket):
    """4.2: cancel from done and cancelled is 409, one per status."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC44F", grants={m["id"]: "member"})
    t1 = new_ticket(proj, status="done")
    t2 = new_ticket(proj, status="cancelled")
    for t, status in ((t1, "done"), (t2, "cancelled")):
        before = get_ticket(client, admin["headers"], t)
        r = ticket_action(client, m, t, "cancel")
        body = expect_error(r, 409, "invalid_transition")
        assert body["error"]["details"] == {"status": status}
        assert get_ticket(client, admin["headers"], t) == before


def test_ac_44_cancel_openrouter_run(client, store, new_user, new_project):
    """8.5: cancelling an openrouter run fails verification."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC44G", grants={m["id"]: "member"})
    w = openrouter_worker(client, admin)
    t = api_ticket(client, m, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = ticket_action(client, m, t, "cancel")
    assert r.status_code == 200, r.text
    got = get_run(client, admin["headers"], run_id)
    assert got["verification_state"] == "failed"
    events = events_of(client, admin["headers"], t)
    assert [e["kind"] for e in events] == ["created", "claimed",
                                           "cost_verified", "cancelled"]


def test_ac_44_reopen_from_allowed_statuses(client, store, new_user,
                                            new_project, new_ticket):
    """4.2: reopen from done, needs_human and cancelled resets the counters."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC44H", grants={m["id"]: "member"})
    started = FIXED + timedelta(days=1)
    completed = FIXED + timedelta(days=2)
    tickets = [new_ticket(proj, status=s, attempt_count=4, timeout_count=3,
                          min_tier=3, started_at=started,
                          completed_at=completed)
               for s in ("done", "needs_human", "cancelled")]
    for t, before in zip(tickets, ("done", "needs_human", "cancelled")):
        r = ticket_action(client, m, t, "reopen")
        assert r.status_code == 200, r.text
        ticket = assert_ticket(r.json())
        assert ticket["status"] == "open"
        assert ticket["attempt_count"] == 0
        assert ticket["timeout_count"] == 0
        assert ticket["completed_at"] is None
        assert ticket["claimant_run_id"] is None
        assert ticket["min_tier"] == 3
        assert ticket["started_at"] == ts(started)
        events = events_of(client, admin["headers"], t)
        reopened = [e for e in events if e["kind"] == "reopened"][-1]
        assert reopened["run_id"] is None
        assert reopened["detail"] == {"status_from": before,
                                      "status_to": "open"}


def test_ac_44_reopen_done_with_real_run(client, store, new_user,
                                         new_project, new_ticket):
    """4.2: reopening a done ticket keeps its run in the list."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC44I", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    store_update(store, "runs", run_id, state="completed", result="passed")
    store_update(store, "tickets", t["id"], status="done")
    r = ticket_action(client, m, t, "reopen")
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json())
    assert ticket["status"] == "open"
    assert ticket["claimant_run_id"] is None
    got = get_ticket(client, admin["headers"], t)
    assert len(got["runs"]) == 1
    assert got["runs"][0]["id"] == run_id
    assert got["runs"][0]["state"] == "completed"
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    got = get_ticket(client, admin["headers"], t)
    assert len(got["runs"]) == 2


def test_ac_44_reopen_from_status_that_does_not_allow(client, store,
                                                      new_user, new_project,
                                                      new_ticket):
    """4.2: reopen from open, in_progress, in_review, blocked is 409."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC44J", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t1 = new_ticket(proj)
    t2 = new_ticket(proj)
    r = claim(client, w, t2)
    assert r.status_code == 201, r.text
    run2 = r.json()["run"]["id"]
    to_in_review(store, t2["id"], run2)
    t3 = new_ticket(proj)
    r = ticket_action(client, m, t3, "block", {"reason": "x"})
    assert r.status_code == 200, r.text
    for t, status in ((t1, "open"), (t2, "in_review"), (t3, "blocked")):
        before = get_ticket(client, admin["headers"], t)
        r = ticket_action(client, m, t, "reopen")
        body = expect_error(r, 409, "invalid_transition")
        assert body["error"]["details"] == {"status": status}
        assert get_ticket(client, admin["headers"], t) == before
    # in_progress: a fresh claim
    t4 = new_ticket(proj)
    r = claim(client, w, t4)
    assert r.status_code == 201, r.text
    before = get_ticket(client, admin["headers"], t4)
    r = ticket_action(client, m, t4, "reopen")
    body = expect_error(r, 409, "invalid_transition")
    assert body["error"]["details"] == {"status": "in_progress"}
    assert get_ticket(client, admin["headers"], t4) == before


def test_ac_44_actions_who(client, store, new_user, new_project, new_ticket):
    """11.4, 5.4: who may unblock, cancel and reopen."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC44K", grants={m["id"]: "member"})
    viewer = new_user(role="viewer")
    new_project(key="AC44K2", grants={viewer["id"]: "viewer"})   # not proj
    # none_user's global role is none: the grant in the other project does
    # not apply in proj (11.3), so the effective role in proj is none.
    none_user = new_user(role="none")
    new_project(key="AC44K3", grants={none_user["id"]: "none"})   # not proj
    w = api_agent(client, admin)
    verifier = api_agent(client, admin, role="verifier")
    unknown = {"id": "00000000-0000-0000-0000-000000000000"}
    for action, status in (("unblock", "blocked"), ("cancel", "open"),
                           ("reopen", "done")):
        t = new_ticket(proj, status=status)
        before = get_ticket(client, admin["headers"], t)
        r = ticket_action(client, viewer, t, action)
        expect_error(r, 403, "forbidden")
        r = ticket_action(client, w, t, action)
        expect_error(r, 403, "forbidden")
        r = ticket_action(client, verifier, t, action)
        expect_error(r, 403, "forbidden")
        r = ticket_action(client, none_user, t, action)
        expect_error(r, 404, "not_found")
        r = ticket_action(client, m, unknown, action)
        expect_error(r, 404, "not_found")
        r = client.post("/api/v1/tickets/{}/{}".format(t["id"], action),
                        json={})
        expect_error(r, 401, "unauthenticated")
        r = ticket_action(client, m, t, action, {"x": 1})
        expect_error(r, 422, "validation_failed")
        assert get_ticket(client, admin["headers"], t) == before
        # control: M gets 200
        r = ticket_action(client, m, t, action)
        assert r.status_code == 200, r.text
    # for cancel, the worker that holds the ticket is also 403
    t = new_ticket(proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    r = ticket_action(client, w, t, "cancel")
    expect_error(r, 403, "forbidden")


# --- AC-46: project status ----------------------------------------------------


def test_ac_46_paused_project(client, store, new_user, new_project,
                              new_ticket):
    """4.7: a paused project skips claims but runs and people still act."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC46A", grants={m["id"]: "member"})
    oth = new_project(key="AC46B", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    w2 = api_agent(client, admin)
    t1 = new_ticket(proj)
    t2 = new_ticket(proj)
    r = claim(client, w, t1)
    assert r.status_code == 201, r.text
    run1 = r.json()["run"]["id"]
    r = client.patch("/api/v1/projects/{}".format(proj["id"]),
                     headers=admin["headers"], json={"status": "paused"})
    assert r.status_code == 200, r.text
    r = claim(client, w, t2)
    body = expect_error(r, 409, "project_not_active")
    assert body["error"]["details"] == {"status": "paused"}
    r = claim_next(client, w2)
    assert r.status_code == 204, r.text
    t_o = new_ticket(oth)
    r = claim_next(client, w2)
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["id"] == t_o["id"]
    r = claim_next(client, w2, project_id=proj["id"])
    assert r.status_code == 204, r.text
    # the run that exists still works
    r = run_action(client, w, run1, "heartbeat", {})
    assert r.status_code == 200, r.text
    r = run_action(client, w, run1, "usage", {"usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text
    r = run_action(client, w, run1, "release", {})
    assert r.status_code == 200, r.text
    assert get_ticket(client, admin["headers"], t1)["status"] == "open"
    # people still act in a paused project
    r = ticket_action(client, m, t2, "block", {"reason": "x"})
    assert r.status_code == 200, r.text
    r = ticket_action(client, m, t2, "unblock")
    assert r.status_code == 200, r.text
    r = ticket_action(client, m, t2, "cancel")
    assert r.status_code == 200, r.text
    r = ticket_action(client, m, t2, "reopen")
    assert r.status_code == 200, r.text


def test_ac_46_archived_project(client, store, new_user, new_project,
                                new_ticket):
    """4.7: an archived project stops people and claims, not existing runs."""
    admin = new_user(role="admin")
    m = new_user(role="member")
    proj = new_project(key="AC46C", grants={m["id"]: "member"})
    w = api_agent(client, admin)
    t1 = new_ticket(proj)
    t2 = new_ticket(proj)
    t3 = new_ticket(proj)
    t4 = new_ticket(proj, status="blocked")
    t5 = new_ticket(proj, status="done")
    r = claim(client, w, t1)
    assert r.status_code == 201, r.text
    run1 = r.json()["run"]["id"]
    r = claim(client, w, t2)
    assert r.status_code == 201, r.text
    r = client.patch("/api/v1/projects/{}".format(proj["id"]),
                     headers=admin["headers"], json={"status": "archived"})
    assert r.status_code == 200, r.text
    # runs that exist still work
    r = run_action(client, w, run1, "heartbeat", {})
    assert r.status_code == 200, r.text
    r = run_action(client, m, run1, "release", {})
    assert r.status_code == 200, r.text
    r = ticket_action(client, w, t2, "block", {"reason": "x"})
    assert r.status_code == 200, r.text
    # actions by people are 409, each ticket unchanged
    for t, action in ((t3, "block"), (t4, "unblock"), (t3, "cancel"),
                      (t5, "reopen")):
        before = get_ticket(client, admin["headers"], t)
        body = ticket_action(client, m, t, action,
                             {"reason": "x"} if action == "block" else None)
        b = expect_error(body, 409, "project_not_active")
        assert b["error"]["details"] == {"status": "archived"}
        assert get_ticket(client, admin["headers"], t) == before
    # a new ticket by M: 409
    r = client.post("/api/v1/projects/{}/tickets".format(proj["id"]),
                    headers=m["headers"],
                    json={"title": "x", "acceptance_criteria": "y"})
    b = expect_error(r, 409, "project_not_active")
    assert b["error"]["details"] == {"status": "archived"}
    # a claim and claim next by a worker: 409 and 204
    r = claim(client, w, t3)
    b = expect_error(r, 409, "project_not_active")
    assert b["error"]["details"] == {"status": "archived"}
    r = claim_next(client, w)
    assert r.status_code == 204, r.text
