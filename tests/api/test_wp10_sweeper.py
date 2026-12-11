import threading
from concurrent.futures import ThreadPoolExecutor

import json

import pytest
from datetime import datetime, timedelta, timezone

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



def ticket_action(client, caller, ticket, action, body=None):
    """POST /tickets/{id}/<action> with a JSON body ({} when body is None)."""
    return client.post("/api/v1/tickets/{}/{}".format(ticket["id"], action),
                       headers=caller["headers"], json=body or {})


# --- WP-10 helpers (spec 14.11 line 96: the sweeper has no endpoint) -------

def at(seconds):
    clock.set_for_tests(FIXED + timedelta(seconds=seconds))


def sweep(store, timeout=120):
    # clockwork.jobs and clockwork.config do not exist yet: import inside so
    # the file still collects.
    from clockwork.jobs import sweep_once
    from clockwork.config import Settings
    return sweep_once(store,
                      Settings(database_url="unused",
                               heartbeat_timeout_seconds=timeout))


def hold(client, admin, member, project, worker=None, ticket=None,
         **fields):
    """A ticket claimed by a worker: (ticket, run, worker).

    With no ticket, one is created through the API first.
    """
    if ticket is None:
        ticket = api_ticket(client, member, project, **fields)
    if worker is None:
        worker = api_agent(client, admin)
    r = claim(client, worker, ticket)
    assert r.status_code == 201, r.text
    run = r.json()["run"]
    return ticket, run, worker


def kinds(client, headers, ticket):
    return [e["kind"] for e in events_of(client, headers, ticket)]


# --- AC-59 one timeout -------------------------------------------------------


def test_ac_59_a_whole_effect(client, store, new_user, new_project):
    """4.5: the sweep abandons the run, frees the ticket, appends the event."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    ticket, run, W = hold(client, A, M, P)
    at(121)
    assert sweep(store) == 1
    got = get_run(client, M["headers"], run["id"])
    assert got["state"] == "abandoned"
    assert got["finished_at"] == ts(FIXED + timedelta(seconds=121))
    assert got["last_heartbeat_at"] == ts(FIXED)
    assert got["result"] is None
    assert got["success_claimed"] is None
    assert got["release_reason"] is None
    assert got["error"] is None
    assert got["verification_state"] == "not_applicable"
    assert got["updated_by"] == "system"
    t = get_ticket(client, M["headers"], ticket)
    assert t["status"] == "open"
    assert t["claimant_run_id"] is None
    assert t["timeout_count"] == 1
    assert t["attempt_count"] == 0
    assert t["min_tier"] == 2
    assert t["started_at"] == ts(FIXED)
    assert t["completed_at"] is None
    assert t["ready"] is True
    assert t["updated_by"] == "system"
    assert len(t["runs"]) == 1
    events = events_of(client, M["headers"], ticket)
    assert [e["kind"] for e in events] == ["created", "claimed",
                                           "run_abandoned"]
    last = events[-1]
    assert list(last.keys()) == EVENT_KEYS
    assert last["run_id"] == run["id"]
    assert last["created_by"] == "system"
    assert last["detail"] == {"status_from": "in_progress",
                              "status_to": "open", "timeout_count": 1}


def test_ac_59_b_limit_is_older_than(client, store, new_user, new_project):
    """4.5 line 169: at exactly the timeout the run is still fresh."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    ticket, run, W = hold(client, A, M, P)
    at(120)
    assert sweep(store) == 0
    assert get_run(client, M["headers"], run["id"])["state"] == "running"
    assert get_ticket(client, M["headers"], ticket)["timeout_count"] == 0
    assert len(events_of(client, M["headers"], ticket)) == 2
    at(121)
    assert sweep(store) == 1


def test_ac_59_c_setting_is_used(client, store, new_user, new_project):
    """4.5: the timeout comes from the settings, not from the default."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    t1, r1, w1 = hold(client, A, M, P)
    t2, r2, w2 = hold(client, A, M, P)
    at(31)
    assert sweep(store, timeout=300) == 0
    assert sweep(store, timeout=30) == 2


def test_ac_59_d_heartbeat_moves_limit(client, store, new_user, new_project):
    """4.5: a heartbeat renews the run and pushes the limit out."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    ticket, run, W = hold(client, A, M, P)
    at(100)
    r = run_action(client, W, run["id"], "heartbeat", {})
    assert r.status_code == 200, r.text
    at(220)
    assert sweep(store) == 0
    assert get_run(client, M["headers"], run["id"])["state"] == "running"
    at(221)
    assert sweep(store) == 1
    assert get_run(client, M["headers"], run["id"])["last_heartbeat_at"] == ts(FIXED + timedelta(seconds=100))


