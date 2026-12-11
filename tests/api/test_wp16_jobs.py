"""AC-87, the static parts of AC-88 and AC-89 (WP-16 job A1).

Helpers are copied unchanged from tests/api/test_wp11_verification.py and
tests/api/test_wp10_sweeper.py; the fixture-like helpers of the WP-11 file
(provider, step, drain) are renamed because this job must not define fixtures.
"""

import contextlib
import json
import os
import re
import threading
import time
import pytest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from fastapi.testclient import TestClient
from clockwork import clock
from clockwork.present import ts

def _provider_module():
    import clockwork.provider as p
    return p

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
    p = _provider_module()
    return p.GenerationRecord(model=model, cost_usd=cost,
                              tokens_input=tokens_input,
                              tokens_output=tokens_output,
                              tokens_cache_read=tokens_cache_read)


def perr(message, retryable):
    p = _provider_module()
    return p.ProviderError(message, retryable)


def fake(mapping):
    p = _provider_module()
    return p.FakeProviderClient(mapping)


def records_83():
    return {"gen-aaa": rec(0.00310), "gen-bbb": rec(0.00295),
            "gen-ccc": rec(0.00286), "gen-ddd": rec(0.00270)}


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


ROOT = Path(__file__).resolve().parents[2]


def job_settings(**over):
    from clockwork.config import Settings
    kw = {"database_url": "unused",
          "sweep_interval_seconds": 0.05,
          "verify_interval_seconds": 0.05}
    kw.update(over)
    return Settings(**kw)


def wait_until(check, timeout=10):
    value = check()
    deadline = time.monotonic() + timeout
    while not value and time.monotonic() < deadline:
        threading.Event().wait(0.05)
        value = check()
    return value


@contextlib.contextmanager
def running_jobs(store, provider, settings):
    from clockwork.jobs import start_jobs
    stop = threading.Event()
    threads = start_jobs(store, provider, settings, stop)
    try:
        yield stop, threads
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=10)
        assert not any(t.is_alive() for t in threads)


def lifespan_env(monkeypatch, jobs):
    monkeypatch.setenv("CLOCKWORK_DATABASE_URL",
                       os.environ["CLOCKWORK_TEST_DATABASE_URL"])
    if jobs is None:
        monkeypatch.delenv("CLOCKWORK_JOBS_ENABLED", raising=False)
    else:
        monkeypatch.setenv("CLOCKWORK_JOBS_ENABLED", jobs)
    monkeypatch.setenv("CLOCKWORK_SWEEP_INTERVAL_SECONDS", "1")
    monkeypatch.setenv("CLOCKWORK_VERIFY_INTERVAL_SECONDS", "1")
    monkeypatch.delenv("CLOCKWORK_BOOTSTRAP_EMAIL", raising=False)
    monkeypatch.delenv("CLOCKWORK_BOOTSTRAP_PASSWORD", raising=False)
    monkeypatch.delenv("CLOCKWORK_HEARTBEAT_TIMEOUT_SECONDS", raising=False)


def record_jobs_calls(monkeypatch):
    import clockwork.main
    import clockwork.jobs
    real = clockwork.jobs.start_jobs
    calls = []

    def spy(store, provider, settings, stop):
        threads = real(store, provider, settings, stop)
        calls.append({"store": store, "provider": provider,
                      "settings": settings, "stop": stop, "threads": threads})
        return threads

    monkeypatch.setattr(clockwork.main, "start_jobs", spy)
    return calls


# --- group A: start_jobs called by the test ---------------------------------

