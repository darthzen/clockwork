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

def ticket_action(client, caller, ticket, action, body=None):
    """POST /tickets/{id}/<action> with a JSON body ({} when body is None)."""
    return client.post("/api/v1/tickets/{}/{}".format(ticket["id"], action),
                       headers=caller["headers"], json=body or {})
from datetime import timedelta
import json


def policy_ticket(client, user, project, *, check=False, verdict=True,
                  **fields):
    """A ticket with one of the four judging policies (14.10)."""
    body = {"min_tier": 2, "max_attempts": 5, "requires_verdict": verdict}
    if check:
        body["machine_check_command"] = "pytest -q"
    body.update(fields)
    return api_ticket(client, user, project, **body)


def complete(client, agent, run_id, **body):
    full = {"result_summary": "did it"}
    full.update(body)
    return run_action(client, agent, run_id, "complete", full)


def fail(client, agent, run_id, **body):
    full = {"error": "boom"}
    full.update(body)
    return run_action(client, agent, run_id, "fail", full)


# --- AC-47: complete on a run that needs a signal ---------------------------


def test_ac_47_verdict_only_complete(client, store, new_user, new_project):
    """4.4, 4.8: a verdict-only ticket completes to in_review, not done."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC47A", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = complete(client, W, run_id,
                 artifacts=[{"label": "PR", "url": "https://example.com/pr/1"}],
                 usage=LOCAL_USAGE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert list(body.keys()) == ["ticket", "run"]
    ticket = assert_ticket(body["ticket"])
    run = assert_run(body["run"])
    # ticket
    assert ticket["status"] == "in_review"
    assert ticket["status"] != "done"
    assert ticket["claimant_run_id"] == run_id
    assert ticket["completed_at"] is None
    assert ticket["attempt_count"] == 0
    # run
    assert run["state"] == "completed"
    assert run["success_claimed"] is True
    assert run["result"] is None
    assert run["result_summary"] == "did it"
    assert run["artifacts"] == [
        {"label": "PR", "url": "https://example.com/pr/1"}]
    assert run["finished_at"] == ts(FIXED + timedelta(hours=1))
    assert run["error"] is None
    assert run["release_reason"] is None
    assert run["tokens_input"] == 12500
    assert run["cost_computed_usd"] == pytest.approx(0.00875, abs=1e-8)
    assert run["check_result"] is None
    assert run["verdict"] is None
    assert run["updated_by"] == W["ref"]
    got = get_run(client, A["headers"], run_id)
    assert got["state"] == "completed"
    assert got["success_claimed"] is True
    assert got["result"] is None
    assert got["finished_at"] == ts(FIXED + timedelta(hours=1))
    assert got["cost_computed_usd"] == pytest.approx(0.00875, abs=1e-8)
    got_t = get_ticket(client, A["headers"], t)
    assert got_t["status"] == "in_review"
    assert len(got_t["runs"]) == 1
    # events
    events = events_of(client, A["headers"], t)
    kinds = [e["kind"] for e in events]
    assert kinds == ["created", "claimed", "run_completed"]
    last = assert_event(events[-1])
    assert last["run_id"] == run_id
    assert last["created_by"] == W["ref"]
    assert last["detail"] == {"status_from": "in_progress",
                              "status_to": "in_review"}


def test_ac_47_both_and_check_only_complete(client, store, new_user,
                                            new_project):
    """4.4: both and check-only tickets also complete to in_review; no
    artifacts member means the run keeps an empty list."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC47B", grants={M["id"]: "member"})
    for policy in ("both", "check_only"):
        if policy == "both":
            t = policy_ticket(client, M, proj, check=True)
        else:
            t = policy_ticket(client, M, proj, check=True, verdict=False)
        r = claim(client, W, t)
        assert r.status_code == 201, r.text
        run_id = r.json()["run"]["id"]
        clock.set_for_tests(FIXED + timedelta(hours=1))
        # no artifacts member at all
        r = complete(client, W, run_id, usage=LOCAL_USAGE)
        assert r.status_code == 200, r.text
        ticket = assert_ticket(r.json()["ticket"])
        run = assert_run(r.json()["run"])
        assert ticket["status"] == "in_review"
        assert ticket["completed_at"] is None
        assert run["result"] is None
        assert run["artifacts"] == []
        # explicit null
        t2 = policy_ticket(client, M, proj,
                           **({"check": True} if policy == "both"
                              else {"check": True, "verdict": False}))
        r = claim(client, W, t2)
        assert r.status_code == 201, r.text
        run2 = r.json()["run"]["id"]
        r = complete(client, W, run2, artifacts=None, usage=LOCAL_USAGE)
        assert r.status_code == 200, r.text
        run2b = assert_run(r.json()["run"])
        assert run2b["artifacts"] == []
        assert run2b["result"] is None
        ticket2 = assert_ticket(r.json()["ticket"])
        assert ticket2["status"] == "in_review"
        assert ticket2["completed_at"] is None


def test_ac_47_nothing_but_a_signal_closes_it(client, store, new_user,
                                              new_project):
    """4.3, 4.4: after a complete to in_review the run is closed to every
    action but usage; the ticket stays in_review forever."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    W2 = api_agent(client, A)
    proj = new_project(key="AC47C", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = complete(client, W, run_id, usage=LOCAL_USAGE)
    assert r.status_code == 200, r.text
    clock.set_for_tests(FIXED + timedelta(days=1))
    assert get_ticket(client, A["headers"], t)["status"] == "in_review"
    # another worker cannot claim (project active, ticket in_review)
    r = claim(client, W2, t)
    body = expect_error(r, 409, "ticket_not_open")
    assert body["error"]["details"] == {"status": "in_review"}
    # heartbeat on the completed run
    r = run_action(client, W, run_id, "heartbeat", {})
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "completed"}
    # complete again: 409, none of its usage is kept
    r = complete(client, W, run_id, usage={"tokens": {"input": 99}})
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "completed"}
    got = get_run(client, A["headers"], run_id)
    assert got["tokens_input"] == 12500
    events = events_of(client, A["headers"], t)
    assert [e["kind"] for e in events].count("run_completed") == 1
    # fail on it: the same 409
    r = fail(client, W, run_id)
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "completed"}
    assert got["success_claimed"] is True
    assert get_ticket(client, A["headers"], t)["attempt_count"] == 0
    # usage is accepted in every state
    r = run_action(client, W, run_id, "usage", {"usage": {"rounds": 3}})
    assert r.status_code == 200, r.text
    assert get_ticket(client, A["headers"], t)["status"] == "in_review"


def test_ac_47_the_workers_word_is_never_enough(client, store, new_user,
                                                new_project):
    """4.8 line 330 (D6): a complete body may not carry a result field."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC47D", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    extra = {"result": "passed", "passed": True, "status": "done",
             "success_claimed": True,
             "verdict": {"passed": True, "score": 100}}
    for key, value in extra.items():
        r = run_action(client, W, run_id, "complete",
                       {"result_summary": "did it", key: value})
        body = expect_error(r, 422, "validation_failed")
        assert key in named_fields(body)
        got = get_run(client, A["headers"], run_id)
        assert got["state"] == "running"
    # control
    r = complete(client, W, run_id)
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["status"] == "in_review"