def test_ac_59_e_once_only(client, store, new_user, new_project):
    """4.5: a later sweep finds nothing to abandon."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    ticket, run, W = hold(client, A, M, P)
    at(121)
    assert sweep(store) == 1
    assert sweep(store) == 0
    at(5000)
    assert sweep(store) == 0
    events = events_of(client, M["headers"], ticket)
    assert [e["kind"] for e in events] == ["created", "claimed",
                                           "run_abandoned"]
    assert get_ticket(client, M["headers"], ticket)["timeout_count"] == 1
    assert get_run(client, M["headers"], run["id"])["finished_at"] == ts(FIXED + timedelta(seconds=121))


def test_ac_59_f_every_project(client, store, new_user, new_project):
    """4.5: the sweep spans every project."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    O = new_project(key="OTH", grants={M["id"]: "member"})
    t1, r1, w1 = hold(client, A, M, P)
    t2, r2, w2 = hold(client, A, M, P)
    t3, r3, w3 = hold(client, A, M, O)
    at(121)
    assert sweep(store) == 3
    for rid in (r1["id"], r2["id"], r3["id"]):
        assert get_run(client, M["headers"], rid)["state"] == "abandoned"
    for tk in (t1, t2, t3):
        got = get_ticket(client, M["headers"], tk)
        assert got["status"] == "open"
        assert got["timeout_count"] == 1


def test_ac_59_g_only_running_runs(client, store, new_user, new_project):
    """4.5: released and completed runs are not stale, however old."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    t1, r1, w1 = hold(client, A, M, P)
    r = run_action(client, w1, r1["id"], "release", {})
    assert r.status_code == 200, r.text
    t2 = api_ticket(client, M, P, requires_verdict=True)
    r = claim(client, w1, t2)
    assert r.status_code == 201, r.text
    r2 = r.json()["run"]
    r = run_action(client, w1, r2["id"], "complete", {"result_summary": "did it"})
    assert r.status_code == 200, r.text
    assert get_ticket(client, M["headers"], t2)["status"] == "in_review"
    at(7200)
    assert sweep(store) == 0
    t1g = get_ticket(client, M["headers"], t1)
    assert t1g["status"] == "open"
    assert t1g["timeout_count"] == 0
    assert get_run(client, M["headers"], r1["id"])["state"] == "released"
    t2g = get_ticket(client, M["headers"], t2)
    assert t2g["status"] == "in_review"
    assert t2g["claimant_run_id"] == r2["id"]
    assert get_run(client, M["headers"], r2["id"])["state"] == "completed"
    assert "run_abandoned" not in kinds(client, M["headers"], t1)
    assert "run_abandoned" not in kinds(client, M["headers"], t2)


def test_ac_59_h_project_status_no_stop(client, store, new_user, new_project):
    """4.7: paused and archived projects are still swept."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P1 = new_project(key="PRJ", grants={M["id"]: "member"})
    P2 = new_project(key="OTH", grants={M["id"]: "member"})
    t1, r1, w1 = hold(client, A, M, P1)
    t2, r2, w2 = hold(client, A, M, P2)
    r = client.patch("/api/v1/projects/{}".format(P1["id"]),
                     headers=A["headers"], json={"status": "paused"})
    assert r.status_code == 200, r.text
    r = client.patch("/api/v1/projects/{}".format(P2["id"]),
                     headers=A["headers"], json={"status": "archived"})
    assert r.status_code == 200, r.text
    at(121)
    assert sweep(store) == 2
    for tk in (t1, t2):
        got = get_ticket(client, M["headers"], tk)
        assert got["status"] == "open"
        assert got["timeout_count"] == 1


def test_ac_59_i_not_a_counted_failure(client, store, new_user, new_project):
    """4.5: a timeout is not a failed attempt."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    ticket, run, W = hold(client, A, M, P, max_attempts=1)
    at(121)
    assert sweep(store) == 1
    t = get_ticket(client, M["headers"], ticket)
    assert t["status"] == "open"
    assert t["attempt_count"] == 0
    assert t["min_tier"] == 2
    ks = kinds(client, M["headers"], ticket)
    assert "escalated" not in ks
    assert "run_failed" not in ks


def test_ac_59_j_worked_again(client, store, new_user, new_project):
    """4.5: the freed ticket can be claimed again, and times out again."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    ticket, run, W = hold(client, A, M, P)
    at(121)
    assert sweep(store) == 1
    at(200)
    r = claim(client, W, ticket)
    assert r.status_code == 201, r.text
    run2 = r.json()["run"]
    assert run2["id"] != run["id"]
    t = get_ticket(client, M["headers"], ticket)
    assert t["status"] == "in_progress"
    assert len(t["runs"]) == 2
    assert t["runs"][0]["state"] == "abandoned"
    assert t["runs"][1]["state"] == "running"
    assert t["started_at"] == ts(FIXED)
    assert t["timeout_count"] == 1
    at(321)
    assert sweep(store) == 1
    assert get_ticket(client, M["headers"], ticket)["timeout_count"] == 2