def test_ac_87_a_two_daemon_threads_start_and_stop(client, store, new_user, new_project, monkeypatch):
    from clockwork.jobs import start_jobs
    at(0)
    sweep_calls = []
    verify_calls = []

    def fake_sweep(s, st):
        sweep_calls.append(1)

    def fake_verify(s, p):
        verify_calls.append(1)
        return False

    monkeypatch.setattr("clockwork.jobs.sweep_once", fake_sweep)
    monkeypatch.setattr("clockwork.jobs.verify_once", fake_verify)
    with running_jobs(store, None, job_settings()) as (stop, threads):
        assert isinstance(threads, list) and len(threads) == 2
        for thread in threads:
            assert isinstance(thread, threading.Thread)
            assert thread.daemon is True
            assert thread.is_alive()
        assert not stop.is_set()
        assert wait_until(lambda: len(sweep_calls) >= 1)
        assert wait_until(lambda: len(verify_calls) >= 1)
    assert stop.is_set()
    assert not any(t.is_alive() for t in threads)


def test_ac_87_b_stop_ends_a_long_wait(client, store, new_user, new_project, monkeypatch):
    from clockwork.jobs import start_jobs
    at(0)
    sweep_calls = []
    verify_calls = []

    def fake_sweep(s, st):
        sweep_calls.append(1)

    def fake_verify(s, p):
        verify_calls.append(1)
        return False

    monkeypatch.setattr("clockwork.jobs.sweep_once", fake_sweep)
    monkeypatch.setattr("clockwork.jobs.verify_once", fake_verify)
    with running_jobs(store, None, job_settings(sweep_interval_seconds=3600,
                                               verify_interval_seconds=3600)) as (stop, threads):
        pass
    assert sweep_calls == []
    assert verify_calls == []
    assert not any(t.is_alive() for t in threads)


def test_ac_87_c_stale_run_abandoned_by_the_thread(client, store, new_user, new_project):
    from clockwork.jobs import start_jobs
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(grants={M["id"]: "member"})
    t1, run1, w1 = hold(client, A, M, P)
    run1_id = run1["id"]
    at(100)
    t2, run2, w2 = hold(client, A, M, P)
    run2_id = run2["id"]
    with running_jobs(store, fake({}), job_settings()):
        at(121)
        assert wait_until(lambda: get_run(client, A["headers"], run1_id)["state"] == "abandoned")
        r1 = get_run(client, A["headers"], run1_id)
        assert r1["finished_at"] == ts(T + timedelta(seconds=121))
        tk1 = get_ticket(client, A["headers"], t1)
        assert tk1["status"] == "open"
        assert tk1["claimant_run_id"] is None
        assert tk1["timeout_count"] == 1
        assert tk1["attempt_count"] == 0
        ev = [e for e in events_of(client, A["headers"], t1) if e["kind"] == "run_abandoned"]
        assert len(ev) == 1
        assert ev[0]["created_by"] == "system"
        r2 = get_run(client, A["headers"], run2_id)
        assert r2["state"] == "running"
        tk2 = get_ticket(client, A["headers"], t2)
        assert tk2["status"] == "in_progress"


def test_ac_87_d_timeout_setting_is_used(client, store, new_user, new_project):
    from clockwork.jobs import start_jobs
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(grants={M["id"]: "member"})
    t1, run1, w1 = hold(client, A, M, P)
    run1_id = run1["id"]
    at(5)
    t2, run2, w2 = hold(client, A, M, P)
    run2_id = run2["id"]
    with running_jobs(store, fake({}), job_settings(heartbeat_timeout_seconds=10)):
        at(11)
        assert wait_until(lambda: get_run(client, A["headers"], run1_id)["state"] == "abandoned")
        assert get_run(client, A["headers"], run2_id)["state"] == "running"