def test_ac_47_complete_who(client, store, new_user, new_project):
    """5.5, 11-auth: only the run's agent may complete it."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    owner = new_user(role="owner")
    proj = new_project(key="AC47E", grants={M["id"]: "member"})
    W = api_agent(client, A)
    other_w = api_agent(client, A)
    verifier = api_agent(client, A, role="verifier")
    runner = api_agent(client, A, role="runner")
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    for caller in (other_w, verifier, runner, M, owner):
        r = complete(client, caller, run_id)
        expect_error(r, 403, "forbidden")
    none_user = new_user(role="member")
    with store.transaction("system") as tx:
        tx.insert("project_permissions",
                  {"project_id": proj["id"], "user_id": none_user["id"],
                   "role": "none"})
    r = complete(client, none_user, run_id)
    expect_error(r, 404, "not_found")
    r = complete(client, W, "00000000-0000-0000-0000-000000000000")
    expect_error(r, 404, "not_found")
    r = client.post("/api/v1/runs/{}/complete".format(run_id),
                    json={"result_summary": "did it"})
    expect_error(r, 401, "unauthenticated")
    got = get_run(client, A["headers"], run_id)
    assert got["state"] == "running"
    assert get_ticket(client, A["headers"], t)["status"] == "in_progress"
    # control
    r = complete(client, W, run_id)
    assert r.status_code == 200, r.text


def test_ac_47_complete_validation(client, store, new_user, new_project):
    """2.2 line 52, 2.10: the complete body rules, one 422 each."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC47F", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    # missing result_summary
    r = run_action(client, W, run_id, "complete", {})
    body = expect_error(r, 422, "validation_failed")
    assert "result_summary" in named_fields(body)
    # empty and blank
    for value in ("", "   "):
        r = run_action(client, W, run_id, "complete",
                       {"result_summary": value})
        body = expect_error(r, 422, "validation_failed")
        assert "result_summary" in named_fields(body)
    # too long
    r = run_action(client, W, run_id, "complete",
                   {"result_summary": "x" * 20001})
    body = expect_error(r, 422, "validation_failed")
    assert "result_summary" in named_fields(body)
    # 21 artifacts
    arts = [{"label": "a{}".format(i), "url": "https://e.com/{}".format(i)}
            for i in range(21)]
    r = run_action(client, W, run_id, "complete",
                   {"result_summary": "did it", "artifacts": arts})
    body = expect_error(r, 422, "validation_failed")
    assert "artifacts" in named_fields(body)
    # artifact without url
    r = run_action(client, W, run_id, "complete",
                   {"result_summary": "did it",
                    "artifacts": [{"label": "PR"}]})
    body = expect_error(r, 422, "validation_failed")
    assert any(f.startswith("artifacts") for f in named_fields(body))
    # blank label
    r = run_action(client, W, run_id, "complete",
                   {"result_summary": "did it",
                    "artifacts": [{"label": "", "url": "https://e.com/1"}]})
    body = expect_error(r, 422, "validation_failed")
    assert any(f.startswith("artifacts") for f in named_fields(body))
    # url too long
    r = run_action(client, W, run_id, "complete",
                   {"result_summary": "did it",
                    "artifacts": [{"label": "PR", "url": "https://e.com/" +
                                    "x" * 1990}]})
    body = expect_error(r, 422, "validation_failed")
    assert any(f.startswith("artifacts") for f in named_fields(body))
    # third key in an artifact
    r = run_action(client, W, run_id, "complete",
                   {"result_summary": "did it",
                    "artifacts": [{"label": "PR", "url": "https://e.com/1",
                                   "size": 3}]})
    body = expect_error(r, 422, "validation_failed")
    assert any(f.startswith("artifacts") for f in named_fields(body))
    # artifacts not a list
    r = run_action(client, W, run_id, "complete",
                   {"result_summary": "did it", "artifacts": "x"})
    body = expect_error(r, 422, "validation_failed")
    assert "artifacts" in named_fields(body)
    # usage with an unknown field
    r = run_action(client, W, run_id, "complete",
                   {"result_summary": "did it", "usage": {"bogus": 1}})
    body = expect_error(r, 422, "validation_failed")
    assert "usage.bogus" in named_fields(body)
    # the run kept nothing
    got = get_run(client, A["headers"], run_id)
    assert got["state"] == "running"
    assert got["tokens_input"] == 0
    # control: the maximum valid body
    arts = [{"label": "a{}".format(i), "url": "https://e.com/{}".format(i)}
            for i in range(20)]
    r = run_action(client, W, run_id, "complete",
                   {"result_summary": "x" * 20000, "artifacts": arts,
                    "usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text


def test_ac_47_openrouter_complete(client, store, new_user, new_project):
    """8.5: leaving running runs the roll-up; no usage is failed, USAGE_81
    is pending."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = openrouter_worker(client, A)
    proj = new_project(key="AC47G", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = complete(client, W, run_id)
    assert r.status_code == 200, r.text
    run = assert_run(r.json()["run"])
    assert run["verification_state"] == "failed"
    events = events_of(client, A["headers"], t)
    kinds = [e["kind"] for e in events]
    assert kinds == ["created", "claimed", "cost_verified", "run_completed"]
    # a second ticket, complete with USAGE_81
    t2 = policy_ticket(client, M, proj)
    r = claim(client, W, t2)
    assert r.status_code == 201, r.text
    run2 = r.json()["run"]["id"]
    r = complete(client, W, run2, usage=json.loads(USAGE_81))
    assert r.status_code == 200, r.text
    run2b = assert_run(r.json()["run"])
    assert run2b["verification_state"] == "pending"
    assert run2b["cost_reported_usd"] == pytest.approx(0.01145, abs=1e-8)
    got = get_run(client, A["headers"], run2)
    assert len(got["generations"]) == 4
    events = events_of(client, A["headers"], t2)
    kinds = [e["kind"] for e in events]
    assert kinds == ["created", "claimed", "run_completed"]


def test_ac_47_paused_and_archived_projects(client, store, new_user,
                                            new_project):
    """4.7 lines 305-307: runs in a paused or archived project can still
    complete."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj1 = new_project(key="AC47H1", grants={M["id"]: "member"})
    proj2 = new_project(key="AC47H2", grants={M["id"]: "member"})
    t1 = policy_ticket(client, M, proj1)
    t2 = policy_ticket(client, M, proj2)
    r = claim(client, W, t1)
    assert r.status_code == 201, r.text
    run1 = r.json()["run"]["id"]
    r = claim(client, W, t2)
    assert r.status_code == 201, r.text
    run2 = r.json()["run"]["id"]
    r = client.patch("/api/v1/projects/{}".format(proj1["id"]),
                     headers=A["headers"], json={"status": "paused"})
    assert r.status_code == 200, r.text
    r = client.patch("/api/v1/projects/{}".format(proj2["id"]),
                     headers=A["headers"], json={"status": "archived"})
    assert r.status_code == 200, r.text
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = complete(client, W, run1)
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["status"] == "in_review"
    r = complete(client, W, run2)
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["status"] == "in_review"


# --- AC-48: complete on a run that requires neither signal ------------------


def test_ac_48_neither_complete_is_done(client, store, new_user, new_project):
    """4.4: no signal required means complete closes the ticket at once."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    W2 = api_agent(client, A)
    proj = new_project(key="AC48A", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, verdict=False)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = complete(client, W, run_id, usage=LOCAL_USAGE)
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json()["ticket"])
    run = assert_run(r.json()["run"])
    assert ticket["status"] == "done"
    assert ticket["completed_at"] == ts(FIXED + timedelta(hours=1))
    assert ticket["claimant_run_id"] == run_id
    assert ticket["attempt_count"] == 0
    assert run["state"] == "completed"
    assert run["result"] == "passed"
    assert run["success_claimed"] is True
    events = events_of(client, A["headers"], t)
    kinds = [e["kind"] for e in events]
    assert kinds == ["created", "claimed", "run_completed"]
    last = assert_event(events[-1])
    assert last["detail"] == {"status_from": "in_progress",
                              "status_to": "done"}
    # a claim on it: 409 (project active, ticket done)
    r = claim(client, W2, t)
    body = expect_error(r, 409, "ticket_not_open")
    assert body["error"]["details"] == {"status": "done"}


def test_ac_48_any_signal_keeps_it_in_review(client, store, new_user,
                                             new_project):
    """4.4 counter-proof: each of the three policies that require a signal
    stays in_review after complete."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC48B", grants={M["id"]: "member"})
    for kwargs in ({"verdict": True},
                   {"check": True, "verdict": False},
                   {"check": True, "verdict": True}):
        t = policy_ticket(client, M, proj, **kwargs)
        r = claim(client, W, t)
        assert r.status_code == 201, r.text
        run_id = r.json()["run"]["id"]
        clock.set_for_tests(FIXED + timedelta(hours=1))
        r = complete(client, W, run_id)
        assert r.status_code == 200, r.text
        ticket = assert_ticket(r.json()["ticket"])
        run = assert_run(r.json()["run"])
        assert ticket["status"] != "done"
        assert ticket["status"] == "in_review"
        assert ticket["completed_at"] is None
        assert run["result"] is None


def test_ac_48_the_run_copy_decides(client, store, new_user, new_project):
    """4.4 lines 67-71: the run judges by its own copy, not the ticket's
    value today."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC48C", grants={M["id"]: "member"})
    # verdict-only, then relaxed: the run copied verdict
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = client.patch("/api/v1/tickets/{}".format(t["id"]),
                     headers=M["headers"],
                     json={"requires_verdict": False})
    assert r.status_code == 200, r.text
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = complete(client, W, run_id)
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["status"] == "in_review"
    # neither, then tightened: the run copied neither
    t2 = policy_ticket(client, M, proj, verdict=False)
    r = claim(client, W, t2)
    assert r.status_code == 201, r.text
    run2 = r.json()["run"]["id"]
    r = client.patch("/api/v1/tickets/{}".format(t2["id"]),
                     headers=M["headers"],
                     json={"requires_verdict": True,
                           "machine_check_command": "pytest -q"})
    assert r.status_code == 200, r.text
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = complete(client, W, run2)
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["status"] == "done"


def test_ac_48_agent_created_ticket_needs_a_verdict(client, store, new_user,
                                                    new_project):
    """4.8 lines 329-332: an agent-created ticket is verdict-required
    whatever the request says."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    W2 = api_agent(client, A)
    proj = new_project(key="AC48D", grants={M["id"]: "member"})
    r = client.post("/api/v1/projects/{}/tickets".format(proj["id"]),
                    headers=W["headers"],
                    json={"title": "Agent work",
                          "acceptance_criteria": "it works",
                          "requires_verdict": False,
                          "min_tier": 2, "max_attempts": 5})
    assert r.status_code == 201, r.text
    t = assert_ticket(r.json())
    assert t["requires_verdict"] is True
    r = claim(client, W2, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = complete(client, W2, run_id)
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "in_review"
    assert ticket["status"] != "done"


def test_ac_48_completion_satisfies_a_dependency(client, store, new_user,
                                                 new_project):
    """D20: a done dependency makes the dependent ticket ready."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    W2 = api_agent(client, A)
    proj = new_project(key="AC48E", grants={M["id"]: "member"})
    t1 = policy_ticket(client, M, proj, verdict=False)
    t2 = policy_ticket(client, M, proj, verdict=False,
                       depends_on=[t1["id"]])
    r = claim(client, W2, t2)
    body = expect_error(r, 409, "dependencies_unmet")
    assert body["error"]["details"] == {"unmet": [t1["ref"]]}
    r = claim(client, W, t1)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = complete(client, W, run_id)
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["status"] == "done"
    got = get_ticket(client, A["headers"], t2)
    assert got["ready"] is True
    r = claim(client, W2, t2)
    assert r.status_code == 201, r.text


# --- AC-52: fail ------------------------------------------------------------


def test_ac_52_verdict_only_fail(client, store, new_user, new_project):
    """4.4: a fail on a verdict-only ticket is a counted failure back to
    open."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC52A", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = fail(client, W, run_id, error="tests do not compile",
             result_summary="half done", usage=LOCAL_USAGE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert list(body.keys()) == ["ticket", "run"]
    run = assert_run(body["run"])
    assert run["state"] == "failed"
    assert run["success_claimed"] is False
    assert run["error"] == "tests do not compile"
    assert run["result_summary"] == "half done"
    assert run["result"] is None
    assert run["finished_at"] == ts(FIXED + timedelta(hours=1))
    assert run["tokens_input"] == 12500
    assert run["cost_usd"] == pytest.approx(0.00875, abs=1e-8)
    ticket = assert_ticket(body["ticket"])
    assert ticket["status"] == "open"
    assert ticket["claimant_run_id"] is None
    assert ticket["attempt_count"] == 1
    assert ticket["timeout_count"] == 0
    assert ticket["min_tier"] == 2
    assert ticket["completed_at"] is None
    events = events_of(client, A["headers"], t)
    kinds = [e["kind"] for e in events]
    assert kinds == ["created", "claimed", "run_failed"]
    last = assert_event(events[-1])
    assert last["run_id"] == run_id
    assert last["created_by"] == W["ref"]
    assert last["detail"] == {"error": "tests do not compile",
                              "status_from": "in_progress",
                              "status_to": "open",
                              "attempt_count": 1}
    assert "escalated" not in kinds
    # a fresh claim gives a new run; the failed one is listed first
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    new_run = r.json()["run"]["id"]
    assert new_run != run_id
    got = get_ticket(client, A["headers"], t)
    assert len(got["runs"]) == 2
    assert got["runs"][0]["id"] == run_id
    assert got["runs"][0]["state"] == "failed"


def test_ac_52_fail_counts(client, store, new_user, new_project):
    """4.4: each counted failure raises attempt_count; a release does not
    count."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC52B", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    for expected in (1, 2, 3):
        r = claim(client, W, t)
        assert r.status_code == 201, r.text
        run_id = r.json()["run"]["id"]
        r = fail(client, W, run_id)
        assert r.status_code == 200, r.text
        ticket = assert_ticket(r.json()["ticket"])
        assert ticket["attempt_count"] == expected
        assert ticket["status"] == "open"
        assert ticket["min_tier"] == 2
    events = events_of(client, A["headers"], t)
    failed = [e for e in events if e["kind"] == "run_failed"]
    assert [e["detail"]["attempt_count"] for e in failed] == [1, 2, 3]
    # a release is not a counted failure
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, W, run_id, "release", {})
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["attempt_count"] == 3
    # the fourth failure
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = fail(client, W, run_id)
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["attempt_count"] == 4
    events = events_of(client, A["headers"], t)
    failed = [e for e in events if e["kind"] == "run_failed"]
    assert [e["detail"]["attempt_count"] for e in failed] == [1, 2, 3, 4]


def test_ac_52_fail_counts_once(client, store, new_user, new_project):
    """4.3: a failed run answers 409 to a second fail and to a complete;
    nothing is changed."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC52C", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = fail(client, W, run_id, error="tests do not compile",
             result_summary="half done", usage=LOCAL_USAGE)
    assert r.status_code == 200, r.text
    r = fail(client, W, run_id, usage={"tokens": {"input": 99}})
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "failed"}
    got_t = get_ticket(client, A["headers"], t)
    assert got_t["attempt_count"] == 1
    got = get_run(client, A["headers"], run_id)
    assert got["tokens_input"] == 12500
    events = events_of(client, A["headers"], t)
    assert [e["kind"] for e in events].count("run_failed") == 1
    # complete on the failed run: the same 409
    r = complete(client, W, run_id)
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "failed"}
    got = get_run(client, A["headers"], run_id)
    assert got["success_claimed"] is False
    assert got_t["status"] == "open"


def test_ac_52_fail_without_result_summary(client, store, new_user,
                                           new_project):
    """5.5 line 158: result_summary is optional on a fail."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC52D", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = fail(client, W, run_id)
    assert r.status_code == 200, r.text
    assert r.json()["run"]["result_summary"] is None
    t2 = policy_ticket(client, M, proj)
    r = claim(client, W, t2)
    assert r.status_code == 201, r.text
    run2 = r.json()["run"]["id"]
    r = fail(client, W, run2, result_summary=None)
    assert r.status_code == 200, r.text
    assert r.json()["run"]["result_summary"] is None


def test_ac_52_fail_ignores_the_policy(client, store, new_user,
                                       new_project):
    """4.4: a fail is a counted failure even on a neither ticket."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC52E", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, verdict=False)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = fail(client, W, run_id)
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "open"
    assert ticket["attempt_count"] == 1
    run = assert_run(r.json()["run"])
    assert run["result"] is None


def test_ac_52_fail_who(client, store, new_user, new_project):
    """5.5, 11-auth: only the run's agent may fail it."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    owner = new_user(role="owner")
    proj = new_project(key="AC52F", grants={M["id"]: "member"})
    W = api_agent(client, A)
    other_w = api_agent(client, A)
    verifier = api_agent(client, A, role="verifier")
    runner = api_agent(client, A, role="runner")
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    for caller in (other_w, verifier, runner, M, owner):
        r = fail(client, caller, run_id)
        expect_error(r, 403, "forbidden")
        assert get_ticket(client, A["headers"], t)["attempt_count"] == 0
    none_user = new_user(role="member")
    with store.transaction("system") as tx:
        tx.insert("project_permissions",
                  {"project_id": proj["id"], "user_id": none_user["id"],
                   "role": "none"})
    r = fail(client, none_user, run_id)
    expect_error(r, 404, "not_found")
    r = fail(client, W, "00000000-0000-0000-0000-000000000000")
    expect_error(r, 404, "not_found")
    r = client.post("/api/v1/runs/{}/fail".format(run_id), json={"error": "e"})
    expect_error(r, 401, "unauthenticated")
    got = get_run(client, A["headers"], run_id)
    assert got["state"] == "running"
    assert get_ticket(client, A["headers"], t)["attempt_count"] == 0
    # control
    r = fail(client, W, run_id)
    assert r.status_code == 200, r.text


def test_ac_52_fail_validation(client, store, new_user, new_project):
    """2.2 line 52, 2.10: the fail body rules, one 422 each."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC52G", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    # missing error
    r = run_action(client, W, run_id, "fail", {})
    body = expect_error(r, 422, "validation_failed")
    assert "error" in named_fields(body)
    # empty and blank
    for value in ("", "   "):
        r = run_action(client, W, run_id, "fail", {"error": value})
        body = expect_error(r, 422, "validation_failed")
        assert "error" in named_fields(body)
    # too long
    r = run_action(client, W, run_id, "fail", {"error": "x" * 4001})
    body = expect_error(r, 422, "validation_failed")
    assert "error" in named_fields(body)
    # result_summary empty
    r = run_action(client, W, run_id, "fail",
                   {"error": "boom", "result_summary": ""})
    body = expect_error(r, 422, "validation_failed")
    assert "result_summary" in named_fields(body)
    # result_summary too long
    r = run_action(client, W, run_id, "fail",
                   {"error": "boom", "result_summary": "x" * 20001})
    body = expect_error(r, 422, "validation_failed")
    assert "result_summary" in named_fields(body)
    # usage with an unknown field
    r = run_action(client, W, run_id, "fail",
                   {"error": "boom", "usage": {"bogus": 1}})
    body = expect_error(r, 422, "validation_failed")
    assert "usage.bogus" in named_fields(body)
    # an unknown field
    r = run_action(client, W, run_id, "fail",
                   {"error": "boom", "mystery": 1})
    body = expect_error(r, 422, "validation_failed")
    assert "mystery" in named_fields(body)
    assert get_ticket(client, A["headers"], t)["attempt_count"] == 0
    # control: a 4000 character error is the maximum
    r = run_action(client, W, run_id, "fail", {"error": "x" * 4000})
    assert r.status_code == 200, r.text


