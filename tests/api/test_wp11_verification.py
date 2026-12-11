"""AC-62: the OpenRouter provider client against an httpx.MockTransport.

The real client is only ever built with a mock transport (14.12 line 104),
so the real provider host appears in no test.
"""

import dataclasses
import httpx
import json
import pytest
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from clockwork import clock
from clockwork.present import ts

BASE = "https://openrouter.test/api/v1"
ENDPOINT = {"id": "ep-1", "name": "openrouter-main", "kind": "cloud",
            "provider_api": "openrouter"}
KEY_VAR = "CLOCKWORK_PROVIDER_KEY_OPENROUTER_MAIN"
KEY = "sk-test-123"


def provider():
    import clockwork.provider as p
    return p


def or_client(respond, base=BASE):
    calls = []

    def handler(request):
        calls.append(request)
        return respond(request)

    client = provider().OpenRouterClient(base, transport=httpx.MockTransport(handler))
    return client, calls


def data(**over):
    body = {
        "id": "gen-aaa",
        "model": "vendor/model-x",
        "total_cost": 0.0031,
        "native_tokens_prompt": 5125,
        "native_tokens_cached": 2000,
        "native_tokens_completion": 800,
        "provider_name": "x",
    }
    body.update(over)
    return {"data": body}


def ok(body):
    def respond(request):
        return httpx.Response(200, json=body)
    return respond


def status(code):
    def respond(request):
        return httpx.Response(code, json={"error": {"message": "no"}})
    return respond


def fetch_error(client, endpoint=ENDPOINT, generation_id="gen-aaa"):
    with pytest.raises(provider().ProviderError) as excinfo:
        client.fetch_generation(endpoint, generation_id)
    return excinfo.value