def test_ac_59_k_rollup_of_85(client, store, new_user, new_project):
    """4.3 line 62: the roll-up runs as the abandoned run leaves running."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    W = openrouter_worker(client, A)
    t1, r1, _ = hold(client, A, M, P, worker=W)
    t2, r2, _ = hold(client, A, M, P, worker=W)
    r = run_action(client, W, r2["id"], "heartbeat",
                   {"usage": json.loads(USAGE_81)})
    assert r.status_code == 200, r.text
    at(121)
    assert sweep(store) == 2
    g1 = get_run(client, M["headers"], r1["id"])
    assert g1["verification_state"] == "failed"
    assert g1["verification_error"] == "no generation ids reported"
    e1 = events_of(client, M["headers"], t1)
    assert [e["kind"] for e in e1] == ["created", "claimed", "cost_verified",
                                       "run_abandoned"]
    cv = [e for e in e1 if e["kind"] == "cost_verified"][0]
    assert cv["created_by"] == "system"
    g2 = get_run(client, M["headers"], r2["id"])
    assert g2["verification_state"] == "pending"
    assert g2["cost_reported_usd"] == pytest.approx(0.01145, abs=1e-8)
    assert len(g2["generations"]) == 4
    for gen in g2["generations"]:
        assert gen["state"] == "pending"
    assert kinds(client, M["headers"], t2) == ["created", "claimed",
                                               "run_abandoned"]


def test_ac_59_l_two_sweepers_at_once(client, store, new_user, new_project):
    """4.5 lines 210-212: two replicas serialize on the ticket lock."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    ticket, run, W = hold(client, A, M, P)
    at(121)
    barrier = threading.Barrier(2)

    def worker_sweep():
        barrier.wait(timeout=10)
        return sweep(store)

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(worker_sweep)
        f2 = ex.submit(worker_sweep)
        results = [f1.result(timeout=30), f2.result(timeout=30)]
    assert sorted(results) == [0, 1]
    assert kinds(client, M["headers"], ticket).count("run_abandoned") == 1
    assert get_ticket(client, M["headers"], ticket)["timeout_count"] == 1


def test_ac_59_m_stale_running_run_ids(client, store, new_user, new_project):
    """10.3 line 178: strictly older than the cutoff, ascending by id."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    t1, r1, w1 = hold(client, A, M, P)
    at(10)
    t2, r2, w2 = hold(client, A, M, P)
    at(20)
    t3, r3, w3 = hold(client, A, M, P)
    t4, r4, w4 = hold(client, A, M, P)
    r = run_action(client, w4, r4["id"], "release", {})
    assert r.status_code == 200, r.text

    def stale(cutoff):
        with store.transaction("system") as tx:
            return tx.stale_running_run_ids(cutoff)

    assert stale(FIXED + timedelta(seconds=10)) == [r1["id"]]
    assert stale(FIXED + timedelta(seconds=21)) == sorted(
        [r1["id"], r2["id"], r3["id"]])
    assert stale(FIXED) == []


# --- AC-60 the fifth timeout -------------------------------------------------


def test_ac_60_a_five_real_timeouts(client, store, new_user, new_project):
    """4.5: the fifth timeout is needs_human, and that stops the work."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    api_agent(client, A, tier=4)
    W = api_agent(client, A, tier=2)
    ticket = api_ticket(client, M, P)
    for n in range(1, 6):
        at((n - 1) * 200)
        r = claim(client, W, ticket)
        assert r.status_code == 201, r.text
        at((n - 1) * 200 + 121)
        assert sweep(store) == 1
        t = get_ticket(client, M["headers"], ticket)
        if n < 5:
            assert t["status"] == "open"
            assert t["timeout_count"] == n
            events = events_of(client, M["headers"], ticket)
            last = events[-1]
            assert last["kind"] == "run_abandoned"
            assert last["detail"] == {"status_from": "in_progress",
                                      "status_to": "open",
                                      "timeout_count": n}
    t = get_ticket(client, M["headers"], ticket)
    assert t["status"] == "needs_human"
    assert t["timeout_count"] == 5
    assert t["claimant_run_id"] is None
    assert t["min_tier"] == 2
    assert t["attempt_count"] == 0
    events = events_of(client, M["headers"], ticket)
    last = events[-1]
    assert last["kind"] == "run_abandoned"
    assert last["detail"] == {"status_from": "in_progress",
                              "status_to": "needs_human",
                              "timeout_count": 5}
    assert len(t["runs"]) == 5
    for run in t["runs"]:
        assert run["state"] == "abandoned"
    assert "escalated" not in kinds(client, M["headers"], ticket)
    body = expect_error(claim(client, W, ticket), 409, "ticket_not_open")
    assert body["error"]["details"] == {"status": "needs_human"}
    r = claim_next(client, W)
    assert r.status_code == 204