def test_ac_52_openrouter_fail(client, store, new_user, new_project):
    """8.5: an openrouter run failed with no usage is verification failed."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = openrouter_worker(client, A)
    proj = new_project(key="AC52H", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = fail(client, W, run_id)
    assert r.status_code == 200, r.text
    run = assert_run(r.json()["run"])
    assert run["verification_state"] == "failed"
    events = events_of(client, A["headers"], t)
    kinds = [e["kind"] for e in events]
    assert kinds == ["created", "claimed", "cost_verified", "run_failed"]


def test_ac_52_archived_project_fail(client, store, new_user, new_project):
    """4.7: a fail in an archived project still counts."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC52I", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    # the project is archived while the run holds the ticket (4.7)
    r = client.patch("/api/v1/projects/{}".format(proj["id"]),
                     headers=A["headers"], json={"status": "archived"})
    assert r.status_code == 200, r.text
    r = fail(client, W, run_id)
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["attempt_count"] == 1
    assert ticket["status"] == "open"


def check(client, caller, run_id, exit_code=0, **body):
    """POST /runs/{id}/check-result."""
    full = {"exit_code": exit_code}
    full.update(body)
    return run_action(client, caller, run_id, "check-result", full)


def verdict(client, caller, run_id, passed=True, score=90, **body):
    """POST /runs/{id}/verdict."""
    full = {"passed": passed, "score": score}
    full.update(body)
    return run_action(client, caller, run_id, "verdict", full)


def in_review(client, worker, ticket):
    """Claim and complete a ticket; return the run's id."""
    r = claim(client, worker, ticket)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = complete(client, worker, run_id)
    assert r.status_code == 200, r.text
    return run_id


# --- AC-49: a passing verdict closes a run without a machine check ----------


def test_ac_49_passing_verdict_closes(client, store, new_user, new_project):
    """4.4: a verdict-only ticket is closed by a passing verdict alone."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC49A", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = complete(client, W, run_id)
    assert r.status_code == 200, r.text
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = verdict(client, V, run_id, passed=True, score=87.5,
                notes="meets all criteria")
    assert r.status_code == 201, r.text
    body = r.json()
    assert list(body.keys()) == ["verdict", "ticket", "run"]
    v = assert_verdict(body["verdict"])
    assert v["run_id"] == run_id
    assert v["passed"] is True
    assert v["score"] == 87.5
    assert v["notes"] == "meets all criteria"
    assert v["created_by"] == V["ref"]
    assert v["created_at"] == ts(FIXED + timedelta(hours=2))
    ticket = assert_ticket(body["ticket"])
    assert ticket["status"] == "done"
    assert ticket["completed_at"] == ts(FIXED + timedelta(hours=2))
    assert ticket["claimant_run_id"] == run_id
    assert ticket["attempt_count"] == 0
    assert ticket["min_tier"] == 2
    run = assert_run(body["run"])
    assert run["state"] == "completed"
    assert run["result"] == "passed"
    assert run["finished_at"] == ts(FIXED + timedelta(hours=1))
    assert run["verdict"] == v
    assert run["check_result"] is None
    got = get_run(client, A["headers"], run_id)
    assert got["verdict"] == v
    assert got["check_result"] is None
    assert got["result"] == "passed"
    events = events_of(client, A["headers"], t)
    assert [e["kind"] for e in events] == ["created", "claimed",
                                           "run_completed",
                                           "verdict_recorded"]
    last = assert_event(events[-1])
    assert last["run_id"] == run_id
    assert last["created_by"] == V["ref"]
    assert last["detail"] == {"verdict_id": v["id"], "passed": True,
                              "score": 87.5, "status_from": "in_review",
                              "status_to": "done", "attempt_count": 0}


def test_ac_49_a_person_may_judge(client, store, new_user, new_project):
    """11.4: a member records a verdict; created_by is the person."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC49B", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = verdict(client, M, run_id, passed=True)
    assert r.status_code == 201, r.text
    body = r.json()
    assert list(body.keys()) == ["verdict", "ticket", "run"]
    v = assert_verdict(body["verdict"])
    assert v["created_by"] == M["ref"]
    assert v["passed"] is True
    assert assert_ticket(body["ticket"])["status"] == "done"
    assert assert_run(body["run"])["result"] == "passed"


def test_ac_49_score_never_decides(client, store, new_user, new_project):
    """3.11 line 446: passed decides, score is extra information."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC49C", grants={M["id"]: "member"})
    # passed true with score 0 still closes
    t = policy_ticket(client, M, proj)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = verdict(client, V, run_id, passed=True, score=0)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "done"
    # notes absent and null both store ""
    t2 = policy_ticket(client, M, proj)
    run2 = in_review(client, W, t2)
    r = verdict(client, V, run2, passed=True)
    assert r.status_code == 201, r.text
    assert assert_verdict(r.json()["verdict"])["notes"] == ""
    t3 = policy_ticket(client, M, proj)
    run3 = in_review(client, W, t3)
    r = verdict(client, V, run3, passed=True, notes=None)
    assert r.status_code == 201, r.text
    assert assert_verdict(r.json()["verdict"])["notes"] == ""
    # score 100 is accepted
    t4 = policy_ticket(client, M, proj)
    run4 = in_review(client, W, t4)
    r = verdict(client, V, run4, passed=True, score=100)
    assert r.status_code == 201, r.text
    assert assert_verdict(r.json()["verdict"])["score"] == 100


def test_ac_49_verdict_validation(client, store, new_user, new_project):
    """5.6 line 209, 2.10: the verdict body rules, one 422 each."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC49D", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    run_id = in_review(client, W, t)
    # no passed (names passed)
    r = run_action(client, V, run_id, "verdict", {"score": 50})
    body = expect_error(r, 422, "validation_failed")
    assert "passed" in named_fields(body)
    # passed null
    r = run_action(client, V, run_id, "verdict",
                   {"passed": None, "score": 50})
    body = expect_error(r, 422, "validation_failed")
    assert "passed" in named_fields(body)
    # passed "true"
    r = run_action(client, V, run_id, "verdict",
                   {"passed": "true", "score": 50})
    body = expect_error(r, 422, "validation_failed")
    assert "passed" in named_fields(body)
    # passed 1
    r = run_action(client, V, run_id, "verdict",
                   {"passed": 1, "score": 50})
    body = expect_error(r, 422, "validation_failed")
    assert "passed" in named_fields(body)
    # score -0.1
    r = run_action(client, V, run_id, "verdict",
                   {"passed": True, "score": -0.1})
    body = expect_error(r, 422, "validation_failed")
    assert "score" in named_fields(body)
    # score 100.1
    r = run_action(client, V, run_id, "verdict",
                   {"passed": True, "score": 100.1})
    body = expect_error(r, 422, "validation_failed")
    assert "score" in named_fields(body)
    # notes of 4001 characters
    r = run_action(client, V, run_id, "verdict",
                   {"passed": True, "score": 50, "notes": "x" * 4001})
    body = expect_error(r, 422, "validation_failed")
    assert "notes" in named_fields(body)
    # unknown fields: the request names no verifier
    r = run_action(client, V, run_id, "verdict",
                   {"passed": True, "score": 50, "verifier_id": "a"})
    body = expect_error(r, 422, "validation_failed")
    assert "verifier_id" in named_fields(body)
    r = run_action(client, V, run_id, "verdict",
                   {"passed": True, "score": 50, "created_by": V["ref"]})
    body = expect_error(r, 422, "validation_failed")
    assert "created_by" in named_fields(body)
    # the run is untouched and the ticket in_review
    got = get_run(client, A["headers"], run_id)
    assert got["verdict"] is None
    assert got["check_result"] is None
    assert got["result"] is None
    assert got["state"] == "completed"
    assert get_ticket(client, A["headers"], t)["status"] == "in_review"
    # control
    r = verdict(client, V, run_id, passed=True)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "done"


def test_ac_49_verdict_who(client, store, new_user, new_project):
    """11.4, 2.7, 4.7: who may send a verdict, and archived projects."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    viewer = new_user(role="member")
    none_user = new_user(role="member")
    proj = new_project(key="AC49E", grants={M["id"]: "member",
                                            viewer["id"]: "viewer",
                                            none_user["id"]: "none"})
    t = policy_ticket(client, M, proj)
    run_id = in_review(client, W, t)
    # a project viewer: 403 forbidden
    r = verdict(client, viewer, run_id, passed=True)
    body = expect_error(r, 403, "forbidden")
    assert body["error"]["details"] is None
    # a none grant: 404
    r = verdict(client, none_user, run_id, passed=True)
    expect_error(r, 404, "not_found")
    # an unknown run id: 404
    r = verdict(client, V, "00000000-0000-0000-0000-000000000000",
                passed=True)
    expect_error(r, 404, "not_found")
    # no token: 401
    r = client.post("/api/v1/runs/{}/verdict".format(run_id),
                    json={"passed": True, "score": 90})
    expect_error(r, 401, "unauthenticated")
    # the run is untouched after each
    got = get_run(client, A["headers"], run_id)
    assert got["verdict"] is None
    assert got["result"] is None
    assert got["state"] == "completed"
    assert get_ticket(client, A["headers"], t)["status"] == "in_review"
    # control
    r = verdict(client, V, run_id, passed=True)
    assert r.status_code == 201, r.text
    # an archived project: the verdict still lands and closes
    proj2 = new_project(key="AC49E2", grants={M["id"]: "member"})
    t2 = policy_ticket(client, M, proj2)
    run2 = in_review(client, W, t2)
    r = client.patch("/api/v1/projects/{}".format(proj2["id"]),
                     headers=A["headers"], json={"status": "archived"})
    assert r.status_code == 200, r.text
    r = verdict(client, V, run2, passed=True)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "done"


# --- AC-50: both signals required -------------------------------------------


def test_ac_50_check_first(client, store, new_user, new_project):
    """4.4: the passing check alone leaves it in_review; the verdict closes."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC50A", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = check(client, R, run_id, exit_code=0)
    assert r.status_code == 201, r.text
    body = r.json()
    assert list(body.keys()) == ["check_result", "ticket", "run"]
    c = assert_check_result(body["check_result"])
    assert c["run_id"] == run_id
    assert c["passed"] is True
    assert c["exit_code"] == 0
    assert c["created_by"] == R["ref"]
    assert assert_ticket(body["ticket"])["status"] == "in_review"
    assert assert_ticket(body["ticket"])["completed_at"] is None
    assert assert_run(body["run"])["result"] is None
    assert body["run"]["check_result"] == c
    events = events_of(client, A["headers"], t)
    kinds = [e["kind"] for e in events]
    assert kinds == ["created", "claimed", "run_completed",
                     "check_recorded"]
    ev = assert_event(events[-1])
    assert ev["detail"] == {"check_result_id": c["id"], "passed": True,
                            "status_from": "in_review",
                            "status_to": "in_review", "attempt_count": 0}
    # the verdict closes it, at the verdict's time
    clock.set_for_tests(FIXED + timedelta(hours=3))
    r = verdict(client, V, run_id, passed=True)
    assert r.status_code == 201, r.text
    body = r.json()
    ticket = assert_ticket(body["ticket"])
    assert ticket["status"] == "done"
    assert ticket["completed_at"] == ts(FIXED + timedelta(hours=3))
    assert assert_run(body["run"])["result"] == "passed"
    kinds = [e["kind"] for e in events_of(client, A["headers"], t)]
    assert kinds == ["created", "claimed", "run_completed",
                     "check_recorded", "verdict_recorded"]


def test_ac_50_verdict_first(client, store, new_user, new_project):
    """4.4: the passing verdict alone leaves it in_review; the check closes."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC50B", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = verdict(client, V, run_id, passed=True)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "in_review"
    assert assert_run(r.json()["run"])["result"] is None
    clock.set_for_tests(FIXED + timedelta(hours=3))
    r = check(client, R, run_id, exit_code=0)
    assert r.status_code == 201, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "done"
    assert ticket["completed_at"] == ts(FIXED + timedelta(hours=3))
    assert assert_run(r.json()["run"])["result"] == "passed"
    events = events_of(client, A["headers"], t)
    ev = assert_event(events[-1])
    assert ev["kind"] == "check_recorded"
    assert ev["detail"]["status_to"] == "done"


def test_ac_50_check_only_closes(client, store, new_user, new_project):
    """4.4: a check-only ticket is closed by the passing check alone."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    proj = new_project(key="AC50C", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True, verdict=False)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = check(client, R, run_id, exit_code=0)
    assert r.status_code == 201, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "done"
    assert ticket["completed_at"] == ts(FIXED + timedelta(hours=2))
    run = assert_run(r.json()["run"])
    assert run["result"] == "passed"
    assert run["verdict"] is None