def test_ac_62_a_request_and_mapping(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    client, calls = or_client(ok(data()))
    result = client.fetch_generation(ENDPOINT, "gen-aaa")
    assert len(calls) == 1
    request = calls[0]
    assert request.method == "GET"
    assert str(request.url) == "https://openrouter.test/api/v1/generation?id=gen-aaa"
    assert request.headers["authorization"] == "Bearer sk-test-123"
    assert result == provider().GenerationRecord(
        model="vendor/model-x", cost_usd=0.0031, tokens_input=3125,
        tokens_output=800, tokens_cache_read=2000)
    assert request.extensions["timeout"]["read"] == 10


def test_ac_62_b_cached_tokens(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    client, calls = or_client(ok(data(native_tokens_cached=None)))
    result = client.fetch_generation(ENDPOINT, "gen-aaa")
    assert result.tokens_cache_read == 0
    assert result.tokens_input == 5125
    client, calls = or_client(ok(data(native_tokens_cached=6000)))
    result = client.fetch_generation(ENDPOINT, "gen-aaa")
    assert result.tokens_input == 0
    assert result.tokens_cache_read == 6000


def test_ac_62_c_base_url_and_id(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    client, calls = or_client(ok(data()), base="https://other.test/v9")
    client.fetch_generation(ENDPOINT, "gen/1 b&c")
    assert calls[0].url.host == "other.test"
    assert calls[0].url.path == "/v9/generation"
    assert calls[0].url.params["id"] == "gen/1 b&c"


def test_ac_62_d_retryable_statuses(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    for code in (404, 429, 500, 502, 503):
        client, calls = or_client(status(code))
        err = fetch_error(client)
        assert err.retryable is True
        assert str(err) == str(code)
        assert len(calls) == 1


def test_ac_62_e_permanent_statuses(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    for code in (401, 403, 400, 402):
        client, calls = or_client(status(code))
        err = fetch_error(client)
        assert err.retryable is False
        assert str(err) == str(code)
        assert len(calls) == 1


def test_ac_62_f_timeout_and_connection_error(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)

    def timeout_respond(request):
        raise httpx.ReadTimeout("timed out", request=request)

    def connect_respond(request):
        raise httpx.ConnectError("refused", request=request)

    client, calls = or_client(timeout_respond)
    err = fetch_error(client)
    assert err.retryable is True
    client, calls = or_client(connect_respond)
    err = fetch_error(client)
    assert err.retryable is True


def test_ac_62_g_no_key_no_request(store, monkeypatch):
    monkeypatch.delenv(KEY_VAR, raising=False)
    client, calls = or_client(ok(data()))
    err = fetch_error(client)
    assert str(err) == "provider key not configured"
    assert err.retryable is False
    assert calls == []
    monkeypatch.setenv(KEY_VAR, KEY)
    result = client.fetch_generation(ENDPOINT, "gen-aaa")
    assert result.model == "vendor/model-x"


def test_ac_62_h_key_belongs_to_the_endpoint(store, monkeypatch):
    monkeypatch.setenv("CLOCKWORK_PROVIDER_KEY_OPENROUTER_MAIN", "sk-main")
    monkeypatch.setenv("CLOCKWORK_PROVIDER_KEY_OR_EU_2", "sk-eu")
    endpoint_eu = {"id": "ep-2", "name": "or_eu-2", "kind": "cloud",
                   "provider_api": "openrouter"}
    client, calls = or_client(ok(data()))
    client.fetch_generation(ENDPOINT, "gen-aaa")
    client.fetch_generation(endpoint_eu, "gen-bbb")
    assert calls[0].headers["authorization"] == "Bearer sk-main"
    assert calls[1].headers["authorization"] == "Bearer sk-eu"


def test_ac_62_i_key_never_leaks(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    client, calls = or_client(status(401))
    err = fetch_error(client)
    assert KEY not in str(err)
    assert KEY not in repr(err)
    client, calls = or_client(status(500))
    err = fetch_error(client)
    assert KEY not in str(err)
    assert KEY not in repr(err)

    def timeout_respond(request):
        raise httpx.ReadTimeout("timed out", request=request)

    client, calls = or_client(timeout_respond)
    err = fetch_error(client)
    assert KEY not in str(err)
    assert KEY not in repr(err)


def test_ac_62_j_200_that_is_not_a_record(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    bodies = [
        {},
        {"data": None},
        data(model=None),
        data(total_cost=None),
    ]
    for body in bodies:
        client, calls = or_client(ok(body))
        err = fetch_error(client)
        assert err.retryable is False
        assert str(err) == "invalid provider response"
        assert len(calls) == 1

    def html_respond(request):
        return httpx.Response(200, text="<html>")

    client, calls = or_client(html_respond)
    err = fetch_error(client)
    assert err.retryable is False
    assert str(err) == "invalid provider response"
    assert len(calls) == 1


def test_ac_62_k_missing_token_counts_are_zero(store, monkeypatch):
    monkeypatch.setenv(KEY_VAR, KEY)
    client, calls = or_client(ok(data(native_tokens_prompt=None,
                                      native_tokens_cached=None)))
    result = client.fetch_generation(ENDPOINT, "gen-aaa")
    assert result.tokens_input == 0
    body = data()
    del body["data"]["native_tokens_completion"]
    client, calls = or_client(ok(body))
    result = client.fetch_generation(ENDPOINT, "gen-aaa")
    assert result.tokens_output == 0


def test_ac_62_l_fake_provider_client(store):
    p = provider()
    record = p.GenerationRecord(model="vendor/model-x", cost_usd=0.0031,
                                tokens_input=3125, tokens_output=800,
                                tokens_cache_read=2000)
    fake = p.FakeProviderClient({"g-ok": record,
                                 "g-bad": p.ProviderError("401", retryable=False)})
    assert fake.fetch_generation(ENDPOINT, "g-ok") == record
    err = fetch_error(fake, generation_id="g-bad")
    assert err.retryable is False
    assert str(err) == "401"
    err = fetch_error(fake, generation_id="g-missing")
    assert str(err) == "404"
    assert err.retryable is True


def test_ac_62_m_the_types(store):
    p = provider()
    names = [f.name for f in dataclasses.fields(p.GenerationRecord)]
    assert names == ["model", "cost_usd", "tokens_input", "tokens_output",
                     "tokens_cache_read"]
    err = p.ProviderError("x", True)
    assert isinstance(err, Exception)
    assert str(err) == "x"
    assert err.retryable is True
    assert p.ProviderError("y", False).retryable is False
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

def openrouter_worker(client, admin):
    """A worker on an openrouter cloud endpoint with the 8.3 price row."""
    w = api_agent(client, admin, provider_api="openrouter")
    r = client.put("/api/v1/endpoints/{}/prices".format(w["endpoint_id"]),
                   headers=admin["headers"],
                   json={"model": "vendor/model-x", "input_per_mtok": 0.50,
                         "output_per_mtok": 1.50, "cache_read_per_mtok": 0.05})
    assert r.status_code == 200, r.text
    return w


def get_ticket(client, headers, ticket):
    r = client.get("/api/v1/tickets/{}".format(ticket["id"]),
                   headers=headers)
    assert r.status_code == 200, r.text
    return assert_get_ticket(r.json())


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


T = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)

U81 = json.loads(USAGE_81)


def at(seconds):
    clock.set_for_tests(T + timedelta(seconds=seconds))


def rec(cost, model="vendor/model-x", tokens_input=3125, tokens_output=800,
        tokens_cache_read=2000):
    p = provider()
    return p.GenerationRecord(model=model, cost_usd=cost,
                              tokens_input=tokens_input,
                              tokens_output=tokens_output,
                              tokens_cache_read=tokens_cache_read)


def perr(message, retryable):
    p = provider()
    return p.ProviderError(message, retryable)


def fake(mapping):
    p = provider()
    return p.FakeProviderClient(mapping)


def records_83():
    return {"gen-aaa": rec(0.00310), "gen-bbb": rec(0.00295),
            "gen-ccc": rec(0.00286), "gen-ddd": rec(0.00270)}


class Recorder:
    def __init__(self, inner):
        self.inner = inner
        self.calls = []

    def fetch_generation(self, endpoint, generation_id):
        self.calls.append((endpoint["id"], generation_id))
        return self.inner.fetch_generation(endpoint, generation_id)


def step(store, provider):
    from clockwork.jobs import verify_once
    return verify_once(store, provider)


def drain(store, provider):
    n = 0
    while step(store, provider):
        n += 1
        assert n < 50, "verify_once kept finding due generations"
    return n


def finished(client, admin, member, project, usage=None, worker=None):
    if worker is None:
        worker = openrouter_worker(client, admin)
    t = api_ticket(client, member, project)
    r = claim(client, worker, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, worker, run_id, "release",
                   {"usage": usage} if usage is not None else {})
    assert r.status_code == 200, r.text
    return t, run_id, worker


def verify(client, caller, run_id, body=None):
    if isinstance(caller, dict) and "headers" not in caller:
        caller = {"headers": caller}
    return run_action(client, caller, run_id, "verify",
                      {} if body is None else body)


def cost_events(client, headers, ticket):
    return [e for e in events_of(client, headers, ticket)
            if e["kind"] == "cost_verified"]


def plain_cloud_worker(client, admin):
    """A worker on a cloud endpoint whose provider_api is none (AC-68 b)."""
    ep_name, agent_name = _next_agent_names("c")
    r = client.post("/api/v1/endpoints", headers=admin["headers"],
                    json={"name": ep_name, "kind": "cloud"})
    assert r.status_code == 201, r.text
    endpoint_id = r.json()["id"]
    r = client.post("/api/v1/agents", headers=admin["headers"],
                    json={"role": "worker", "tier": 2, "name": agent_name,
                          "endpoint_id": endpoint_id,
                          "model": "vendor/model-x"})
    assert r.status_code == 201, r.text
    agent = r.json()
    r = client.put("/api/v1/endpoints/{}/prices".format(endpoint_id),
                   headers=admin["headers"],
                   json={"model": "vendor/model-x", "input_per_mtok": 0.50,
                         "output_per_mtok": 1.50, "cache_read_per_mtok": 0.05})
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/auth/tokens", headers=admin["headers"],
                    json={"name": "t",
                          "principal": "agent:{}".format(agent["id"])})
    assert r.status_code == 201, r.text
    token = r.json()["token"]
    return {"id": agent["id"], "ref": "agent:{}".format(agent["id"]),
            "name": agent["name"],
            "headers": {"Authorization": "Bearer " + token},
            "endpoint_id": endpoint_id, "tier": 2,
            "model": agent.get("model")}


# --- AC-63: the 8.3 example ---------------------------------------------------


def test_ac_63_a_the_83_example(client, store, new_user, new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    t, run_id, w = finished(client, A, M, proj, usage=U81)
    E = w["endpoint_id"]
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "pending"
    gens = got["generations"]
    assert [g["provider_generation_id"] for g in gens] == \
        ["gen-aaa", "gen-bbb", "gen-ccc", "gen-ddd"]
    for g in gens:
        assert_generation(g)
        assert g["state"] == "pending"
        assert g["attempts"] == 0
        assert g["next_attempt_at"] == ts(T)
    at(60)
    R = Recorder(fake(records_83()))
    assert step(store, R) is True
    assert get_run(client, M["headers"], run_id)["verification_state"] == "pending"
    assert cost_events(client, M["headers"], t) == []
    assert step(store, R) is True
    assert get_run(client, M["headers"], run_id)["verification_state"] == "pending"
    assert cost_events(client, M["headers"], t) == []
    assert step(store, R) is True
    assert get_run(client, M["headers"], run_id)["verification_state"] == "pending"
    assert cost_events(client, M["headers"], t) == []
    assert step(store, R) is True
    assert step(store, R) is False
    assert R.calls == [(E, "gen-aaa"), (E, "gen-bbb"), (E, "gen-ccc"),
                       (E, "gen-ddd")]
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "verified"
    assert got["cost_verified_usd"] == pytest.approx(0.01161, abs=1e-8)
    assert got["cost_usd"] == pytest.approx(0.01161, abs=1e-8)
    assert got["cost_reported_usd"] == pytest.approx(0.01145, abs=1e-8)
    assert got["cost_computed_usd"] == pytest.approx(0.01145, abs=1e-8)
    assert got["mismatch"] is False
    assert got["mismatch_reasons"] == []
    assert got["model_used_verified"] == "vendor/model-x"
    assert got["model_used"] == "vendor/model-x"
    assert got["models_verified"] == ["vendor/model-x"]
    assert got["tokens_input_verified"] == 12500
    assert got["tokens_output_verified"] == 3200
    assert got["tokens_cache_read_verified"] == 8000
    assert got["verified_at"] == ts(T + timedelta(seconds=60))
    assert got["verification_error"] is None
    assert got["state"] == "released"
    assert got["updated_by"] == "system"
    expected_costs = {"gen-aaa": 0.00310, "gen-bbb": 0.00295,
                      "gen-ccc": 0.00286, "gen-ddd": 0.00270}
    for g in got["generations"]:
        assert_generation(g)
        assert g["state"] == "verified"
        assert g["attempts"] == 1
        assert g["model"] == "vendor/model-x"
        assert g["cost_usd"] == pytest.approx(
            expected_costs[g["provider_generation_id"]], abs=1e-8)
        assert g["tokens_input"] == 3125
        assert g["tokens_output"] == 800
        assert g["tokens_cache_read"] == 2000
        assert g["error"] is None
        assert g["verified_at"] == ts(T + timedelta(seconds=60))
    events = events_of(client, M["headers"], t)
    assert [e["kind"] for e in events] == \
        ["created", "claimed", "released", "cost_verified"]
    cv = cost_events(client, M["headers"], t)
    assert len(cv) == 1
    assert cv[0]["run_id"] == run_id
    assert cv[0]["created_by"] == "system"
    assert cv[0]["detail"] == {"verification_state": "verified",
                               "mismatch": False, "mismatch_reasons": []}


def test_ac_63_b_a_completed_run(client, store, new_user, new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    w = openrouter_worker(client, A)
    t = api_ticket(client, M, proj, requires_verdict=True)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "complete",
                   {"result_summary": "did it", "usage": U81})
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["status"] == "in_review"
    R = Recorder(fake(records_83()))
    assert drain(store, R) == 4
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "verified"
    assert got["cost_usd"] == pytest.approx(0.01161, abs=1e-8)
    assert got["state"] == "completed"
    ticket = get_ticket(client, M["headers"], t)
    assert ticket["status"] == "in_review"
    assert ticket["claimant_run_id"] == run_id
    events = events_of(client, M["headers"], t)
    assert [e["kind"] for e in events] == \
        ["created", "claimed", "run_completed", "cost_verified"]


def test_ac_63_c_records_fetched_while_running(client, store, new_user,
                                               new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    w = openrouter_worker(client, A)
    t = api_ticket(client, M, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "heartbeat", {"usage": U81})
    assert r.status_code == 200, r.text
    R = Recorder(fake(records_83()))
    assert drain(store, R) == 4
    got = get_run(client, M["headers"], run_id)
    for g in got["generations"]:
        assert_generation(g)
        assert g["state"] == "verified"
    assert got["verification_state"] == "pending"
    assert got["cost_verified_usd"] is None
    assert cost_events(client, M["headers"], t) == []
    r = run_action(client, w, run_id, "release", {})
    assert r.status_code == 200, r.text
    assert r.json()["run"]["verification_state"] == "verified"
    assert r.json()["run"]["cost_verified_usd"] == pytest.approx(
        0.01161, abs=1e-8)
    events = events_of(client, M["headers"], t)
    assert [e["kind"] for e in events] == \
        ["created", "claimed", "cost_verified", "released"]


def test_ac_63_d_a_generation_reported_later(client, store, new_user,
                                             new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    t, run_id, w = finished(client, A, M, proj, usage=U81)
    E = w["endpoint_id"]
    R = Recorder(fake(records_83()))
    assert drain(store, R) == 4
    r = run_action(client, w, run_id, "usage",
                   {"usage": {"generation_ids": ["gen-eee"]}})
    assert r.status_code == 200, r.text
    assert r.json()["verification_state"] == "pending"
    assert r.json()["cost_verified_usd"] is None
    assert r.json()["cost_usd"] == pytest.approx(0.01145, abs=1e-8)
    assert len(cost_events(client, M["headers"], t)) == 1
    mapping = records_83()
    mapping["gen-eee"] = rec(0.001)
    R2 = Recorder(fake(mapping))
    assert drain(store, R2) == 1
    assert R2.calls == [(E, "gen-eee")]
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "verified"
    assert got["cost_verified_usd"] == pytest.approx(0.01261, abs=1e-8)
    assert got["mismatch"] is True
    assert got["mismatch_reasons"] == ["cost"]
    cv = cost_events(client, M["headers"], t)
    assert len(cv) == 2
    assert cv[1]["detail"] == {"verification_state": "verified",
                               "mismatch": True, "mismatch_reasons": ["cost"]}


def test_ac_63_e_two_jobs_at_once(client, store, new_user, new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    t, run_id, w = finished(client, A, M, proj,
                            usage={"generation_ids": ["gen-x"]})
    R = Recorder(fake({"gen-x": rec(0.002)}))
    barrier = threading.Barrier(2)

    def one():
        barrier.wait(timeout=10)
        return step(store, R)

    with ThreadPoolExecutor(2) as pool:
        f1 = pool.submit(one)
        f2 = pool.submit(one)
        results = [f1.result(timeout=30), f2.result(timeout=30)]
    assert sorted(results) == [False, True]
    assert len(R.calls) == 1
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "verified"
    assert got["cost_verified_usd"] == pytest.approx(0.002, abs=1e-8)


# --- AC-64: the retry schedule ------------------------------------------------


def _ac64_setup(client, store, new_user, new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    usage = {"cost_reported_usd": 0.5, "generation_ids": ["gen-x"]}
    t, run_id, w = finished(client, A, M, proj, usage=usage)
    return t, run_id, w, M


def test_ac_64_a_never_available(client, store, new_user, new_project):
    t, run_id, w, M = _ac64_setup(client, store, new_user, new_project)
    R = Recorder(fake({}))
    at(0)
    assert step(store, R) is True
    assert step(store, R) is False
    got = get_run(client, M["headers"], run_id)
    g = got["generations"][0]
    assert g["attempts"] == 1
    assert g["state"] == "pending"
    assert g["error"] is None
    assert g["next_attempt_at"] == ts(T + timedelta(seconds=30))
    assert got["verification_state"] == "pending"
    assert cost_events(client, M["headers"], t) == []
    at(29)
    assert step(store, R) is False
    at(30)
    assert step(store, R) is True
    got = get_run(client, M["headers"], run_id)
    assert got["generations"][0]["attempts"] == 2
    assert got["generations"][0]["state"] == "pending"
    assert got["generations"][0]["error"] is None
    assert got["generations"][0]["next_attempt_at"] == ts(T + timedelta(seconds=90))
    assert got["verification_state"] == "pending"
    assert cost_events(client, M["headers"], t) == []
    at(89)
    assert step(store, R) is False
    at(90)
    assert step(store, R) is True
    got = get_run(client, M["headers"], run_id)
    assert got["generations"][0]["attempts"] == 3
    assert got["generations"][0]["state"] == "pending"
    assert got["generations"][0]["error"] is None
    assert got["generations"][0]["next_attempt_at"] == ts(T + timedelta(seconds=210))
    assert got["verification_state"] == "pending"
    assert cost_events(client, M["headers"], t) == []
    at(209)
    assert step(store, R) is False
    at(210)
    assert step(store, R) is True
    got = get_run(client, M["headers"], run_id)
    assert got["generations"][0]["attempts"] == 4
    assert got["generations"][0]["state"] == "pending"
    assert got["generations"][0]["error"] is None
    assert got["generations"][0]["next_attempt_at"] == ts(T + timedelta(seconds=510))
    assert got["verification_state"] == "pending"
    assert cost_events(client, M["headers"], t) == []
    at(509)
    assert step(store, R) is False
    at(510)
    assert step(store, R) is True
    got = get_run(client, M["headers"], run_id)
    g = got["generations"][0]
    assert g["attempts"] == 5
    assert g["state"] == "failed"
    assert g["error"] == "provider record not found"
    assert got["verification_state"] == "failed"
    assert got["verification_error"] == "1 of 1 generation records unavailable"
    assert got["cost_verified_usd"] is None
    assert got["verified_at"] is None
    assert got["cost_reported_usd"] == pytest.approx(0.5, abs=1e-8)
    assert got["cost_usd"] == pytest.approx(0.5, abs=1e-8)
    assert got["mismatch"] is False
    cv = cost_events(client, M["headers"], t)
    assert len(cv) == 1
    assert cv[0]["detail"] == {"verification_state": "failed",
                               "mismatch": False, "mismatch_reasons": []}
    assert len(R.calls) == 5
    at(100000)
    assert step(store, R) is False
    assert len(R.calls) == 5


def test_ac_64_b_a_temporary_error_the_provider_names(client, store, new_user,
                                                      new_project):
    t, run_id, w, M = _ac64_setup(client, store, new_user, new_project)
    R = Recorder(fake({"gen-x": perr("500", True)}))
    for second in (0, 30, 90, 210, 510):
        at(second)
        assert step(store, R) is True
    got = get_run(client, M["headers"], run_id)
    g = got["generations"][0]
    assert g["state"] == "failed"
    assert g["error"] == "provider record not found"


def test_ac_64_c_the_record_turns_up(client, store, new_user, new_project):
    t, run_id, w, M = _ac64_setup(client, store, new_user, new_project)
    R1 = Recorder(fake({}))
    at(0)
    assert step(store, R1) is True
    at(30)
    assert step(store, R1) is True
    at(90)
    R2 = Recorder(fake({"gen-x": rec(0.5)}))
    assert step(store, R2) is True
    got = get_run(client, M["headers"], run_id)
    g = got["generations"][0]
    assert g["state"] == "verified"
    assert g["attempts"] == 3
    assert g["error"] is None
    assert got["verification_state"] == "verified"
    assert got["cost_verified_usd"] == pytest.approx(0.5, abs=1e-8)
    assert got["mismatch"] is False


def test_ac_64_d_one_of_two(client, store, new_user, new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    usage = {"cost_reported_usd": 0.5,
             "generation_ids": ["gen-a", "gen-x"]}
    t, run_id, w = finished(client, A, M, proj, usage=usage)
    R = Recorder(fake({"gen-a": rec(0.2)}))
    at(0)
    assert drain(store, R) == 2
    got = get_run(client, M["headers"], run_id)
    by_id = {g["provider_generation_id"]: g for g in got["generations"]}
    assert by_id["gen-a"]["state"] == "verified"
    assert by_id["gen-x"]["state"] == "pending"
    assert got["verification_state"] == "pending"
    for second in (30, 90, 210, 510):
        at(second)
        assert step(store, R) is True
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "failed"
    assert got["verification_error"] == \
        "1 of 2 generation records unavailable"
    assert got["cost_verified_usd"] is None
    by_id = {g["provider_generation_id"]: g for g in got["generations"]}
    assert by_id["gen-a"]["state"] == "verified"
    assert by_id["gen-a"]["attempts"] == 1


# --- AC-65: a permanent error -------------------------------------------------


def test_ac_65_a_permanent_error_fails_at_once(client, store, new_user,
                                               new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    usage = {"cost_reported_usd": 0.5, "generation_ids": ["gen-x"]}
    t, run_id, w = finished(client, A, M, proj, usage=usage)
    R = Recorder(fake({"gen-x": perr("401", False)}))
    at(0)
    assert step(store, R) is True
    got = get_run(client, M["headers"], run_id)
    g = got["generations"][0]
    assert g["state"] == "failed"
    assert g["attempts"] == 1
    assert g["error"] == "401"
    assert got["verification_state"] == "failed"
    assert got["verification_error"] == "1 of 1 generation records unavailable"
    assert len(cost_events(client, M["headers"], t)) == 1
    assert len(R.calls) == 1
    at(0)
    assert step(store, R) is False
    at(100000)
    assert step(store, R) is False


def test_ac_65_b_beside_a_good_one(client, store, new_user, new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    usage = {"cost_reported_usd": 0.5,
             "generation_ids": ["gen-a", "gen-x"]}
    t, run_id, w = finished(client, A, M, proj, usage=usage)
    R = Recorder(fake({"gen-a": rec(0.2), "gen-x": perr("403", False)}))
    at(0)
    assert drain(store, R) == 2
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "failed"
    assert got["verification_error"] == \
        "1 of 2 generation records unavailable"
    assert got["cost_verified_usd"] is None
    assert got["cost_usd"] == pytest.approx(0.5, abs=1e-8)
    by_id = {g["provider_generation_id"]: g for g in got["generations"]}
    assert by_id["gen-a"]["state"] == "verified"
    assert by_id["gen-a"]["cost_usd"] == pytest.approx(0.2, abs=1e-8)


def test_ac_65_c_the_real_client_without_a_key(client, store, new_user,
                                               new_project, monkeypatch):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    w = openrouter_worker(client, A)
    E = w["endpoint_id"]
    t = api_ticket(client, M, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "release",
                   {"usage": {"cost_reported_usd": 0.5,
                              "generation_ids": ["gen-x"]}})
    assert r.status_code == 200, r.text
    client_, calls = or_client(ok(data()))
    with store.transaction("system") as tx:
        ep = tx.get("model_endpoints", {"id": E})
    name = ep["name"].upper()
    name = "".join(ch if ch.isalnum() else "_" for ch in name)
    monkeypatch.delenv("CLOCKWORK_PROVIDER_KEY_" + name, raising=False)
    at(0)
    assert step(store, client_) is True
    got = get_run(client, M["headers"], run_id)
    g = got["generations"][0]
    assert g["state"] == "failed"
    assert g["attempts"] == 1
    assert g["error"] == "provider key not configured"
    assert calls == []


# --- AC-66: the model mismatch -------------------------------------------------


def _ac66_setup(client, store, new_user, new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    t, run_id, w = finished(client, A, M, proj, usage=U81)
    return t, run_id, w, M


def _list_runs(client, headers, **params):
    r = client.get("/api/v1/runs", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_ac_66_a_the_reported_model_is_absent(client, store, new_user,
                                              new_project):
    t, run_id, w, M = _ac66_setup(client, store, new_user, new_project)
    mapping = {k: rec(v, model="vendor/model-y")
               for k, v in [("gen-aaa", 0.00310), ("gen-bbb", 0.00295),
                            ("gen-ccc", 0.00286), ("gen-ddd", 0.00270)]}
    R = Recorder(fake(mapping))
    at(0)
    assert drain(store, R) == 4
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "verified"
    assert got["mismatch"] is True
    assert got["mismatch_reasons"] == ["model"]
    assert got["model_used_verified"] == "vendor/model-y"
    assert got["models_verified"] == ["vendor/model-y"]
    assert got["model_used"] == "vendor/model-y"
    assert got["model_used_reported"] == "vendor/model-x"
    assert got["cost_usd"] == pytest.approx(0.01161, abs=1e-8)
    cv = cost_events(client, M["headers"], t)
    assert len(cv) == 1
    assert cv[0]["detail"] == {"verification_state": "verified",
                               "mismatch": True, "mismatch_reasons": ["model"]}
    body = _list_runs(client, M["headers"], mismatch="true")
    assert {x["id"] for x in body["items"]} == {run_id}
    body = _list_runs(client, M["headers"], mismatch="false",
                      verification_state="verified")
    assert body["items"] == []


def test_ac_66_b_present_among_several(client, store, new_user, new_project):
    t, run_id, w, M = _ac66_setup(client, store, new_user, new_project)
    mapping = {"gen-aaa": rec(0.00310), "gen-bbb": rec(0.00295),
               "gen-ccc": rec(0.00286, model="vendor/model-y"),
               "gen-ddd": rec(0.00270, model="vendor/model-y")}
    R = Recorder(fake(mapping))
    at(0)
    assert drain(store, R) == 4
    got = get_run(client, M["headers"], run_id)
    assert got["mismatch"] is False
    assert got["mismatch_reasons"] == []
    assert got["models_verified"] == ["vendor/model-x", "vendor/model-y"]
    assert got["model_used_verified"] == "vendor/model-x"


def test_ac_66_c_both_reasons(client, store, new_user, new_project):
    t, run_id, w, M = _ac66_setup(client, store, new_user, new_project)
    mapping = {k: rec(0.005, model="vendor/model-y")
               for k in ("gen-aaa", "gen-bbb", "gen-ccc", "gen-ddd")}
    R = Recorder(fake(mapping))
    at(0)
    assert drain(store, R) == 4
    got = get_run(client, M["headers"], run_id)
    assert got["mismatch_reasons"] == ["model", "cost"]


# --- AC-67: POST /runs/{id}/verify ---------------------------------------------


def test_ac_67_a_the_flow(client, store, new_user, new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    t, run_id, w = finished(client, A, M, proj, usage=U81)
    E = w["endpoint_id"]
    mapping = dict(records_83())
    mapping["gen-ccc"] = perr("401", False)
    R = Recorder(fake(mapping))
    at(0)
    assert drain(store, R) == 4
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "failed"
    assert got["verification_error"] == \
        "1 of 4 generation records unavailable"
    at(1000)
    r = verify(client, A, run_id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert list(body.keys()) == RUN_KEYS
    assert body["verification_state"] == "pending"
    assert body["verification_error"] is None
    assert body["cost_verified_usd"] is None
    assert body["cost_usd"] == pytest.approx(0.01145, abs=1e-8)
    got = get_run(client, M["headers"], run_id)
    by_id = {g["provider_generation_id"]: g for g in got["generations"]}
    g = by_id["gen-ccc"]
    assert g["state"] == "pending"
    assert g["attempts"] == 0
    assert g["next_attempt_at"] == ts(T + timedelta(seconds=1000))
    assert g["updated_by"] == A["ref"]
    for gid in ("gen-aaa", "gen-bbb", "gen-ddd"):
        assert by_id[gid]["state"] == "verified"
        assert by_id[gid]["attempts"] == 1
    assert len(cost_events(client, M["headers"], t)) == 1
    R2 = Recorder(fake(records_83()))
    assert drain(store, R2) == 1
    assert R2.calls == [(E, "gen-ccc")]
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "verified"
    assert got["cost_verified_usd"] == pytest.approx(0.01161, abs=1e-8)
    assert got["mismatch"] is False
    cv = cost_events(client, M["headers"], t)
    assert len(cv) == 2
    assert cv[0]["detail"]["verification_state"] == "failed"
    assert cv[1]["detail"]["verification_state"] == "verified"


def test_ac_67_b_after_the_schedule_ran_out(client, store, new_user,
                                            new_project):
    t, run_id, w, M = _ac64_setup(client, store, new_user, new_project)
    R = Recorder(fake({}))
    for second in (0, 30, 90, 210, 510):
        at(second)
        assert step(store, R) is True
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "failed"
    at(600)
    r = verify(client, new_user(role="admin"), run_id)
    assert r.status_code == 200, r.text
    assert r.json()["verification_state"] == "pending"
    R2 = Recorder(fake({"gen-x": rec(0.5)}))
    assert step(store, R2) is True
    got = get_run(client, M["headers"], run_id)
    g = got["generations"][0]
    assert g["state"] == "verified"
    assert g["attempts"] == 1
    assert got["verification_state"] == "verified"


def _ac67_who_setup(client, store, new_user, new_project):
    at(0)
    A = new_user(role="admin")
    O = new_user(role="owner")
    M = new_user(role="member")
    U = new_user(role="member")
    V = new_user(role="member")
    P = new_user(role="viewer")
    D = new_user(role="admin")
    proj = new_project(key="PRJ", grants={U["id"]: "none", V["id"]: "viewer",
                                           P["id"]: "admin",
                                           D["id"]: "member"})
    w = openrouter_worker(client, A)
    t = api_ticket(client, M, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "release", {})
    assert r.status_code == 200, r.text
    return (A, O, M, U, V, P, D, w, t, run_id)


def _fail_generation(store, client, M, run_id):
    from clockwork import clock as _clock
    from clockwork import ids as _ids
    got = get_run(client, M["headers"], run_id)
    gens = got["generations"]
    if gens:
        gen_id = gens[0]["id"]
    else:
        with store.transaction("system") as tx:
            row = tx.insert("run_generations", {
                "id": _ids.new_id(), "run_id": run_id,
                "provider_generation_id": "gen-x", "state": "pending",
                "attempts": 0, "next_attempt_at": _clock.now()})
        gen_id = row["id"]
    store_update(store, "run_generations", gen_id, state="failed",
                 attempts=5, error="provider record not found")
    return gen_id




def test_ac_67_c_who(client, store, new_user, new_project):
    (A, O, M, U, V, P, D, w, t, run_id) = _ac67_who_setup(
        client, store, new_user, new_project)
    _fail_generation(store, client, M, run_id)
    r = verify(client, {"headers": {}}, run_id)
    expect_error(r, 401, "unauthenticated")
    r = verify(client, A, "00000000-0000-0000-0000-000000000000")
    expect_error(r, 404, "not_found")
    r = verify(client, U, run_id)
    expect_error(r, 404, "not_found")
    r = verify(client, M, run_id)
    expect_error(r, 403, "forbidden")
    r = verify(client, V, run_id)
    expect_error(r, 403, "forbidden")
    r = verify(client, D, run_id)
    expect_error(r, 403, "forbidden")
    r = verify(client, w, run_id)
    expect_error(r, 403, "forbidden")
    r = verify(client, api_agent(client, A, role="verifier"), run_id)
    expect_error(r, 403, "forbidden")
    r = verify(client, api_agent(client, A, role="runner"), run_id)
    expect_error(r, 403, "forbidden")
    got = get_run(client, M["headers"], run_id)
    g = got["generations"][0]
    assert g["state"] == "failed"
    assert g["attempts"] == 5
    r = verify(client, P, run_id)
    assert r.status_code == 200, r.text
    r = verify(client, A, run_id)
    assert r.status_code == 200, r.text
    r = verify(client, O, run_id)
    assert r.status_code == 200, r.text


def test_ac_67_d_a_bad_body(client, store, new_user, new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    w = openrouter_worker(client, A)
    t = api_ticket(client, M, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "release", {})
    assert r.status_code == 200, r.text
    gen_id = _fail_generation(store, client, M, run_id)
    r = verify(client, A, run_id, body={"x": 1})
    body = expect_error(r, 422, "validation_failed")
    assert "x" in named_fields(body)
    got = get_run(client, M["headers"], run_id)
    g = [x for x in got["generations"] if x["id"] == gen_id][0]
    assert g["state"] == "failed"
    r = verify(client, A, run_id)
    assert r.status_code == 200, r.text


def test_ac_67_e_nothing_to_requeue(client, store, new_user, new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    t, run_id, w = finished(client, A, M, proj, usage=U81)
    R = Recorder(fake(records_83()))
    at(0)
    assert drain(store, R) == 4
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "verified"
    r = verify(client, A, run_id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["verification_state"] == "verified"
    assert body["cost_verified_usd"] == pytest.approx(0.01161, abs=1e-8)
    got = get_run(client, M["headers"], run_id)
    for g in got["generations"]:
        assert g["attempts"] == 1
    assert len(cost_events(client, M["headers"], t)) == 1
    assert step(store, R) is False
    t2, run_id2, w2 = finished(client, A, M, proj)
    got = get_run(client, M["headers"], run_id2)
    assert got["verification_state"] == "failed"
    assert got["verification_error"] == "no generation ids reported"
    assert len(cost_events(client, M["headers"], t2)) == 1
    r = verify(client, A, run_id2)
    assert r.status_code == 200, r.text
    assert r.json()["verification_state"] == "failed"
    assert r.json()["verification_error"] == "no generation ids reported"
    assert len(cost_events(client, M["headers"], t2)) == 1


def test_ac_67_f_other_runs(client, store, new_user, new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    w = openrouter_worker(client, A)
    t = api_ticket(client, M, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = verify(client, A, run_id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["verification_state"] == "pending"
    assert body["state"] == "running"
    lw = api_agent(client, A)
    t2 = api_ticket(client, M, proj)
    r = claim(client, lw, t2)
    assert r.status_code == 201, r.text
    run_id2 = r.json()["run"]["id"]
    r = run_action(client, lw, run_id2, "release", {})
    assert r.status_code == 200, r.text
    r = verify(client, A, run_id2)
    assert r.status_code == 200, r.text
    assert r.json()["verification_state"] == "not_applicable"

CLOUD_USAGE_68 = {"model_used": "vendor/model-x",
                  "tokens": {"input": 12500, "output": 3200,
                             "cache_read": 8000},
                  "cost_reported_usd": 0.01145}


def test_ac_68_a_local_endpoint(client, store, new_user, new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    w = api_agent(client, A)
    t = api_ticket(client, M, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "not_applicable"
    r = run_action(client, w, run_id, "release", {"usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "not_applicable"
    assert got["cost_usd"] == pytest.approx(0.00875, abs=1e-8)
    R = Recorder(fake({}))
    assert step(store, R) is False
    assert R.calls == []
    assert cost_events(client, M["headers"], t) == []
    assert got["generations"] == []


def test_ac_68_b_cloud_without_provider_api(client, store, new_user,
                                            new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    w = plain_cloud_worker(client, A)
    t = api_ticket(client, M, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "release",
                   {"usage": CLOUD_USAGE_68})
    assert r.status_code == 200, r.text
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "not_applicable"
    assert got["cost_usd"] == pytest.approx(0.01145, abs=1e-8)
    assert got["cost_verified_usd"] is None
    R = Recorder(fake({}))
    assert step(store, R) is False
    assert R.calls == []
    assert cost_events(client, M["headers"], t) == []


def test_ac_68_c_beside_an_openrouter_run(client, store, new_user,
                                          new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    lw = api_agent(client, A)
    t = api_ticket(client, M, proj)
    r = claim(client, lw, t)
    assert r.status_code == 201, r.text
    local_run_id = r.json()["run"]["id"]
    r = run_action(client, lw, local_run_id, "release",
                   {"usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text
    t2, run_id, w = finished(client, A, M, proj, usage=U81)
    E = w["endpoint_id"]
    R = Recorder(fake(records_83()))
    at(0)
    assert drain(store, R) == 4
    assert R.calls and all(c[0] == E for c in R.calls)
    got = get_run(client, M["headers"], local_run_id)
    assert got["verification_state"] == "not_applicable"
    got = get_run(client, M["headers"], run_id)
    assert got["verification_state"] == "verified"


def test_ac_68_d_verify_does_not_start_it(client, store, new_user,
                                          new_project):
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    proj = new_project(key="PRJ", grants={M["id"]: "member"})
    w = api_agent(client, A)
    t = api_ticket(client, M, proj)
    r = claim(client, w, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    r = run_action(client, w, run_id, "release", {"usage": LOCAL_USAGE})
    assert r.status_code == 200, r.text
    r = verify(client, A, run_id)
    assert r.status_code == 200, r.text
    assert r.json()["verification_state"] == "not_applicable"
    R = Recorder(fake({}))
    assert step(store, R) is False
    assert R.calls == []