def test_ac_60_b_count_decides(client, store, new_user, new_project):
    """4.5: the count decides, not the history."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    # AC-60(b) says to preset the counts "while open", but a claim puts the
    # ticket in_progress and the DB holds at most one running run per ticket
    # (runs_one_running_per_ticket_idx), so the first run must be released
    # before the second claim: the preset is the same, only the ticket is
    # open with no running run when it happens.
    tx, r_x, w_x = hold(client, A, M, P)
    ty, r_y, w_y = hold(client, A, M, P)
    r = run_action(client, w_x, r_x["id"], "release", {})
    assert r.status_code == 200, r.text
    r = run_action(client, w_y, r_y["id"], "release", {})
    assert r.status_code == 200, r.text
    store_update(store, "tickets", tx["id"], timeout_count=3)
    store_update(store, "tickets", ty["id"], timeout_count=4)
    t_x, r_x, w_x = hold(client, A, M, P, ticket=tx)
    t_y, r_y, w_y = hold(client, A, M, P, ticket=ty)
    at(121)
    assert sweep(store) == 2
    t = get_ticket(client, M["headers"], tx)
    assert t["status"] == "open"
    assert t["timeout_count"] == 4
    t = get_ticket(client, M["headers"], ty)
    assert t["status"] == "needs_human"
    assert t["timeout_count"] == 5


def test_ac_60_c_min_tier_and_attempts_alone(client, store, new_user,
                                             new_project):
    """4.5: min_tier and attempt_count are left alone at other values."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    # AC-60(c) presets the counts "through store_update"; the brief's hold()
    # makes no ticket, so the ticket is created here (min_tier 3), then its
    # run released before the preset, since the DB holds at most one running
    # run per ticket (runs_one_running_per_ticket_idx).
    ticket = api_ticket(client, M, P, min_tier=3)
    W3 = api_agent(client, A, tier=3)
    t, r, w = hold(client, A, M, P, worker=W3, ticket=ticket)
    r = run_action(client, w, r["id"], "release", {})
    assert r.status_code == 200, r.text
    store_update(store, "tickets", ticket["id"], timeout_count=4,
                 attempt_count=3)
    W3 = api_agent(client, A, tier=3)
    t, r, _ = hold(client, A, M, P, worker=W3, ticket=ticket)
    at(121)
    assert sweep(store) == 1
    t = get_ticket(client, M["headers"], ticket)
    assert t["status"] == "needs_human"
    assert t["min_tier"] == 3
    assert t["attempt_count"] == 3
    assert t["timeout_count"] == 5


def test_ac_60_d_reopen_brings_it_back(client, store, new_user, new_project):
    """4.2: a person's reopen clears the timeout count."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    ty = api_ticket(client, M, P)
    store_update(store, "tickets", ty["id"], timeout_count=4)
    t_y, r_y, _ = hold(client, A, M, P, ticket=ty)
    at(121)
    assert sweep(store) == 1
    assert get_ticket(client, M["headers"], ty)["status"] == "needs_human"
    r = ticket_action(client, M, ty, "reopen")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "open"
    assert r.json()["timeout_count"] == 0
    r = claim(client, api_agent(client, A), ty)
    assert r.status_code == 201, r.text


# --- AC-61 fresh runs, late calls on the abandoned run -----------------------


def test_ac_61_a_fresh_is_untouched(client, store, new_user, new_project):
    """4.5: a fresh heartbeat keeps its run; only the stale one goes."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    t1, r1, w1 = hold(client, A, M, P)
    t2, r2, w2 = hold(client, A, M, P)
    at(100)
    r = run_action(client, w2, r2["id"], "heartbeat", {})
    assert r.status_code == 200, r.text
    at(130)
    assert sweep(store) == 1
    g2 = get_run(client, M["headers"], r2["id"])
    assert g2["state"] == "running"
    assert g2["finished_at"] is None
    assert g2["last_heartbeat_at"] == ts(FIXED + timedelta(seconds=100))
    assert g2["updated_by"] == w2["ref"]
    t = get_ticket(client, M["headers"], t2)
    assert t["status"] == "in_progress"
    assert t["claimant_run_id"] == r2["id"]
    assert t["timeout_count"] == 0
    assert kinds(client, M["headers"], t2) == ["created", "claimed"]
    r = run_action(client, w2, r2["id"], "heartbeat", {})
    assert r.status_code == 200, r.text
    assert get_run(client, M["headers"], r1["id"])["state"] == "abandoned"