def test_s137_a_failed_pass_is_logged_and_the_next_pass_runs(client, store, new_user, new_project, monkeypatch, caplog):
    from clockwork.jobs import start_jobs
    at(0)
    second = threading.Event()
    failed_once = threading.Event()

    def fake_sweep(s, st):
        if not failed_once.is_set():
            failed_once.set()
            raise RuntimeError("boom")
        second.set()

    def fake_verify(s, p):
        return False

    monkeypatch.setattr("clockwork.jobs.sweep_once", fake_sweep)
    monkeypatch.setattr("clockwork.jobs.verify_once", fake_verify)
    with running_jobs(store, None, job_settings()) as (stop, threads):
        assert second.wait(timeout=10)
        assert all(t.is_alive() for t in threads)
    recs = [r for r in caplog.records
            if r.name == "clockwork.jobs" and r.levelname == "ERROR"
            and r.getMessage() == "job pass failed" and r.exc_info]
    assert recs


def test_s137_b_verify_thread_verifies_the_83_run(client, store, new_user, new_project):
    from clockwork.jobs import start_jobs
    at(0)
    A = new_user(role="admin")
    M = new_user(role="member")
    P = new_project(grants={M["id"]: "member"})
    t, run_id, w = finished(client, A, M, P, usage=U81)
    assert get_run(client, A["headers"], run_id)["verification_state"] == "pending"
    at(60)
    with running_jobs(store, fake(records_83()), job_settings()):
        assert wait_until(lambda: get_run(client, A["headers"], run_id)["verification_state"] == "verified")
    r = get_run(client, A["headers"], run_id)
    assert r["cost_verified_usd"] == pytest.approx(0.01161, abs=1e-8)
    assert r["cost_usd"] == pytest.approx(0.01161, abs=1e-8)
    assert r["mismatch"] is False
    for gen in r["generations"]:
        assert gen["state"] == "verified"
    ev = [e for e in events_of(client, A["headers"], t) if e["kind"] == "cost_verified"]
    assert len(ev) == 1


# --- group B: the lifespan starts (and stops) the jobs -----------------------


def test_ac_87_e_jobs_disabled_no_job_thread(store, new_user, new_project, monkeypatch):
    from clockwork.jobs import start_jobs
    from clockwork import runtime
    from clockwork.main import create_app

    lifespan_env(monkeypatch, "false")
    calls = record_jobs_calls(monkeypatch)
    try:
        with TestClient(create_app()) as c:
            assert c.get("/healthz").status_code == 200
            assert c.get("/readyz").status_code == 200
    finally:
        runtime.configure(None, None, None)
        clock.set_for_tests(None)
    assert calls == []


def test_ac_87_f_jobs_enabled_starts_and_stops(store, new_user, new_project, monkeypatch):
    from clockwork.jobs import start_jobs
    from clockwork import runtime
    from clockwork.main import create_app

    lifespan_env(monkeypatch, "true")
    calls = record_jobs_calls(monkeypatch)
    try:
        with TestClient(create_app()) as c:
            assert wait_until(lambda: len(calls) == 1)
            k = calls[0]
            assert k["store"] is runtime.get_store()
            assert k["provider"] is runtime.get_provider()
            assert k["settings"] is runtime.get_settings()
            assert k["settings"].jobs_enabled is True
            assert isinstance(k["stop"], threading.Event)
            assert not k["stop"].is_set()
            assert isinstance(k["threads"], list) and len(k["threads"]) == 2
            for thread in k["threads"]:
                assert isinstance(thread, threading.Thread)
                assert thread.daemon is True
                assert thread.is_alive()
            assert c.get("/healthz").status_code == 200
    finally:
        runtime.configure(None, None, None)
        clock.set_for_tests(None)
    assert calls[0]["stop"].is_set()
    assert not any(t.is_alive() for t in calls[0]["threads"])
    assert len(calls) == 1


def test_ac_87_g_enabled_is_the_default(store, new_user, new_project, monkeypatch):
    from clockwork.jobs import start_jobs
    from clockwork import runtime
    from clockwork.main import create_app

    lifespan_env(monkeypatch, None)
    calls = record_jobs_calls(monkeypatch)
    try:
        with TestClient(create_app()) as c:
            assert wait_until(lambda: len(calls) == 1)
    finally:
        runtime.configure(None, None, None)
        clock.set_for_tests(None)
    assert len(calls) == 1