def test_ac_50_an_unrequired_verdict_counts(client, store, new_user,
                                           new_project):
    """4.4 lines 82-83: a verdict on a run that does not require one counts
    like a required one."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC50D", grants={M["id"]: "member"})
    # a passing unrequired verdict does not close; the check still must pass
    t = policy_ticket(client, M, proj, check=True, verdict=False)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = verdict(client, V, run_id, passed=True)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "in_review"
    r = check(client, R, run_id, exit_code=0)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "done"
    # a failing unrequired verdict rejects, like a required one
    t2 = policy_ticket(client, M, proj, check=True, verdict=False)
    run2 = in_review(client, W, t2)
    r = verdict(client, V, run2, passed=False)
    assert r.status_code == 201, r.text
    body = r.json()
    assert assert_run(body["run"])["result"] == "rejected"
    ticket = assert_ticket(body["ticket"])
    assert ticket["status"] == "open"
    assert ticket["attempt_count"] == 1
    assert ticket["claimant_run_id"] is None


# --- AC-51: a failing signal rejects the run --------------------------------


def test_ac_51_failing_verdict_rejects(client, store, new_user, new_project):
    """4.4: a failing verdict rejects the run and reopens the ticket."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC51A", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = verdict(client, V, run_id, passed=False, score=100,
                notes="criterion 2 is not met")
    assert r.status_code == 201, r.text
    body = r.json()
    v = assert_verdict(body["verdict"])
    assert v["passed"] is False
    run = assert_run(body["run"])
    assert run["result"] == "rejected"
    assert run["state"] == "completed"
    ticket = assert_ticket(body["ticket"])
    assert ticket["status"] == "open"
    assert ticket["claimant_run_id"] is None
    assert ticket["attempt_count"] == 1
    assert ticket["completed_at"] is None
    events = events_of(client, A["headers"], t)
    ev = assert_event(events[-1])
    assert ev["kind"] == "verdict_recorded"
    assert ev["detail"] == {"verdict_id": v["id"], "passed": False,
                            "score": 100, "status_from": "in_review",
                            "status_to": "open", "attempt_count": 1}
    # a further signal for that run: 409 not_in_review
    r = verdict(client, V, run_id, passed=True)
    body = expect_error(r, 409, "not_in_review")
    assert body["error"]["details"] == {"status": "open"}
    r = verdict(client, M, run_id, passed=True)
    body = expect_error(r, 409, "not_in_review")
    assert body["error"]["details"] == {"status": "open"}
    assert get_ticket(client, A["headers"], t)["attempt_count"] == 1
    # the notes are what the next attempt reads (12.1 line 15)
    got = get_ticket(client, A["headers"], t)
    assert got["runs"][0]["verdict"]["notes"] == "criterion 2 is not met"


def test_ac_51_failing_check_rejects(client, store, new_user, new_project):
    """4.4, rule 3 before rule 4: a failing check rejects the run."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC51B", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = check(client, R, run_id, exit_code=1)
    assert r.status_code == 201, r.text
    body = r.json()
    assert assert_check_result(body["check_result"])["passed"] is False
    assert assert_run(body["run"])["result"] == "rejected"
    ticket = assert_ticket(body["ticket"])
    assert ticket["status"] == "open"
    assert ticket["attempt_count"] == 1
    ev = assert_event(events_of(client, A["headers"], t)[-1])
    assert ev["kind"] == "check_recorded"
    assert ev["detail"]["passed"] is False
    assert ev["detail"]["status_to"] == "open"
    assert ev["detail"]["attempt_count"] == 1
    # the verdict now: not_in_review, and the run has no verdict
    r = verdict(client, V, run_id, passed=True)
    body = expect_error(r, 409, "not_in_review")
    assert body["error"]["details"] == {"status": "open"}
    assert get_run(client, A["headers"], run_id)["verdict"] is None
    # a second check: not_in_review, NOT check_exists
    r = check(client, R, run_id, exit_code=1)
    body = expect_error(r, 409, "not_in_review")
    assert body["error"]["details"] == {"status": "open"}
    assert get_ticket(client, A["headers"], t)["attempt_count"] == 1


def test_ac_51_one_failure_counts_once(client, store, new_user, new_project):
    """4.4: the first failing signal rejects; later ones are refused."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC51C", grants={M["id"]: "member"})
    # passing check, then failing verdict
    t = policy_ticket(client, M, proj, check=True)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = check(client, R, run_id, exit_code=0)
    assert r.status_code == 201, r.text
    r = verdict(client, V, run_id, passed=False)
    assert r.status_code == 201, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["attempt_count"] == 1
    assert ticket["status"] == "open"
    # passing verdict, then failing check
    t2 = policy_ticket(client, M, proj, check=True)
    run2 = in_review(client, W, t2)
    r = verdict(client, V, run2, passed=True)
    assert r.status_code == 201, r.text
    r = check(client, R, run2, exit_code=1)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["attempt_count"] == 1
    # fail on the rejected run: 409 run_not_running
    r = fail(client, W, run2)
    body = expect_error(r, 409, "run_not_running")
    assert body["error"]["details"] == {"state": "completed"}
    assert get_ticket(client, A["headers"], t2)["attempt_count"] == 1


def test_ac_51_an_old_run_can_never_be_judged_again(client, store, new_user,
                                                    new_project):
    """4.4: after a rejection a new run is the claimant; the old one is
    closed to signals."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC51D", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    r1 = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = complete(client, W, r1)
    assert r.status_code == 200, r.text
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = verdict(client, V, r1, passed=False)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "open"
    # W claims again and completes: run R2
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    r2 = r.json()["run"]["id"]
    clock.set_for_tests(FIXED + timedelta(hours=3))
    r = complete(client, W, r2)
    assert r.status_code == 200, r.text
    got = get_ticket(client, A["headers"], t)
    assert got["status"] == "in_review"
    assert got["claimant_run_id"] == r2
    assert got["attempt_count"] == 1
    # signals on R1: not_in_review with the ticket's current status
    r = check(client, R, r1, exit_code=0)
    body = expect_error(r, 409, "not_in_review")
    assert body["error"]["details"] == {"status": "in_review"}
    r = verdict(client, V, r1, passed=True)
    body = expect_error(r, 409, "not_in_review")
    assert body["error"]["details"] == {"status": "in_review"}
    # the ticket is untouched; R1 has no check result; R2 has no result
    got = get_ticket(client, A["headers"], t)
    assert got["claimant_run_id"] == r2
    assert got["attempt_count"] == 1
    assert get_run(client, A["headers"], r1)["check_result"] is None
    assert get_run(client, A["headers"], r2)["result"] is None
    # a passing check and a passing verdict on R2: done
    clock.set_for_tests(FIXED + timedelta(hours=4))
    r = check(client, R, r2, exit_code=0)
    assert r.status_code == 201, r.text
    r = verdict(client, V, r2, passed=True)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "done"
    assert get_run(client, A["headers"], r1)["result"] == "rejected"
    assert get_run(client, A["headers"], r2)["result"] == "passed"


def test_ac_51_every_other_not_in_review(client, store, new_user,
                                         new_project):
    """4.4 rule 3: every other way a run is not the claimant of an
    in_review ticket answers 409 not_in_review with the current status."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    W2 = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC51E", grants={M["id"]: "member"})

    def both_ticket():
        return policy_ticket(client, M, proj, check=True)

    def claim_complete(ticket, worker=W):
        r = claim(client, worker, ticket)
        assert r.status_code == 201, r.text
        rid = r.json()["run"]["id"]
        r = complete(client, worker, rid)
        assert r.status_code == 200, r.text
        return rid

    def signals_refused(run_id, status):
        r = verdict(client, V, run_id, passed=True)
        body = expect_error(r, 409, "not_in_review")
        assert body["error"]["details"] == {"status": status}
        r = check(client, R, run_id, exit_code=0)
        body = expect_error(r, 409, "not_in_review")
        assert body["error"]["details"] == {"status": status}

    # control: a signal on a run that IS in review answers 201
    t0 = both_ticket()
    run0 = claim_complete(t0)
    r = check(client, R, run0, exit_code=0)
    assert r.status_code == 201, r.text

    # the run is still running (ticket in_progress): a verdict and a check
    # on a running run answer 409 not_in_review (4.4 rule 3; rule 2 never
    # fires for a role that may record that signal)
    t1 = both_ticket()
    r = claim(client, W, t1)
    assert r.status_code == 201, r.text
    run1 = r.json()["run"]["id"]
    signals_refused(run1, "in_progress")

    # the run was released (ticket open)
    t2 = both_ticket()
    r = claim(client, W, t2)
    assert r.status_code == 201, r.text
    run2 = r.json()["run"]["id"]
    r = run_action(client, W, run2, "release", {"reason": "stalled"})
    assert r.status_code == 200, r.text
    signals_refused(run2, "open")

    # the run was failed (ticket open)
    t3 = both_ticket()
    r = claim(client, W, t3)
    assert r.status_code == 201, r.text
    run3 = r.json()["run"]["id"]
    r = fail(client, W, run3)
    assert r.status_code == 200, r.text
    signals_refused(run3, "open")

    # the ticket was cancelled in review by M (cancelled)
    t4 = both_ticket()
    run4 = claim_complete(t4)
    r = ticket_action(client, M, t4, "cancel")
    assert r.status_code == 200, r.text
    signals_refused(run4, "cancelled")

    # cancelled in review and then reopened (open; the run is completed
    # with result null but is not the claimant)
    t5 = both_ticket()
    run5 = claim_complete(t5)
    r = ticket_action(client, M, t5, "cancel")
    assert r.status_code == 200, r.text
    r = ticket_action(client, M, t5, "reopen")
    assert r.status_code == 200, r.text
    signals_refused(run5, "open")
    got = get_run(client, A["headers"], run5)
    assert got["state"] == "completed"
    assert got["result"] is None

    # the ticket is done (done: use a check-only ticket closed by its
    # check, then send V's verdict)
    t6 = policy_ticket(client, M, proj, check=True, verdict=False)
    run6 = claim_complete(t6)
    r = check(client, R, run6, exit_code=0)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "done"
    r = verdict(client, V, run6, passed=True)
    body = expect_error(r, 409, "not_in_review")
    assert body["error"]["details"] == {"status": "done"}
    # the refused signals left no verdict or check result on the runs
    # that were not closed by a successful signal
    for rid in (run1, run2, run3, run4, run5):
        got = get_run(client, A["headers"], rid)
        assert got["verdict"] is None
        assert got["check_result"] is None
    # run6 was closed by its check; it has a check result but no verdict
    got = get_run(client, A["headers"], run6)
    assert got["verdict"] is None
    assert got["check_result"] is not None


# --- AC-55: no agent judges its own work (D6, D13) --------------------------


def test_ac_55_the_owner_cannot_judge(client, store, new_user, new_project):
    """4.4 rule 1: the run's own agent gets self_verification; another
    worker gets forbidden."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    W2 = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC55A", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    # W's verdict: self_verification
    r = verdict(client, W, run_id, passed=True)
    body = expect_error(r, 403, "self_verification")
    assert body["error"]["details"] is None
    # W's check: self_verification
    r = check(client, W, run_id, exit_code=0)
    body = expect_error(r, 403, "self_verification")
    assert body["error"]["details"] is None
    # another worker: forbidden for both kinds
    r = verdict(client, W2, run_id, passed=True)
    expect_error(r, 403, "forbidden")
    r = check(client, W2, run_id, exit_code=0)
    expect_error(r, 403, "forbidden")
    # the run is untouched
    got = get_run(client, A["headers"], run_id)
    assert got["verdict"] is None
    assert got["check_result"] is None
    assert got["result"] is None
    assert get_ticket(client, A["headers"], t)["status"] == "in_review"
    # control: V 201
    r = verdict(client, V, run_id, passed=True)
    assert r.status_code == 201, r.text


def test_ac_55_self_verification_before_not_in_review(client, store,
                                                      new_user, new_project):
    """4.4 line 76: rule 1 is checked before rule 3, so a self signal on a
    run that is not in review still answers 403, never 409."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC55B", grants={M["id"]: "member"})
    # while the run is still running
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = verdict(client, W, run_id, passed=True)
    expect_error(r, 403, "self_verification")
    r = check(client, W, run_id, exit_code=0)
    expect_error(r, 403, "self_verification")
    # after the ticket is done
    r = complete(client, W, run_id)
    assert r.status_code == 200, r.text
    r = verdict(client, V, run_id, passed=True)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "done"
    r = verdict(client, W, run_id, passed=True)
    expect_error(r, 403, "self_verification")
    # a check on W's own verdict-only run (no command): 403, not 409
    t2 = policy_ticket(client, M, proj)
    run2 = in_review(client, W, t2)
    r = check(client, W, run2, exit_code=0)
    expect_error(r, 403, "self_verification")