def test_ac_61_b_late_calls_409(client, store, new_user, new_project):
    """4.5 line 173: every late run action is 409 run_not_running."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    ticket, run, W = hold(client, A, M, P)
    at(121)
    assert sweep(store) == 1
    r = run_action(client, W, run["id"], "complete",
                   {"result_summary": "late",
                    "usage": {"tokens": {"input": 99}}})
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "abandoned"}
    r = run_action(client, W, run["id"], "fail", {"error": "late"})
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "abandoned"}
    r = run_action(client, W, run["id"], "release", {})
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "abandoned"}
    r = run_action(client, W, run["id"], "heartbeat", {})
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "abandoned"}
    got = get_run(client, M["headers"], run["id"])
    assert got["state"] == "abandoned"
    assert got["success_claimed"] is None
    assert got["tokens_input"] == 0
    t = get_ticket(client, M["headers"], ticket)
    assert t["status"] == "open"
    assert t["attempt_count"] == 0
    assert t["timeout_count"] == 1
    assert len(events_of(client, M["headers"], ticket)) == 3


def test_ac_61_c_usage_still_accepted(client, store, new_user, new_project):
    """4.3 line 63: usage is accepted in every state."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    ticket, run, W = hold(client, A, M, P)
    at(121)
    assert sweep(store) == 1
    r = run_action(client, W, run["id"], "usage", {"usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text
    body = assert_run(r.json())
    assert body["state"] == "abandoned"
    assert body["tokens_input"] == 12500
    assert body["cost_computed_usd"] == pytest.approx(0.00875, abs=1e-8)
    assert body["cost_usd"] == pytest.approx(0.00875, abs=1e-8)
    t = get_ticket(client, M["headers"], ticket)
    assert t["status"] == "open"
    assert t["timeout_count"] == 1
    assert len(events_of(client, M["headers"], ticket)) == 3


def test_ac_61_d_late_usage_openrouter(client, store, new_user, new_project):
    """4.3 line 63: late usage on an openrouter run goes back to pending."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    W = openrouter_worker(client, A)
    ticket, run, _ = hold(client, A, M, P, worker=W)
    at(121)
    assert sweep(store) == 1
    assert get_run(client, M["headers"], run["id"])["verification_state"] == "failed"
    r = run_action(client, W, run["id"], "usage",
                   {"usage": json.loads(USAGE_81)})
    assert r.status_code == 200, r.text
    body = assert_run(r.json())
    assert body["verification_state"] == "pending"
    assert body["verification_error"] is None
    assert body["cost_reported_usd"] == pytest.approx(0.01145, abs=1e-8)
    assert body["cost_usd"] == pytest.approx(0.01145, abs=1e-8)
    got = get_run(client, M["headers"], run["id"])
    assert len(got["generations"]) == 4
    ev = events_of(client, M["headers"], ticket)
    cv = [e for e in ev if e["kind"] == "cost_verified"]
    assert len(cv) == 1


def test_ac_61_e_late_call_never_touches_next(client, store, new_user,
                                              new_project):
    """4.3 line 63: late calls on the old run leave the new attempt alone."""
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(key="PRJ", grants={M["id"]: "member"})
    t1, r1, w1 = hold(client, A, M, P)
    at(121)
    assert sweep(store) == 1
    at(200)
    w2 = api_agent(client, A)
    r = claim(client, w2, t1)
    assert r.status_code == 201, r.text
    r2 = r.json()["run"]
    r = run_action(client, w1, r1["id"], "complete",
                   {"result_summary": "late"})
    expect_error(r, 409, "run_not_running")
    t = get_ticket(client, M["headers"], t1)
    assert t["status"] == "in_progress"
    assert t["claimant_run_id"] == r2["id"]
    assert get_run(client, M["headers"], r2["id"])["state"] == "running"
    r = run_action(client, w1, r1["id"], "usage", {"usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text
    assert get_run(client, M["headers"], r2["id"])["tokens_input"] == 0