def test_ac_87_h_lifespan_abandons_a_stale_run(store, new_user, new_project, monkeypatch):
    from clockwork.jobs import start_jobs
    from clockwork import runtime
    from clockwork.main import create_app

    lifespan_env(monkeypatch, "true")
    try:
        with TestClient(create_app()) as c:
            at(0)
            A = new_user(role="admin")
            M = new_user(role="member")
            P = new_project(grants={M["id"]: "member"})
            t, run, w = hold(c, A, M, P)
            run_id = run["id"]
            at(121)
            assert wait_until(
                lambda: get_run(c, A["headers"], run_id)["state"] == "abandoned",
                timeout=5)
            r = get_run(c, A["headers"], run_id)
            assert r["finished_at"] == ts(T + timedelta(seconds=121))
            tk = get_ticket(c, A["headers"], t)
            assert tk["status"] == "open"
            assert tk["timeout_count"] == 1
            ev = [e for e in events_of(c, A["headers"], t)
                  if e["kind"] == "run_abandoned"]
            assert len(ev) == 1
            assert ev[0]["created_by"] == "system"
    finally:
        runtime.configure(None, None, None)
        clock.set_for_tests(None)


def test_s138_a_jobs_stop_before_the_store_closes(store, new_user, new_project, monkeypatch):
    from clockwork.jobs import start_jobs
    from clockwork import runtime
    from clockwork.main import create_app

    lifespan_env(monkeypatch, "true")
    calls = record_jobs_calls(monkeypatch)
    seen = []
    try:
        with TestClient(create_app()) as c:
            assert wait_until(lambda: len(calls) == 1)
            k = calls[0]
            s = runtime.get_store()
            real_close = s.close

            def close():
                seen.append((k["stop"].is_set(),
                             [t.is_alive() for t in k["threads"]]))
                return real_close()

            s.close = close
    finally:
        runtime.configure(None, None, None)
        clock.set_for_tests(None)
    assert seen == [(True, [False, False])]


# --- group C: static checks ---------------------------------------------------

def test_ac_88_a_dockerfile_is_the_block_of_138(store):
    text = (ROOT / "spec" / "13-implementation.md").read_text()
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if line == "```dockerfile":
            start = i + 1
            break
    assert start is not None
    end = next(i for i in range(start, len(lines)) if lines[i] == "```")
    expected = "\n".join(lines[start:end]) + "\n"
    assert len(expected.splitlines()) == 8
    assert expected.splitlines()[0] == "FROM registry.suse.com/bci/python:3.14"
    assert "USER 1000" in expected
    assert "EXPOSE 8080" in expected
    assert '"--port", "8080"' in expected
    assert (ROOT / "Dockerfile").read_text() == expected


def test_ac_88_b_main_ends_with_app(store):
    text = (ROOT / "clockwork" / "main.py").read_text()
    last = [line for line in text.splitlines() if line.strip()][-1]
    assert last == "app = create_app()"


def test_ac_89_a_no_sql_under_tests_store(store):
    files = sorted((ROOT / "tests" / "store").glob("*.py"))
    assert len(files) >= 4
    for path in files:
        text = path.read_text()
        for needle in ("SELECT ", "INSERT INTO", "UPDATE ", "DELETE FROM",
                       "TRUNCATE", "CREATE TABLE", "execute(", ".conn"):
            assert needle not in text, "{} contains {!r}".format(path, needle)


def test_ac_89_b_psycopg_only_in_the_store(store):
    files = [p for p in sorted((ROOT / "clockwork").rglob("*.py"))
             if "store" not in p.parts]
    assert len(files) >= 20
    for path in files:
        for line in path.read_text().splitlines():
            assert not re.match(r"^\s*(import|from)\s+psycopg", line), \
                "{} imports psycopg: {}".format(path, line)