def test_ac_55_the_rule_holds_when_roles_change(client, store, new_user,
                                                new_project):
    """11.4 lines 171-174: the self rule follows the run's agent, not its
    role."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    W2 = api_agent(client, A)
    proj = new_project(key="AC55C", grants={M["id"]: "member"})
    # W becomes a verifier; its old run still answers self_verification
    t = policy_ticket(client, M, proj)
    run_id = in_review(client, W, t)
    store_update(store, "agents", W["id"], role="verifier")
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = verdict(client, W, run_id, passed=True)
    body = expect_error(r, 403, "self_verification")
    assert body["error"]["details"] is None
    got = get_ticket(client, A["headers"], t)
    assert got["status"] == "in_review"
    assert get_run(client, A["headers"], run_id)["verdict"] is None
    # control: with the new role W's verdict on ANOTHER worker's run is 201
    t2 = policy_ticket(client, M, proj)
    run2 = in_review(client, W2, t2)
    r = verdict(client, W, run2, passed=True)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "done"
    # W becomes a runner; its own check-only run still answers
    # self_verification
    W3 = api_agent(client, A)
    t3 = policy_ticket(client, M, proj, check=True, verdict=False)
    run3 = in_review(client, W3, t3)
    store_update(store, "agents", W3["id"], role="runner")
    r = check(client, W3, run3, exit_code=0)
    expect_error(r, 403, "self_verification")
    # control: with that new role W3's check on ANOTHER worker's run is 201
    t4 = policy_ticket(client, M, proj, check=True, verdict=False)
    run4 = in_review(client, W2, t4)
    r = check(client, W3, run4, exit_code=0)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "done"


def test_ac_55_each_role_records_only_its_own_kind(client, store, new_user,
                                                   new_project):
    """11.4 lines 161-162: a runner records checks, a verifier verdicts;
    a member may record both."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    V = api_agent(client, A, role="verifier")
    viewer = new_user(role="member")
    proj = new_project(key="AC55D", grants={M["id"]: "member",
                                            viewer["id"]: "viewer"})
    t = policy_ticket(client, M, proj, check=True)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    # R's verdict: forbidden
    r = verdict(client, R, run_id, passed=True)
    expect_error(r, 403, "forbidden")
    # V's check: forbidden
    r = check(client, V, run_id, exit_code=0)
    expect_error(r, 403, "forbidden")
    # a project viewer: forbidden for both
    r = verdict(client, viewer, run_id, passed=True)
    expect_error(r, 403, "forbidden")
    r = check(client, viewer, run_id, exit_code=0)
    expect_error(r, 403, "forbidden")
    # the run is untouched
    got = get_run(client, A["headers"], run_id)
    assert got["verdict"] is None
    assert got["check_result"] is None
    assert got["result"] is None
    assert get_ticket(client, A["headers"], t)["status"] == "in_review"
    # M's check: 201; on the same run M's verdict: 201 and done
    r = check(client, M, run_id, exit_code=0)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "in_review"
    r = verdict(client, M, run_id, passed=True)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "done"
    assert assert_run(r.json()["run"])["result"] == "passed"


def test_ac_55_forbidden_before_not_in_review(client, store, new_user,
                                              new_project):
    """2.7 line 123: 403 is answered before 409, so a role that may not
    record this kind of signal gets 403 even on a run that is not in
    review."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC55E", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    # the run is still running. 4.4 rule 3 (line 78) checks only the
    # state, so a role-correct caller would get 409 not_in_review first;
    # the 403-before-409 order of 2.7 line 123 is proven with a role
    # that is wrong, where rule 2 fires 403 and rule 3 would fire 409
    r = verdict(client, R, run_id, passed=True)
    body = expect_error(r, 403, "forbidden")
    assert body["error"]["details"] is None
    # a second verifier (not the run's own agent) on the running run:
    # rule 2 (line 77) passes, so rule 3 (line 78) fires 409
    # not_in_review, and 2.7 line 113 gives details {"status": ...}
    V2 = api_agent(client, A, role="verifier")
    r = verdict(client, V2, run_id, passed=True)
    body = expect_error(r, 409, "not_in_review")
    assert body["error"]["details"] == {"status": "in_progress"}
    # the ticket is still in_progress
    assert get_ticket(client, A["headers"], t)["status"] == "in_progress"


# --- AC-56: one check result, one verdict ------------------------------------


def test_ac_56_check_exists(client, store, new_user, new_project):
    """4.4 rule 4: the run already has a check result."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    proj = new_project(key="AC56A", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = check(client, R, run_id, exit_code=0)
    assert r.status_code == 201, r.text
    c = assert_check_result(r.json()["check_result"])
    # R's second check with exit 1: check_exists
    r = check(client, R, run_id, exit_code=1)
    body = expect_error(r, 409, "check_exists")
    assert body["error"]["details"] is None
    # M's check: the same 409
    r = check(client, M, run_id, exit_code=0)
    body = expect_error(r, 409, "check_exists")
    assert body["error"]["details"] is None
    # after: the first result stands; the refused one did not count
    got = get_run(client, A["headers"], run_id)
    assert got["check_result"]["exit_code"] == 0
    assert got["check_result"]["passed"] is True
    assert got["check_result"]["id"] == c["id"]
    assert got["result"] is None
    got = get_ticket(client, A["headers"], t)
    assert got["status"] == "in_review"
    assert got["attempt_count"] == 0
    events = [e for e in events_of(client, A["headers"], t)
              if e["kind"] == "check_recorded"]
    assert len(events) == 1


def test_ac_56_verdict_exists(client, store, new_user, new_project):
    """4.4 rule 5: the run already has a verdict."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    V2 = api_agent(client, A, role="verifier")
    proj = new_project(key="AC56B", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = verdict(client, V, run_id, passed=True)
    assert r.status_code == 201, r.text
    v = assert_verdict(r.json()["verdict"])
    # a second verifier sends passed false: verdict_exists
    r = verdict(client, V2, run_id, passed=False)
    body = expect_error(r, 409, "verdict_exists")
    assert body["error"]["details"] is None
    # after: V's verdict stands; the refused one did not count
    got = get_run(client, A["headers"], run_id)
    assert got["verdict"]["passed"] is True
    assert got["verdict"]["created_by"] == V["ref"]
    assert got["verdict"]["id"] == v["id"]
    assert got["result"] is None
    got = get_ticket(client, A["headers"], t)
    assert got["status"] == "in_review"
    assert got["attempt_count"] == 0
    events = [e for e in events_of(client, A["headers"], t)
              if e["kind"] == "verdict_recorded"]
    assert len(events) == 1


def test_ac_56_check_not_defined(client, store, new_user, new_project):
    """4.4 rule 4: a check result for a run without a machine check
    command."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    proj = new_project(key="AC56C", grants={M["id"]: "member"})
    # a verdict-only ticket in review: the check is not defined
    t = policy_ticket(client, M, proj)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = check(client, R, run_id, exit_code=0)
    body = expect_error(r, 409, "check_not_defined")
    assert body["error"]["details"] is None
    # the run is untouched
    got = get_run(client, A["headers"], run_id)
    assert got["check_result"] is None
    assert got["verdict"] is None
    assert got["result"] is None
    assert get_ticket(client, A["headers"], t)["status"] == "in_review"
    # control: R's check on a "both" run is 201
    t2 = policy_ticket(client, M, proj, check=True)
    run2 = in_review(client, W, t2)
    r = check(client, R, run2, exit_code=0)
    assert r.status_code == 201, r.text


def test_ac_56_the_run_copy_decides(client, store, new_user, new_project):
    """5.6 line 211: the run's copy of the command decides, not the
    ticket's current value."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    proj = new_project(key="AC56D", grants={M["id"]: "member"})
    # a "both" ticket; the run copies the command at claim (4.6), then
    # M clears the command on the ticket (5.4: a PATCH does not touch
    # existing runs; the next run copies the new values). The run keeps
    # its copy, so the check is accepted (4.4 rule 4) and the ticket
    # stays in_review because a verdict is still required.
    t = policy_ticket(client, M, proj, check=True)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = client.patch("/api/v1/tickets/{}".format(t["id"]),
                     headers=M["headers"],
                     json={"machine_check_command": None})
    assert r.status_code == 200, r.text
    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = complete(client, W, run_id)
    assert r.status_code == 200, r.text
    got = get_run(client, A["headers"], run_id)
    assert got["machine_check_command"] == "pytest -q"
    clock.set_for_tests(FIXED + timedelta(hours=2))
    r = check(client, R, run_id, exit_code=0)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "in_review"
    # the reverse: a verdict-only ticket; M adds a command after the claim
    t2 = policy_ticket(client, M, proj)
    r = claim(client, W, t2)
    assert r.status_code == 201, r.text
    run2 = r.json()["run"]["id"]
    r = client.patch("/api/v1/tickets/{}".format(t2["id"]),
                     headers=M["headers"],
                     json={"machine_check_command": "pytest -q"})
    assert r.status_code == 200, r.text
    clock.set_for_tests(FIXED + timedelta(hours=3))
    r = complete(client, W, run2)
    assert r.status_code == 200, r.text
    got = get_run(client, A["headers"], run2)
    assert got["machine_check_command"] is None
    r = check(client, R, run2, exit_code=0)
    body = expect_error(r, 409, "check_not_defined")
    assert body["error"]["details"] is None


# --- AC-57: the check result object (D15) ------------------------------------


def test_ac_57_passed_is_true_for_exit_zero_only(client, store, new_user,
                                                 new_project):
    """3.11: passed is computed by the store from exit_code."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    proj = new_project(key="AC57A", grants={M["id"]: "member"})
    clock.set_for_tests(FIXED + timedelta(hours=2))
    for exit_code in (0, 1, 2, 124, 255, -1):
        t = policy_ticket(client, M, proj, check=True, verdict=False)
        run_id = in_review(client, W, t)
        r = check(client, R, run_id, exit_code=exit_code)
        assert r.status_code == 201, r.text
        body = r.json()
        assert list(body.keys()) == ["check_result", "ticket", "run"]
        c = assert_check_result(body["check_result"])
        assert c["exit_code"] == exit_code
        if exit_code == 0:
            assert c["passed"] is True
        else:
            assert c["passed"] is False
        assert c["run_id"] == run_id
        assert c["created_by"] == R["ref"]
        assert c["created_at"] == ts(FIXED + timedelta(hours=2))
        ticket = assert_ticket(body["ticket"])
        run = assert_run(body["run"])
        if exit_code == 0:
            assert ticket["status"] == "done"
            assert run["result"] == "passed"
        else:
            assert ticket["status"] == "open"
            assert ticket["attempt_count"] == 1
            assert run["result"] == "rejected"
        got = get_run(client, A["headers"], run_id)
        assert got["check_result"] == c


def test_ac_57_output_tail_keeps_the_last_4096(client, store, new_user,
                                                new_project):
    """2.10 line 189: the server keeps the last 4096 characters."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    proj = new_project(key="AC57B", grants={M["id"]: "member"})

    def fresh_run():
        t = policy_ticket(client, M, proj, check=True, verdict=False)
        return in_review(client, W, t)

    cases = [
        ("a" * 904 + "b" * 4096, "b" * 4096),
        ("x" + "y" * 4096, "y" * 4096),
        ("z" * 4096, "z" * 4096),
        ("short text", "short text"),
    ]
    for sent, expected in cases:
        run_id = fresh_run()
        r = check(client, R, run_id, exit_code=1, output_tail=sent)
        assert r.status_code == 201, r.text
        assert assert_check_result(r.json()["check_result"])["output_tail"] \
            == expected
        got = get_run(client, A["headers"], run_id)
        assert got["check_result"]["output_tail"] == expected
    # no output_tail: ""
    run_id = fresh_run()
    r = check(client, R, run_id, exit_code=1)
    assert r.status_code == 201, r.text
    assert assert_check_result(r.json()["check_result"])["output_tail"] == ""
    assert get_run(client, A["headers"], run_id)["check_result"][
        "output_tail"] == ""
    # output_tail null: ""
    run_id = fresh_run()
    r = check(client, R, run_id, exit_code=1, output_tail=None)
    assert r.status_code == 201, r.text
    assert assert_check_result(r.json()["check_result"])["output_tail"] == ""
    assert get_run(client, A["headers"], run_id)["check_result"][
        "output_tail"] == ""


def test_ac_57_check_result_validation(client, store, new_user, new_project):
    """5.6 line 210, 2.10: the check result body rules, one 422 each."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    proj = new_project(key="AC57C", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    # no exit_code (names exit_code)
    r = run_action(client, R, run_id, "check-result", {})
    body = expect_error(r, 422, "validation_failed")
    assert "exit_code" in named_fields(body)
    # exit_code null
    r = run_action(client, R, run_id, "check-result", {"exit_code": None})
    body = expect_error(r, 422, "validation_failed")
    assert "exit_code" in named_fields(body)
    # exit_code "0"
    r = run_action(client, R, run_id, "check-result", {"exit_code": "0"})
    body = expect_error(r, 422, "validation_failed")
    assert "exit_code" in named_fields(body)
    # exit_code false
    r = run_action(client, R, run_id, "check-result", {"exit_code": False})
    body = expect_error(r, 422, "validation_failed")
    assert "exit_code" in named_fields(body)
    # exit_code 1.5
    r = run_action(client, R, run_id, "check-result", {"exit_code": 1.5})
    body = expect_error(r, 422, "validation_failed")
    assert "exit_code" in named_fields(body)
    # a passed member: the store computes it
    r = run_action(client, R, run_id, "check-result",
                   {"exit_code": 1, "passed": True})
    body = expect_error(r, 422, "validation_failed")
    assert "passed" in named_fields(body)
    # the unknown field runner_id
    r = run_action(client, R, run_id, "check-result",
                   {"exit_code": 0, "runner_id": R["ref"]})
    body = expect_error(r, 422, "validation_failed")
    assert "runner_id" in named_fields(body)
    # the run is untouched and the ticket in_review
    got = get_run(client, A["headers"], run_id)
    assert got["check_result"] is None
    assert got["verdict"] is None
    assert got["result"] is None
    assert got["state"] == "completed"
    assert get_ticket(client, A["headers"], t)["status"] == "in_review"
    # control
    r = check(client, R, run_id, exit_code=0)
    assert r.status_code == 201, r.text


def test_ac_57_check_result_who(client, store, new_user, new_project):
    """11.4, 2.7, 4.7: who may send a check result, and paused projects."""
    from datetime import timedelta
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    R = api_agent(client, A, role="runner")
    none_user = new_user(role="member")
    proj = new_project(key="AC57D", grants={M["id"]: "member",
                                            none_user["id"]: "none"})
    t = policy_ticket(client, M, proj, check=True)
    run_id = in_review(client, W, t)
    clock.set_for_tests(FIXED + timedelta(hours=2))
    # a none grant: 404
    r = check(client, none_user, run_id, exit_code=0)
    expect_error(r, 404, "not_found")
    # an unknown run id: 404
    r = check(client, R, "00000000-0000-0000-0000-000000000000", exit_code=0)
    expect_error(r, 404, "not_found")
    # no token: 401
    r = client.post("/api/v1/runs/{}/check-result".format(run_id),
                    json={"exit_code": 0})
    expect_error(r, 401, "unauthenticated")
    # the run is untouched
    got = get_run(client, A["headers"], run_id)
    assert got["check_result"] is None
    assert got["result"] is None
    assert get_ticket(client, A["headers"], t)["status"] == "in_review"
    # control
    r = check(client, R, run_id, exit_code=0)
    assert r.status_code == 201, r.text
    # in a paused project R's check is still 201
    proj2 = new_project(key="AC57D2", grants={M["id"]: "member"})
    t2 = policy_ticket(client, M, proj2, check=True)
    run2 = in_review(client, W, t2)
    r = client.patch("/api/v1/projects/{}".format(proj2["id"]),
                     headers=A["headers"], json={"status": "paused"})
    assert r.status_code == 200, r.text
    r = check(client, R, run2, exit_code=0)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "in_review"


# --- AC-53: the fifth counted failure escalates (D14) -----------------------


def fail_times(client, worker, ticket, n):
    """n times claim then fail; return the n response bodies of fail."""
    bodies = []
    for _ in range(n):
        r = claim(client, worker, ticket)
        assert r.status_code == 201, r.text
        run_id = r.json()["run"]["id"]
        r = fail(client, worker, run_id)
        assert r.status_code == 200, r.text
        bodies.append(r.json())
    return bodies


def awaiting(client, headers, kind, **params):
    """GET /runs?awaiting=kind; return the SET of the items' ids."""
    query = {"awaiting": kind, "limit": 200}
    query.update(params)
    r = client.get("/api/v1/runs", headers=headers, params=query)
    assert r.status_code == 200, r.text
    return {item["id"] for item in r.json()["items"]}


def test_ac_53_a_fifth_failure_escalates_fail_only(client, store, new_user, new_project):
    """4.4, D14: the fifth counted failure raises min_tier to the next tier
    that has an active worker; counting restarts (the worked example, steps 1
    to 5)."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    W4 = api_agent(client, A, tier=4)
    proj = new_project(key="AC53A", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    for expected in (1, 2, 3, 4):
        bodies = fail_times(client, W2, t, 1)
        ticket = assert_ticket(bodies[0]["ticket"])
        assert ticket["attempt_count"] == expected
        assert ticket["min_tier"] == 2
        assert ticket["status"] == "open"
    # the fifth failure
    r = claim(client, W2, t)
    assert r.status_code == 201, r.text
    fifth_run = r.json()["run"]["id"]
    r = fail(client, W2, fifth_run)
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "open"
    assert ticket["attempt_count"] == 0
    assert ticket["min_tier"] == 4
    assert ticket["claimant_run_id"] is None
    events = events_of(client, A["headers"], t)
    last = assert_event(events[-1])
    prev = assert_event(events[-2])
    assert prev["kind"] == "run_failed"
    assert prev["run_id"] == fifth_run
    assert prev["detail"] == {"error": "boom", "status_from": "in_progress",
                              "status_to": "open", "attempt_count": 0}
    assert last["kind"] == "escalated"
    assert last["run_id"] == fifth_run
    assert last["created_by"] == W2["ref"]
    assert last["detail"] == {"min_tier_from": 2, "min_tier_to": 4}
    assert [e for e in events if e["kind"] == "escalated"] == [last]
    # tier 2 is now too low
    r = claim(client, W2, t)
    body = expect_error(r, 403, "tier_too_low")
    assert body["error"]["details"] == {"min_tier": 4, "agent_tier": 2}
    # claims/next finds nothing for W2, even with a bogus project
    r = claim_next(client, W2)
    assert r.status_code == 204, r.text
    r = claim_next(client, W2, project_id="NOPE")
    assert r.status_code == 204, r.text
    # tier 4 claims
    r = claim(client, W4, t)
    assert r.status_code == 201, r.text


def test_ac_53_b_next_tier_with_a_worker_fail_only(client, store, new_user, new_project):
    """4.4: min_tier rises to the NEXT tier that has a worker, not the next
    number above."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    W3 = api_agent(client, A, tier=3)
    W4 = api_agent(client, A, tier=4)
    proj = new_project(key="AC53B", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    fail_times(client, W2, t, 5)
    assert get_ticket(client, A["headers"], t)["min_tier"] == 3
    events = events_of(client, A["headers"], t)
    esc = [e for e in events if e["kind"] == "escalated"]
    assert len(esc) == 1
    assert assert_event(esc[0])["detail"] == {"min_tier_from": 2,
                                              "min_tier_to": 3}


def test_ac_53_c_active_worker_means_active_worker_fail_only(client, store, new_user,
                                                   new_project):
    """10.3: an active worker agent is a worker that is active; a verifier,
    a runner and a deactivated worker are none of them."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    api_agent(client, A, role="verifier", tier=4)
    api_agent(client, A, role="runner", tier=4)
    api_agent(client, A, tier=4, is_active=False)
    W3 = api_agent(client, A, tier=3)
    proj = new_project(key="AC53C", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    fail_times(client, W2, t, 5)
    assert get_ticket(client, A["headers"], t)["min_tier"] == 3


def test_ac_53_d_max_attempts_is_the_tickets_own_fail_only(client, store, new_user,
                                                 new_project):
    """4.4: max_attempts is per ticket, and with 1 the first failure
    escalates."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    W4 = api_agent(client, A, tier=4)
    proj = new_project(key="AC53D", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, max_attempts=2)
    bodies = fail_times(client, W2, t, 1)
    ticket = assert_ticket(bodies[0]["ticket"])
    assert ticket["attempt_count"] == 1
    assert ticket["min_tier"] == 2
    bodies = fail_times(client, W2, t, 1)
    ticket = assert_ticket(bodies[0]["ticket"])
    assert ticket["attempt_count"] == 0
    assert ticket["min_tier"] == 4
    t1 = policy_ticket(client, M, proj, max_attempts=1)
    bodies = fail_times(client, W2, t1, 1)
    ticket = assert_ticket(bodies[0]["ticket"])
    assert ticket["attempt_count"] == 0
    assert ticket["min_tier"] == 4
    assert ticket["status"] == "open"


def test_ac_53_e_counting_restarts_and_release_never_counts_fail_only(client, store,
                                                            new_user,
                                                            new_project):
    """4.4: counting starts again at the new tier, and a release never
    counts."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    W3 = api_agent(client, A, tier=3)
    W4 = api_agent(client, A, tier=4)
    proj = new_project(key="AC53E", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, max_attempts=2)
    bodies = fail_times(client, W2, t, 1)
    assert assert_ticket(bodies[0]["ticket"])["attempt_count"] == 1
    # a release is not a counted failure
    r = claim(client, W2, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, W2, run_id, "release", {})
    assert r.status_code == 200, r.text
    assert assert_ticket(r.json()["ticket"])["attempt_count"] == 1
    # the second counted failure at tier 2 escalates to 3
    r = claim(client, W2, t)
    assert r.status_code == 201, r.text
    run2 = r.json()["run"]["id"]
    r = fail(client, W2, run2)
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["attempt_count"] == 0
    assert ticket["min_tier"] == 3
    # W3 fails twice at tier 3: 1, then 0 and 4
    bodies = fail_times(client, W3, t, 1)
    assert assert_ticket(bodies[0]["ticket"])["attempt_count"] == 1
    r = claim(client, W3, t)
    assert r.status_code == 201, r.text
    run3 = r.json()["run"]["id"]
    r = fail(client, W3, run3)
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["attempt_count"] == 0
    assert ticket["min_tier"] == 4
    events = events_of(client, A["headers"], t)
    esc = [e for e in events if e["kind"] == "escalated"]
    assert len(esc) == 2
    first = assert_event(esc[0])
    second = assert_event(esc[1])
    assert first["detail"] == {"min_tier_from": 2, "min_tier_to": 3}
    assert first["run_id"] == run2
    assert second["detail"] == {"min_tier_from": 3, "min_tier_to": 4}
    assert second["run_id"] == run3


def test_ac_53_f_all_three_kinds_count(client, store, new_user, new_project):
    """4.4: a fail, a failed check and a failed verdict are all counted
    failures."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    W4 = api_agent(client, A, tier=4)
    V = api_agent(client, A, role="verifier")
    R = api_agent(client, A, role="runner")
    proj = new_project(key="AC53F", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    # failure 1: fail
    bodies = fail_times(client, W2, t, 1)
    assert assert_ticket(bodies[0]["ticket"])["attempt_count"] == 1
    # failure 2: complete, then a failing check
    run2 = in_review(client, W2, t)
    r = check(client, R, run2, exit_code=1)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["attempt_count"] == 2
    # failure 3: complete, then a failing verdict
    run3 = in_review(client, W2, t)
    r = verdict(client, V, run3, passed=False)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["attempt_count"] == 3
    # failure 4: fail
    bodies = fail_times(client, W2, t, 1)
    assert assert_ticket(bodies[0]["ticket"])["attempt_count"] == 4
    # failure 5: complete, then V's failing verdict escalates
    run5 = in_review(client, W2, t)
    r = verdict(client, V, run5, passed=False)
    assert r.status_code == 201, r.text
    body = r.json()
    ticket = assert_ticket(body["ticket"])
    assert ticket["status"] == "open"
    assert ticket["attempt_count"] == 0
    assert ticket["min_tier"] == 4
    assert assert_run(body["run"])["result"] == "rejected"
    events = events_of(client, A["headers"], t)
    last = assert_event(events[-1])
    prev = assert_event(events[-2])
    assert prev["kind"] == "verdict_recorded"
    assert prev["detail"]["status_to"] == "open"
    assert prev["detail"]["attempt_count"] == 0
    assert last["kind"] == "escalated"
    assert last["run_id"] == run5
    assert last["created_by"] == V["ref"]
    assert last["detail"] == {"min_tier_from": 2, "min_tier_to": 4}


def test_ac_53_f2_a_failing_check_is_the_fifth(client, store, new_user,
                                               new_project):
    """4.4: the fifth counted failure is R's failing check."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    W4 = api_agent(client, A, tier=4)
    V = api_agent(client, A, role="verifier")
    R = api_agent(client, A, role="runner")
    proj = new_project(key="AC53F2", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    # failures 1 to 4
    bodies = fail_times(client, W2, t, 1)
    assert assert_ticket(bodies[0]["ticket"])["attempt_count"] == 1
    run2 = in_review(client, W2, t)
    r = check(client, R, run2, exit_code=1)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["attempt_count"] == 2
    run3 = in_review(client, W2, t)
    r = verdict(client, V, run3, passed=False)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["attempt_count"] == 3
    bodies = fail_times(client, W2, t, 1)
    assert assert_ticket(bodies[0]["ticket"])["attempt_count"] == 4
    # failure 5: complete, then R's failing check escalates
    run5 = in_review(client, W2, t)
    r = check(client, R, run5, exit_code=1)
    assert r.status_code == 201, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "open"
    assert ticket["attempt_count"] == 0
    assert ticket["min_tier"] == 4
    events = events_of(client, A["headers"], t)
    last = assert_event(events[-1])
    prev = assert_event(events[-2])
    assert prev["kind"] == "check_recorded"
    assert prev["detail"]["status_to"] == "open"
    assert prev["detail"]["attempt_count"] == 0
    assert last["kind"] == "escalated"
    assert last["run_id"] == run5
    assert last["created_by"] == R["ref"]
    assert last["detail"] == {"min_tier_from": 2, "min_tier_to": 4}


def test_ac_53_g_a_pass_does_not_escalate(client, store, new_user,
                                          new_project):
    """4.4: a pass at any point does not escalate, even with
    max_attempts 1."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    W4 = api_agent(client, A, tier=4)
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC53G", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, max_attempts=1)
    run_id = in_review(client, W2, t)
    r = verdict(client, V, run_id, passed=True)
    assert r.status_code == 201, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "done"
    assert ticket["min_tier"] == 2
    assert ticket["attempt_count"] == 0
    events = events_of(client, A["headers"], t)
    assert [e for e in events if e["kind"] == "escalated"] == []


# --- AC-54: no higher tier: needs_human -------------------------------------


def test_ac_54_a_no_higher_tier_is_needs_human_fail_only(client, store, new_user,
                                               new_project):
    """4.4: when no higher tier has an active worker the ticket becomes
    needs_human and the count is NOT reset."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    W2B = api_agent(client, A, tier=2)
    proj = new_project(key="AC54A", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    fail_times(client, W2, t, 4)
    r = claim(client, W2, t)
    assert r.status_code == 201, r.text
    run5 = r.json()["run"]["id"]
    r = fail(client, W2, run5)
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "needs_human"
    assert ticket["attempt_count"] == 5
    assert ticket["min_tier"] == 2
    assert ticket["claimant_run_id"] is None
    events = events_of(client, A["headers"], t)
    failed = [e for e in events if e["kind"] == "run_failed"]
    last_failed = assert_event(failed[-1])
    assert last_failed["run_id"] == run5
    assert last_failed["detail"] == {"error": "boom",
                                     "status_from": "in_progress",
                                     "status_to": "needs_human",
                                     "attempt_count": 5}
    assert [e for e in events if e["kind"] == "escalated"] == []
    # a worker cannot claim a needs_human ticket
    r = claim(client, W2, t)
    body = expect_error(r, 409, "ticket_not_open")
    assert body["error"]["details"] == {"status": "needs_human"}


def test_ac_54_b_worked_example_steps_6_to_10_fail_only(client, store, new_user,
                                              new_project):
    """4.4: the worked example, steps 6 to 10. Five failures at the higher
    tier make the ticket needs_human."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    W4 = api_agent(client, A, tier=4)
    proj = new_project(key="AC54B", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    fail_times(client, W2, t, 5)
    ticket = get_ticket(client, A["headers"], t)
    assert ticket["min_tier"] == 4
    assert ticket["attempt_count"] == 0
    for expected in (1, 2, 3, 4):
        bodies = fail_times(client, W4, t, 1)
        t2 = assert_ticket(bodies[0]["ticket"])
        assert t2["attempt_count"] == expected
        assert t2["min_tier"] == 4
        assert t2["status"] == "open"
    r = claim(client, W4, t)
    assert r.status_code == 201, r.text
    run10 = r.json()["run"]["id"]
    r = fail(client, W4, run10)
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "needs_human"
    assert ticket["attempt_count"] == 5
    assert ticket["min_tier"] == 4
    events = events_of(client, A["headers"], t)
    esc = [e for e in events if e["kind"] == "escalated"]
    assert len(esc) == 1
    assert assert_event(esc[0])["detail"] == {"min_tier_from": 2,
                                              "min_tier_to": 4}


def test_ac_54_c_an_inactive_higher_worker_does_not_help_fail_only(client, store,
                                                         new_user,
                                                         new_project):
    """10.3: a higher tier that has no ACTIVE worker does not help."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    api_agent(client, A, role="verifier", tier=4)
    api_agent(client, A, role="runner", tier=3)
    W4 = api_agent(client, A, tier=4)
    proj = new_project(key="AC54C", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    fail_times(client, W2, t, 4)
    r = client.patch("/api/v1/agents/{}".format(W4["id"]),
                     headers=A["headers"], json={"is_active": False})
    assert r.status_code == 200, r.text
    r = claim(client, W2, t)
    assert r.status_code == 201, r.text
    run5 = r.json()["run"]["id"]
    r = fail(client, W2, run5)
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "needs_human"
    assert ticket["attempt_count"] == 5
    assert ticket["min_tier"] == 2


def test_ac_54_d_the_store_reads_the_agents_now_fail_only(client, store, new_user,
                                                new_project):
    """10.3: the store reads the agents as they are at the moment of the
    failure: re-activating the tier-4 worker after the fourth failure lets
    the fifth escalate."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    api_agent(client, A, role="verifier", tier=4)
    api_agent(client, A, role="runner", tier=3)
    W4 = api_agent(client, A, tier=4)
    proj = new_project(key="AC54D", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    fail_times(client, W2, t, 4)
    r = client.patch("/api/v1/agents/{}".format(W4["id"]),
                     headers=A["headers"], json={"is_active": False})
    assert r.status_code == 200, r.text
    r = client.patch("/api/v1/agents/{}".format(W4["id"]),
                     headers=A["headers"], json={"is_active": True})
    assert r.status_code == 200, r.text
    r = claim(client, W2, t)
    assert r.status_code == 201, r.text
    run5 = r.json()["run"]["id"]
    r = fail(client, W2, run5)
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "open"
    assert ticket["attempt_count"] == 0
    assert ticket["min_tier"] == 4
    events = events_of(client, A["headers"], t)
    esc = [e for e in events if e["kind"] == "escalated"]
    assert len(esc) == 1
    assert assert_event(esc[0])["detail"] == {"min_tier_from": 2,
                                              "min_tier_to": 4}


def test_ac_54_e_no_tier_above_four_fail_only(client, store, new_user, new_project):
    """4.4: a ticket made with min_tier 4 and no worker above tier 4 goes
    needs_human on the fifth failure."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W4 = api_agent(client, A, tier=4)
    proj = new_project(key="AC54E", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, min_tier=4)
    bodies = fail_times(client, W4, t, 4)
    # A3 pushed bodies[0] here: the 4.4 reference code (04-state-machines.md
    # line 117, count_failure) sets attempt_count to 0 only when the failure
    # escalates, which this ticket never does (no worker above tier 4). After
    # the fourth failure the count is 4, so the LAST body holds it
    # (15-acceptance.md line 90).
    assert assert_ticket(bodies[-1]["ticket"])["attempt_count"] == 4
    r = claim(client, W4, t)
    assert r.status_code == 201, r.text
    run5 = r.json()["run"]["id"]
    r = fail(client, W4, run5)
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "needs_human"
    assert ticket["attempt_count"] == 5
    assert ticket["min_tier"] == 4


def test_ac_54_f_a_failing_verdict_is_needs_human(client, store, new_user,
                                                  new_project):
    """4.4: by a signal. A failing verdict when no higher tier has an
    active worker makes the ticket needs_human."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC54F", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, max_attempts=1)
    run_id = in_review(client, W2, t)
    r = verdict(client, V, run_id, passed=False)
    assert r.status_code == 201, r.text
    body = r.json()
    ticket = assert_ticket(body["ticket"])
    assert ticket["status"] == "needs_human"
    assert ticket["attempt_count"] == 1
    assert assert_run(body["run"])["result"] == "rejected"
    events = events_of(client, A["headers"], t)
    last = assert_event(events[-1])
    assert last["kind"] == "verdict_recorded"
    assert last["detail"]["status_to"] == "needs_human"
    assert [e for e in events if e["kind"] == "escalated"] == []
    # a verdict on that run again: not_in_review with the current status
    r = verdict(client, V, run_id, passed=True)
    body = expect_error(r, 409, "not_in_review")
    assert body["error"]["details"] == {"status": "needs_human"}


def test_ac_54_g_a_person_takes_it_back_fail_only(client, store, new_user, new_project):
    """4.2: after needs_human, M's reopen puts the ticket back to open with
    a fresh count."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    W2B = api_agent(client, A, tier=2)
    proj = new_project(key="AC54G", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    fail_times(client, W2, t, 5)
    assert get_ticket(client, A["headers"], t)["status"] == "needs_human"
    r = ticket_action(client, M, t, "reopen")
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json())
    assert ticket["status"] == "open"
    assert ticket["attempt_count"] == 0
    assert ticket["min_tier"] == 2
    r = claim(client, W2, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = fail(client, W2, run_id)
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["attempt_count"] == 1
    assert ticket["status"] == "open"


# --- AC-58: GET /runs?awaiting= ----------------------------------------------


def test_ac_58_a_the_two_sets(client, store, new_user, new_project):
    """5.5: awaiting=check and awaiting=verdict list exactly the runs the
    definitions name, for every caller and project filter."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    R = api_agent(client, A, role="runner")
    H = new_user(role="member")
    prj = new_project(key="PRJ", grants={M["id"]: "member", H["id"]: "member"})
    oth = new_project(key="OTH", grants={M["id"]: "member", H["id"]: "none"})

    def done_ticket(**fields):
        t = policy_ticket(client, M, prj, **fields)
        r = claim(client, W, t)
        assert r.status_code == 201, r.text
        run_id = r.json()["run"]["id"]
        r = complete(client, W, run_id)
        assert r.status_code == 200, r.text
        return t, run_id

    # R1: both, completed, check still open
    t1, r1 = done_ticket(check=True)
    # R2: both, completed, check passed
    t2, r2 = done_ticket(check=True)
    assert check(client, R, r2, exit_code=0).status_code == 201
    # R3: both, completed, verdict passed, check open
    t3, r3 = done_ticket(check=True)
    assert verdict(client, V, r3, passed=True).status_code == 201
    # R4: verdict-only, completed
    t4, r4 = done_ticket()
    # R5: check-only, completed
    t5, r5 = done_ticket(check=True, verdict=False)
    # R6: both, still running
    t6 = policy_ticket(client, M, prj, check=True)
    r = claim(client, W, t6)
    assert r.status_code == 201, r.text
    r6 = r.json()["run"]["id"]
    # R7: both, completed, check FAILED (ticket open)
    t7, r7 = done_ticket(check=True)
    assert check(client, R, r7, exit_code=1).status_code == 201
    # R8: verdict-only, completed, verdict passed (done)
    t8, r8 = done_ticket()
    assert verdict(client, V, r8, passed=True).status_code == 201
    # R9: both, completed, then M cancelled the ticket
    t9, r9 = done_ticket(check=True)
    assert ticket_action(client, M, t9, "cancel").status_code == 200
    # R10: both, failed with fail
    t10 = policy_ticket(client, M, prj, check=True)
    r = claim(client, W, t10)
    assert r.status_code == 201, r.text
    r10 = r.json()["run"]["id"]
    assert fail(client, W, r10).status_code == 200
    # the second project: two waiting runs
    tx1 = policy_ticket(client, M, oth, check=True, verdict=False)
    r = claim(client, W, tx1)
    assert r.status_code == 201, r.text
    x1 = r.json()["run"]["id"]
    assert complete(client, W, x1).status_code == 200
    tx2 = policy_ticket(client, M, oth)
    r = claim(client, W, tx2)
    assert r.status_code == 201, r.text
    x2 = r.json()["run"]["id"]
    assert complete(client, W, x2).status_code == 200

    check_set = {r1, r3, r5, x1}
    verdict_set = {r2, r4, x2}
    # asked by V, R and A: both sets include the OTH runs
    for caller in (V, R, A):
        assert awaiting(client, caller["headers"], "check") == check_set
        assert awaiting(client, caller["headers"], "verdict") == verdict_set
    # asked by H: the OTH runs are absent
    assert awaiting(client, H["headers"], "check") == {r1, r3, r5}
    assert awaiting(client, H["headers"], "verdict") == {r2, r4}
    # project_id=PRJ asked by A: without the OTH runs
    assert awaiting(client, A["headers"], "check",
                    project_id=prj["key"]) == {r1, r3, r5}
    assert awaiting(client, A["headers"], "verdict",
                    project_id=prj["key"]) == {r2, r4}
    # project_id=OTH: only the OTH runs
    assert awaiting(client, A["headers"], "check",
                    project_id=oth["key"]) == {x1}
    assert awaiting(client, A["headers"], "verdict",
                    project_id=oth["key"]) == {x2}
    # project_id=OTH asked by H: empty
    assert awaiting(client, H["headers"], "check",
                    project_id=oth["key"]) == set()
    assert awaiting(client, H["headers"], "verdict",
                    project_id=oth["key"]) == set()
    # every item has RUN_KEYS and no generations
    r = client.get("/api/v1/runs", headers=A["headers"],
                   params={"awaiting": "check", "limit": 200})
    assert r.status_code == 200, r.text
    for item in r.json()["items"]:
        assert list(item.keys()) == RUN_KEYS


def test_ac_58_b_a_run_moves_through_the_lists(client, store, new_user,
                                               new_project):
    """5.5: a run appears in exactly one list at a time, and in none once
    it is judged."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    R = api_agent(client, A, role="runner")
    proj = new_project(key="AC58B", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    # before complete (running): in neither
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    assert awaiting(client, A["headers"], "check") == set()
    assert awaiting(client, A["headers"], "verdict") == set()
    # after complete: in check only
    assert complete(client, W, run_id).status_code == 200
    assert awaiting(client, A["headers"], "check") == {run_id}
    assert awaiting(client, A["headers"], "verdict") == set()
    # after the passing check: in verdict only
    assert check(client, R, run_id, exit_code=0).status_code == 201
    assert awaiting(client, A["headers"], "check") == set()
    assert awaiting(client, A["headers"], "verdict") == {run_id}
    # after the passing verdict: in neither
    assert verdict(client, V, run_id, passed=True).status_code == 201
    assert awaiting(client, A["headers"], "check") == set()
    assert awaiting(client, A["headers"], "verdict") == set()


def test_ac_58_c_only_the_claimant_run(client, store, new_user, new_project):
    """5.5: only the claimant run of an in_review ticket is listed; a
    completed run of a cancelled or reopened ticket is not."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC58C", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    r1 = r.json()["run"]["id"]
    assert complete(client, W, r1).status_code == 200
    # M cancels and reopens: r1 is completed with result null and no signal
    assert ticket_action(client, M, t, "cancel").status_code == 200
    assert ticket_action(client, M, t, "reopen").status_code == 200
    got = get_run(client, A["headers"], r1)
    assert got["state"] == "completed"
    assert got["result"] is None
    assert got["check_result"] is None
    assert awaiting(client, A["headers"], "check") == set()
    # W claims again and completes: r2 is the claimant run
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    r2 = r.json()["run"]["id"]
    assert complete(client, W, r2).status_code == 200
    assert awaiting(client, A["headers"], "check") == {r2}
    # M cancels again: empty
    assert ticket_action(client, M, t, "cancel").status_code == 200
    assert awaiting(client, A["headers"], "check") == set()


def test_ac_58_d_the_other_filters(client, store, new_user, new_project):
    """5.5: the other filters combine with AND, and limit and cursor
    paginate."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W1 = api_agent(client, A)
    W2 = api_agent(client, A)
    proj1 = new_project(key="AC58D1", grants={M["id"]: "member"})
    proj2 = new_project(key="AC58D2", grants={M["id"]: "member"})

    def waiting_run(project, worker):
        t = policy_ticket(client, M, project)
        r = claim(client, worker, t)
        assert r.status_code == 201, r.text
        run_id = r.json()["run"]["id"]
        assert complete(client, worker, run_id).status_code == 200
        return run_id

    run1 = waiting_run(proj1, W1)
    run2 = waiting_run(proj2, W2)
    assert awaiting(client, A["headers"], "verdict") == {run1, run2}
    # project_id
    assert awaiting(client, A["headers"], "verdict",
                    project_id=proj1["key"]) == {run1}
    assert awaiting(client, A["headers"], "verdict",
                    project_id=proj2["key"]) == {run2}
    # agent_id
    assert awaiting(client, A["headers"], "verdict",
                    agent_id=W1["id"]) == {run1}
    assert awaiting(client, A["headers"], "verdict",
                    agent_id=W2["id"]) == {run2}
    # agent_id=me asked by the worker itself
    assert awaiting(client, W1["headers"], "verdict",
                    agent_id="me") == {run1}
    assert awaiting(client, W2["headers"], "verdict",
                    agent_id="me") == {run2}
    # state=running with awaiting=verdict: none
    assert awaiting(client, A["headers"], "verdict",
                    state="running") == set()
    # limit and cursor
    r = client.get("/api/v1/runs", headers=A["headers"],
                   params={"awaiting": "verdict", "limit": 1})
    assert r.status_code == 200, r.text
    page = r.json()
    assert set(page.keys()) == {"items", "next_cursor"}
    assert len(page["items"]) == 1
    assert page["next_cursor"] is not None
    r = client.get("/api/v1/runs", headers=A["headers"],
                   params={"awaiting": "verdict", "limit": 1,
                           "cursor": page["next_cursor"]})
    assert r.status_code == 200, r.text
    page2 = r.json()
    assert len(page2["items"]) == 1
    assert page2["next_cursor"] is None
    assert {item["id"] for item in page["items"]} | \
           {item["id"] for item in page2["items"]} == {run1, run2}


def test_ac_58_e_visibility(client, store, new_user, new_project):
    """5.5: a member with a none grant sees only the runs of the project
    they can see; an agent sees everything; a global none sees nothing."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W1 = api_agent(client, A)
    W2 = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    H = new_user(role="member")
    N = new_user(role="none")
    proj1 = new_project(key="AC58E1", grants={M["id"]: "member",
                                              H["id"]: "member"})
    proj2 = new_project(key="AC58E2", grants={M["id"]: "member",
                                              H["id"]: "none"})

    def waiting_run(project, worker):
        t = policy_ticket(client, M, project)
        r = claim(client, worker, t)
        assert r.status_code == 201, r.text
        run_id = r.json()["run"]["id"]
        assert complete(client, worker, run_id).status_code == 200
        return t, run_id

    t1, run1 = waiting_run(proj1, W1)
    t2, run2 = waiting_run(proj2, W2)
    # H sees only run1
    assert awaiting(client, H["headers"], "verdict") == {run1}
    # with the hidden run's agent or ticket: still only run1
    assert awaiting(client, H["headers"], "verdict",
                    agent_id=W2["id"]) == set()
    assert awaiting(client, H["headers"], "verdict",
                    ticket_id=t2["ref"]) == set()
    # V (an agent) sees both
    assert awaiting(client, V["headers"], "verdict") == {run1, run2}
    # a user whose global role is none sees an empty page
    r = client.get("/api/v1/runs", headers=N["headers"],
                   params={"awaiting": "verdict", "limit": 200})
    assert r.status_code == 200, r.text
    assert r.json()["items"] == []


def test_ac_58_f_awaiting_is_checked(client, store, new_user, new_project):
    """5.5: awaiting takes check or verdict, case-sensitive."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="AC58F", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    run_id = in_review(client, W, t)
    # control: awaiting=check is 200
    assert awaiting(client, A["headers"], "check") == {run_id}
    # 422 for bogus and CHECK, naming awaiting
    r = client.get("/api/v1/runs", headers=A["headers"],
                   params={"awaiting": "bogus", "limit": 200})
    body = expect_error(r, 422, "validation_failed")
    assert named_fields(body) == ["awaiting"]
    r = client.get("/api/v1/runs", headers=A["headers"],
                   params={"awaiting": "CHECK", "limit": 200})
    body = expect_error(r, 422, "validation_failed")
    assert named_fields(body) == ["awaiting"]
    # no token: 401
    r = client.get("/api/v1/runs", headers={},
                   params={"awaiting": "check", "limit": 200})
    expect_error(r, 401, "unauthenticated")


def test_ac_58_g_the_verifiers_loop(client, store, new_user, new_project):
    """12.3: the verifier's loop. Read the list, judge every run, read
    again: empty."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="AC58G", grants={M["id"]: "member"})
    tickets = []
    for _ in range(3):
        t = policy_ticket(client, M, proj)
        run_id = in_review(client, W, t)
        tickets.append((t, run_id))
    run_ids = [run_id for _, run_id in tickets]
    assert awaiting(client, V["headers"], "verdict") == set(run_ids)
    # judge: two pass, one fails
    r = verdict(client, V, run_ids[0], passed=True)
    assert r.status_code == 201, r.text
    r = verdict(client, V, run_ids[1], passed=True)
    assert r.status_code == 201, r.text
    r = verdict(client, V, run_ids[2], passed=False)
    assert r.status_code == 201, r.text
    # read again: empty
    assert awaiting(client, V["headers"], "verdict") == set()
    # the three tickets: done, done, open
    assert get_ticket(client, A["headers"], tickets[0][0])["status"] == "done"
    assert get_ticket(client, A["headers"], tickets[1][0])["status"] == "done"
    assert get_ticket(client, A["headers"], tickets[2][0])["status"] == "open"


# --- 4.4 whole-life tests ----------------------------------------------------


def test_s44_a_retry_until_it_passes(client, store, new_user, new_project):
    """4.4: a ticket that fails, is rejected, then passes both signals:
    done with attempt_count 2."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W2 = api_agent(client, A, tier=2)
    V = api_agent(client, A, role="verifier")
    R = api_agent(client, A, role="runner")
    proj = new_project(key="S44A", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj, check=True)
    # attempt 1: fails by fail
    r = claim(client, W2, t)
    assert r.status_code == 201, r.text
    run1 = r.json()["run"]["id"]
    r = fail(client, W2, run1)
    assert r.status_code == 200, r.text
    assert assert_ticket(r.json()["ticket"])["attempt_count"] == 1
    # attempt 2: rejected by the check
    r = claim(client, W2, t)
    assert r.status_code == 201, r.text
    run2 = r.json()["run"]["id"]
    r = complete(client, W2, run2)
    assert r.status_code == 200, r.text
    r = check(client, R, run2, exit_code=1)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["attempt_count"] == 2
    # attempt 3: passes both
    r = claim(client, W2, t)
    assert r.status_code == 201, r.text
    run3 = r.json()["run"]["id"]
    r = complete(client, W2, run3)
    assert r.status_code == 200, r.text
    r = check(client, R, run3, exit_code=0)
    assert r.status_code == 201, r.text
    r = verdict(client, V, run3, passed=True)
    assert r.status_code == 201, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "done"
    assert ticket["attempt_count"] == 2
    assert ticket["claimant_run_id"] == run3
    assert ticket["min_tier"] == 2
    got = get_ticket(client, A["headers"], t)
    runs = got["runs"]
    assert [run["id"] for run in runs] == [run1, run2, run3]
    assert [(run["state"], run["result"]) for run in runs] == [
        ("failed", None), ("completed", "rejected"), ("completed", "passed")]
    events = events_of(client, A["headers"], t)
    assert [e["kind"] for e in events] == [
        "created", "claimed", "run_failed", "claimed", "run_completed",
        "check_recorded", "claimed", "run_completed", "check_recorded",
        "verdict_recorded"]


def test_s44_b_reopen_after_a_real_done(client, store, new_user,
                                        new_project):
    """4.4: a done ticket can be reopened; the old run is listed but can
    no longer be judged; the new run takes over."""
    clock.set_for_tests(FIXED)
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="S44B", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    r1 = r.json()["run"]["id"]
    r = complete(client, W, r1)
    assert r.status_code == 200, r.text
    r = verdict(client, V, r1, passed=True)
    assert r.status_code == 201, r.text
    assert assert_ticket(r.json()["ticket"])["status"] == "done"
    # M reopens: open, no claimant, no completed_at
    r = ticket_action(client, M, t, "reopen")
    assert r.status_code == 200, r.text
    ticket = assert_ticket(r.json())
    assert ticket["status"] == "open"
    assert ticket["claimant_run_id"] is None
    assert ticket["completed_at"] is None
    # r1 is still listed with result passed
    got = get_ticket(client, A["headers"], t)
    assert [run["result"] for run in got["runs"]] == ["passed"]
    # V's verdict on r1 again: not_in_review with the current status
    r = verdict(client, V, r1, passed=True)
    body = expect_error(r, 409, "not_in_review")
    assert body["error"]["details"] == {"status": "open"}
    # W claims and completes r2: r2 is the only waiting verdict
    r = claim(client, W, t)
    assert r.status_code == 201, r.text
    r2 = r.json()["run"]["id"]
    assert complete(client, W, r2).status_code == 200
    assert awaiting(client, A["headers"], "verdict") == {r2}
    # V's verdict on r1 once more: not_in_review, now in_review
    r = verdict(client, V, r1, passed=True)
    body = expect_error(r, 409, "not_in_review")
    assert body["error"]["details"] == {"status": "in_review"}
    # V passes r2: done, claimant r2
    r = verdict(client, V, r2, passed=True)
    assert r.status_code == 201, r.text
    ticket = assert_ticket(r.json()["ticket"])
    assert ticket["status"] == "done"
    assert ticket["claimant_run_id"] == r2


# --- D26: the run's confidence becomes the verdict score ---------------------


def test_d26_complete_stores_confidence(client, store, new_user, new_project):
    """D26: complete takes an optional confidence 0..100 and stores it."""
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    proj = new_project(key="D26A", grants={M["id"]: "member"})
    t = policy_ticket(client, M, proj)
    run_id = claim(client, W, t).json()["run"]["id"]
    for bad in (-0.1, 100.1, "high"):
        r = complete(client, W, run_id, confidence=bad)
        body = expect_error(r, 422, "validation_failed")
        assert "confidence" in named_fields(body)
    r = complete(client, W, run_id, confidence=72.5)
    assert r.status_code == 200, r.text
    assert assert_run(r.json()["run"])["confidence"] == 72.5


def test_d26_verdict_without_score_takes_confidence(client, store, new_user,
                                                    new_project):
    """D26: a verdict with no score copies the run's confidence; with no
    confidence either, the score is null. A given score still wins."""
    A = new_user(role="admin")
    M = new_user(role="member")
    W = api_agent(client, A)
    V = api_agent(client, A, role="verifier")
    proj = new_project(key="D26B", grants={M["id"]: "member"})
    # confidence reported, no score given
    t = policy_ticket(client, M, proj)
    run_id = claim(client, W, t).json()["run"]["id"]
    assert complete(client, W, run_id, confidence=64).status_code == 200
    r = run_action(client, V, run_id, "verdict", {"passed": True})
    assert r.status_code == 201, r.text
    assert assert_verdict(r.json()["verdict"])["score"] == 64
    assert r.json()["ticket"]["status"] == "done"
    # no confidence, no score: null, and passed still decides
    t = policy_ticket(client, M, proj)
    run_id = in_review(client, W, t)
    r = run_action(client, V, run_id, "verdict",
                   {"passed": True, "score": None})
    assert r.status_code == 201, r.text
    assert assert_verdict(r.json()["verdict"])["score"] is None
    assert r.json()["ticket"]["status"] == "done"
    # confidence reported, verifier gives its own score: the score wins
    t = policy_ticket(client, M, proj)
    run_id = claim(client, W, t).json()["run"]["id"]
    assert complete(client, W, run_id, confidence=30).status_code == 200
    r = verdict(client, V, run_id, passed=False, score=91)
    assert r.status_code == 201, r.text
    assert assert_verdict(r.json()["verdict"])["score"] == 91
