"""WP-13: AC-74 to AC-77. The MCP server (14.14)."""

import asyncio
import json
import os
import socket
import threading
import time
from datetime import datetime, timezone

import pytest
import uvicorn

from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from clockwork import clock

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
    r = run_action(client, worker, run_id, "complete", {"result_summary": "did it"})
    assert r.status_code == 200, r.text
    return run_id


EXPECTED_DOCS = {
    'whoami': 'Return who you are: your principal, role and tier.',
    'list_projects': 'List the projects you can see.',
    'list_tickets': 'List tickets, newest first. Use ready=true to see only tickets that can be claimed.',
    'get_ticket': 'Get one ticket with its acceptance criteria and every earlier run, check result and verdict.',
    'create_ticket': 'Create a new ticket, for example a follow-up or a sub-task. State how success is judged in acceptance_criteria.',
    'add_comment': 'Add a comment to a ticket.',
    'claim_next': 'Claim the most urgent ticket you are allowed to work. Returns the ticket and your run, or nulls when there is nothing to do.',
    'claim_ticket': 'Claim one specific open ticket.',
    'complete_run': 'Report that your work on the run is finished. Describe what you did and where the result is. Give your confidence from 0 to 100 that the result meets the acceptance criteria, if you have one. An independent check decides whether it passes.',
    'fail_run': 'Report that you could not do the work, and why.',
    'release_run': 'Give the ticket back without a result, for example when a tool or service is unavailable.',
    'block_ticket': 'Stop work on your ticket because it needs a person or another ticket first. Say exactly what is needed.',
    'list_runs': 'List runs. Use awaiting=verdict or awaiting=check to find runs waiting for you.',
    'get_run': 'Get one run with its result summary, artifacts, usage and signals.',
    'record_check_result': 'Record the exit code of the machine check you executed for a run.',
    'hand_off_run': "Hand a run you were asked to review to a person instead of deciding it yourself, and say why. The ticket stays in review and shows your reason.",
    'record_verdict': "Record your independent verdict on a run: whether it meets the ticket's acceptance criteria. Leave score out to use the run's own confidence; give a score from 0 to 100 only when you have your own.",
    'get_cost_report': 'Get cost and quality figures grouped by the dimensions in group_by, for example "model".',
    'list_events': 'List what changed since event number `after`.',
}

# 6.3 lines 98-115: the argument names, required before "; optional", the rest optional.
EXPECTED_ARGS = {
    "whoami": (frozenset(), frozenset()),
    "list_projects": (frozenset(), frozenset({"status"})),
    "list_tickets": (frozenset(), frozenset({"project_id", "status", "type",
                                             "priority", "label", "ready",
                                             "limit", "cursor"})),
    "get_ticket": (frozenset({"ticket_id"}), frozenset()),
    "create_ticket": (frozenset({"project_id", "title", "acceptance_criteria"}),
                      frozenset({"description", "type", "priority", "parent_id",
                                 "labels", "depends_on",
                                 "machine_check_command"})),
    "add_comment": (frozenset({"ticket_id", "body"}), frozenset()),
    "claim_next": (frozenset(), frozenset({"project_id", "type",
                                           "min_tier_at_least"})),
    "claim_ticket": (frozenset({"ticket_id"}), frozenset()),
    "complete_run": (frozenset({"run_id", "result_summary"}),
                     frozenset({"artifacts", "confidence"})),
    "fail_run": (frozenset({"run_id", "error"}),
                 frozenset({"result_summary"})),
    "release_run": (frozenset({"run_id"}), frozenset({"reason"})),
    "block_ticket": (frozenset({"ticket_id", "reason"}), frozenset()),
    "list_runs": (frozenset(), frozenset({"ticket_id", "agent_id", "state",
                                          "awaiting", "limit", "cursor"})),
    "get_run": (frozenset({"run_id"}), frozenset()),
    "record_check_result": (frozenset({"run_id", "exit_code"}),
                            frozenset({"output_tail"})),
    "hand_off_run": (frozenset({"run_id", "reason"}), frozenset()),
    "record_verdict": (frozenset({"run_id", "passed"}),
                       frozenset({"score", "notes"})),
    "get_cost_report": (frozenset({"group_by"}),
                        frozenset({"date_from", "date_to", "project_id"})),
    "list_events": (frozenset(), frozenset({"after", "project_id", "limit"})),
}


@pytest.fixture(scope="module")
def mcp_port(store):
    """The app on 127.0.0.1 on a free port, one uvicorn for the whole file."""
    mp = pytest.MonkeyPatch()
    mp.setenv("CLOCKWORK_DATABASE_URL", os.environ["CLOCKWORK_TEST_DATABASE_URL"])
    mp.setenv("CLOCKWORK_JOBS_ENABLED", "false")
    mp.delenv("CLOCKWORK_BOOTSTRAP_EMAIL", raising=False)
    mp.delenv("CLOCKWORK_BOOTSTRAP_PASSWORD", raising=False)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    from clockwork.main import create_app
    config = uvicorn.Config(create_app(), host="127.0.0.1", port=port,
                            log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("the mcp app did not start")
        time.sleep(0.05)
    yield port
    server.should_exit = True
    thread.join(timeout=10)
    mp.undo()


NO_TOKEN = None


def bearer(caller):
    return {"Authorization": caller["headers"]["Authorization"]}


def mcp_session(port, headers, work):
    """Run one async block against the MCP endpoint with the given headers."""
    async def _run():
        async with create_mcp_http_client(headers=headers) as http:
            async with Client(streamable_http_client(
                    "http://127.0.0.1:%d/mcp/" % port, http_client=http)) as c:
                return await asyncio.wait_for(work(c), timeout=30)
    return asyncio.run(_run())


def mcp_tools(port, headers=None):
    return mcp_session(port, headers, lambda c: c.list_tools()).tools


def mcp_call(port, headers, tool, **args):
    return mcp_session(port, headers, lambda c: c.call_tool(tool, args))


def mcp_ok(port, caller, tool, **args):
    result = mcp_call(port, bearer(caller), tool, **args)
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def mcp_err(port, headers, tool, code, **args):
    result = mcp_call(port, headers, tool, **args)
    assert result.is_error, result.content[0].text
    assert result.content[0].text.startswith(
        "Error executing tool %s: %s: " % (tool, code)), result.content[0].text
    return result.content[0].text


# --- AC-74: the tool list ----------------------------------------------------


def test_ac_74_nineteen_names(client, mcp_port, new_user):
    owner = new_user(role="owner")
    worker = api_agent(client, owner)
    names = [t.name for t in mcp_tools(mcp_port, bearer(worker))]
    assert len(names) == 19
    assert len(set(names)) == 19
    assert set(names) == set(EXPECTED_DOCS)


def test_ac_74_not_hidden_per_role(client, mcp_port, new_user):
    owner = new_user(role="owner")
    worker = api_agent(client, owner)
    verifier = api_agent(client, owner, role="verifier")
    nobody = new_user(role="none")
    names = set(t.name for t in mcp_tools(mcp_port, bearer(worker)))
    assert names == set(EXPECTED_DOCS)
    assert set(t.name for t in mcp_tools(mcp_port, NO_TOKEN)) == names
    assert set(t.name for t in mcp_tools(mcp_port, bearer(verifier))) == names
    assert set(t.name for t in mcp_tools(mcp_port, bearer(nobody))) == names


def test_ac_74_docstrings(client, mcp_port, new_user):
    owner = new_user(role="owner")
    worker = api_agent(client, owner)
    for t in mcp_tools(mcp_port, bearer(worker)):
        assert t.description == EXPECTED_DOCS[t.name], t.name


def test_ac_74_arguments(client, mcp_port, new_user):
    owner = new_user(role="owner")
    worker = api_agent(client, owner)
    for t in mcp_tools(mcp_port, bearer(worker)):
        required, optional = EXPECTED_ARGS[t.name]
        props = set(t.input_schema.get("properties", {}))
        req = set(t.input_schema.get("required", []))
        assert props == required | optional, t.name
        assert req == required, t.name
        assert "ctx" not in props, t.name


# --- AC-77: what MCP leaves out ----------------------------------------------


def test_ac_77_no_usage_arguments(client, mcp_port, new_user):
    owner = new_user(role="owner")
    worker = api_agent(client, owner)
    for t in mcp_tools(mcp_port, bearer(worker)):
        for word in ("usage", "token", "cost", "heartbeat", "generation",
                     "latency"):
            for name in t.input_schema.get("properties", {}):
                assert word not in name, (t.name, name)
        assert "heartbeat" not in t.name
        assert "usage" not in t.name


def test_ac_77_usage_cannot_be_smuggled(client, mcp_port, new_user,
                                             new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    t = api_ticket(client, owner, project)
    r = claim(client, worker, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    out = mcp_ok(mcp_port, worker, "complete_run", run_id=run_id,
                 result_summary="did it",
                 usage={"tokens": {"input": 999}, "cost_reported_usd": 5})
    run = get_run(client, owner["headers"], run_id)
    assert run["tokens_input"] == 0
    assert run["tokens_output"] == 0
    assert run["cost_reported_usd"] is None


def test_ac_77_claim_next_nulls(client, mcp_port, new_user,
                                      new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    assert mcp_ok(mcp_port, worker, "claim_next") == {"ticket": None,
                                                      "run": None}
    high = api_ticket(client, owner, project, min_tier=4)
    assert mcp_ok(mcp_port, worker, "claim_next") == {"ticket": None,
                                                      "run": None}
    r = client.get("/api/v1/tickets/{}".format(high["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "open"
    low = api_ticket(client, owner, project)
    assert mcp_ok(mcp_port, worker, "claim_next",
                  project_id="NOPE") == {"ticket": None, "run": None}
    r = client.get("/api/v1/tickets/{}".format(low["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "open"


# --- AC-75: the four tools in sequence ----------------------------------------


def test_ac_75_sequence(client, mcp_port, new_user, new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    t = policy_ticket(client, owner, project)

    me = mcp_ok(mcp_port, worker, "whoami")
    r = client.get("/api/v1/auth/me", headers=worker["headers"])
    assert r.status_code == 200, r.text
    assert me == r.json()
    assert me["principal"] == worker["ref"]

    out = mcp_ok(mcp_port, worker, "claim_next")
    assert list(out.keys()) == ["ticket", "run"]
    assert list(out["ticket"].keys()) == TICKET_KEYS
    assert list(out["run"].keys()) == RUN_KEYS
    assert out["ticket"]["id"] == t["id"]
    assert out["ticket"]["status"] == "in_progress"
    assert out["ticket"]["claimant_run_id"] == out["run"]["id"]
    rest_ticket = get_ticket(client, owner["headers"], t)
    del rest_ticket["runs"]
    assert out["ticket"] == rest_ticket
    rest_run = get_run(client, owner["headers"], out["run"]["id"])
    del rest_run["generations"]
    assert out["run"] == rest_run
    assert out["run"]["agent_id"] == worker["id"]

    comment = mcp_ok(mcp_port, worker, "add_comment", ticket_id=t["ref"],
                     body="first note")
    r = client.get("/api/v1/tickets/{}/comments".format(t["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert comment == r.json()["items"][0]
    assert comment["body"] == "first note"
    assert comment["created_by"] == worker["ref"]

    done = mcp_ok(mcp_port, worker, "complete_run", run_id=out["run"]["id"],
                  result_summary="did it",
                  artifacts=[{"label": "pr", "url": "https://example.com/1"}])
    assert list(done.keys()) == ["ticket", "run"]
    assert done["ticket"]["status"] == "in_review"
    assert done["run"]["state"] == "completed"
    assert done["run"]["success_claimed"] is True
    assert done["run"]["result_summary"] == "did it"
    assert done["run"]["artifacts"] == [
        {"label": "pr", "url": "https://example.com/1"}]
    rest_ticket = get_ticket(client, owner["headers"], t)
    del rest_ticket["runs"]
    assert done["ticket"] == rest_ticket
    rest_run = get_run(client, owner["headers"], done["run"]["id"])
    del rest_run["generations"]
    assert done["run"] == rest_run

    r = client.get("/api/v1/tickets/{}/events".format(t["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200, r.text
    events = r.json()["items"]
    kinds = [e["kind"] for e in events]
    assert kinds[:4] == ["run_completed", "commented", "claimed", "created"]
    for e in events[:3]:
        assert e["created_by"] == worker["ref"]


def test_ac_75_claim_next_filters(client, mcp_port, new_user, new_project):
    owner = new_user(role="owner")
    first = new_project()
    second = new_project()
    worker = api_agent(client, owner)
    task = api_ticket(client, owner, first, type="task")
    bug = api_ticket(client, owner, second, type="bug")
    out = mcp_ok(mcp_port, worker, "claim_next", type="bug")
    assert out["ticket"]["id"] == bug["id"]
    out = mcp_ok(mcp_port, worker, "claim_next", project_id=first["key"])
    assert out["ticket"]["id"] == task["id"]


# --- 6.1 line 11: /mcp redirects to /mcp/ --------------------------------------


def test_s61_redirect(client):
    r = client.post("/mcp", json={}, follow_redirects=False)
    assert r.status_code == 307
    assert r.headers["location"].endswith("/mcp/")


# --- AC-76: errors -------------------------------------------------------------


def test_ac_76_unauthenticated(client, mcp_port, new_user, new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    t = api_ticket(client, owner, project)
    headers_list = [NO_TOKEN, {"Authorization": "Bearer cwk_nope"},
                    {"Authorization": "Basic abc"}]
    for h in headers_list:
        mcp_err(mcp_port, h, "whoami", "unauthenticated")
        mcp_err(mcp_port, h, "list_tickets", "unauthenticated")
        mcp_err(mcp_port, h, "claim_next", "unauthenticated")
        mcp_err(mcp_port, h, "add_comment", "unauthenticated",
                ticket_id=t["ref"], body="x")
    r = client.get("/api/v1/tickets/{}/comments".format(t["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["items"] == []
    r = client.get("/api/v1/tickets/{}".format(t["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "open"


def test_ac_76_self_verification(client, mcp_port, new_user, new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    t = policy_ticket(client, owner, project)
    run_id = in_review(client, worker, t)
    mcp_err(mcp_port, bearer(worker), "record_verdict", "self_verification",
            run_id=run_id, passed=True, score=90)
    assert get_run(client, owner["headers"], run_id)["verdict"] is None
    r = client.get("/api/v1/tickets/{}".format(t["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "in_review"
    verifier = api_agent(client, owner, role="verifier")
    out = mcp_ok(mcp_port, verifier, "record_verdict", run_id=run_id,
                 passed=True, score=90)
    assert list(out.keys()) == ["verdict", "ticket", "run"]
    assert out["verdict"]["passed"] is True
    assert out["verdict"]["score"] == 90
    assert out["ticket"]["status"] == "done"


def test_ac_76_forbidden_is_an_error_not_a_hidden_tool(client, mcp_port,
                                                        new_user, new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    t = api_ticket(client, owner, project)
    verifier = api_agent(client, owner, role="verifier")
    mcp_err(mcp_port, bearer(verifier), "claim_next", "forbidden")
    viewer = new_user(role="viewer")
    member = new_user(role="member")
    member_headers = member["headers"]
    r = client.put("/api/v1/projects/{}/permissions/{}"
                    .format(project["id"], member["id"]),
                    headers=owner["headers"],
                    json={"role": "member"})
    assert r.status_code in (200, 201), r.text
    mcp_err(mcp_port, bearer(viewer), "add_comment", "forbidden",
            ticket_id=t["ref"], body="x")
    mcp_err(mcp_port, member_headers, "claim_ticket", "forbidden",
            ticket_id=t["ref"])
    r = client.get("/api/v1/tickets/{}/comments".format(t["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["items"] == []
    r = client.get("/api/v1/tickets/{}".format(t["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "open"


def test_ac_76_not_found_before_forbidden(client, mcp_port, new_user,
                                          new_project):
    owner = new_user(role="owner")
    viewer = new_user(role="viewer")
    hid = new_project(grants={viewer["id"]: "none"})
    hid_ticket = api_ticket(client, owner, hid)
    vis = new_project(grants={viewer["id"]: "viewer"})
    vis_ticket = api_ticket(client, owner, vis)
    mcp_err(mcp_port, bearer(viewer), "get_ticket", "not_found",
            ticket_id=hid_ticket["ref"])
    mcp_err(mcp_port, bearer(viewer), "add_comment", "not_found",
            ticket_id=hid_ticket["ref"], body="x")
    out = mcp_ok(mcp_port, viewer, "get_ticket", ticket_id=vis_ticket["ref"])
    assert out["id"] == vis_ticket["id"]
    mcp_err(mcp_port, bearer(viewer), "add_comment", "forbidden",
            ticket_id=vis_ticket["ref"], body="x")
    mcp_err(mcp_port, bearer(viewer), "get_ticket", "not_found",
            ticket_id="NOPE-1")
    mcp_err(mcp_port, bearer(viewer), "get_run", "not_found", run_id="nope")


def test_ac_76_conflict_codes(client, mcp_port, new_user, new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    t = api_ticket(client, owner, project)
    r = claim(client, worker, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    text = mcp_err(mcp_port, bearer(worker), "claim_ticket", "ticket_not_open",
                   ticket_id=t["ref"])
    assert len(text.split(": ", 2)[2]) > 0
    r = complete(client, worker, run_id)
    assert r.status_code == 200, r.text
    text = mcp_err(mcp_port, bearer(worker), "complete_run",
                   "run_not_running", run_id=run_id,
                   result_summary="again")
    assert len(text.split(": ", 2)[2]) > 0


# --- 6.3: the reading tools against REST --------------------------------------


def rest(client, caller, path, **params):
    """GET /api/v1<path> as the caller; assert 200 and return the JSON."""
    r = client.get("/api/v1" + path, headers=caller["headers"], params=params)
    assert r.status_code == 200, r.text
    return r.json()


def world(client, new_user, new_project):
    """The standing world of 6.3: two projects, two tickets each, three agents."""
    owner = new_user(role="owner")
    member = new_user(role="member")
    vis = new_project(key="VIS", grants={member["id"]: "member"})
    hid = new_project(key="HID", grants={member["id"]: "none"})
    worker = api_agent(client, owner, role="worker")
    verifier = api_agent(client, owner, role="verifier")
    runner = api_agent(client, owner, role="runner")
    vis_open = api_ticket(client, owner, vis)
    vis_run = in_review(client, worker, policy_ticket(client, owner, vis))
    hid_open = api_ticket(client, owner, hid)
    hid_run = in_review(client, worker, policy_ticket(client, owner, hid))
    return {"owner": owner, "member": member, "vis": vis, "hid": hid,
            "worker": worker, "verifier": verifier, "runner": runner,
            "vis_open": vis_open, "vis_run": vis_run,
            "hid_open": hid_open, "hid_run": hid_run}


def test_s63_list_projects(client, mcp_port, new_user, new_project):
    w = world(client, new_user, new_project)
    member, worker = w["member"], w["worker"]
    out = mcp_ok(mcp_port, member, "list_projects")
    assert out == rest(client, member, "/projects")
    assert [p["key"] for p in out["items"]] == ["VIS"]
    out = mcp_ok(mcp_port, worker, "list_projects")
    assert out == rest(client, worker, "/projects")
    assert sorted(p["key"] for p in out["items"]) == ["HID", "VIS"]
    out = mcp_ok(mcp_port, worker, "list_projects", status="paused")
    assert out == rest(client, worker, "/projects", status="paused")
    assert out["items"] == []


def test_s63_list_tickets(client, mcp_port, new_user, new_project):
    w = world(client, new_user, new_project)
    member, worker, vis = w["member"], w["worker"], w["vis"]
    out = mcp_ok(mcp_port, member, "list_tickets")
    assert out == rest(client, member, "/tickets")
    assert len(out["items"]) == 2
    assert all(t["project_key"] != "HID" for t in out["items"])
    out = mcp_ok(mcp_port, worker, "list_tickets")
    assert out == rest(client, worker, "/tickets")
    assert len(out["items"]) == 4
    cases = [
        {"project_id": vis["key"]},
        {"status": "open,in_review"},
        {"ready": True},
        {"type": "task"},
        {"priority": "medium"},
        {"limit": 1},
        {"limit": 1, "cursor": None},
    ]
    for params in cases:
        m = {k: v for k, v in params.items() if v is not None}
        p = {k: (str(v).lower() if isinstance(v, bool) else v)
             for k, v in m.items()}
        out = mcp_ok(mcp_port, worker, "list_tickets", **m)
        assert out == rest(client, worker, "/tickets", **p), m
        if m.get("limit") == 1:
            assert len(out["items"]) <= 1
            if m.get("cursor") is None:
                # the second page holds the other ticket
                out2 = mcp_ok(mcp_port, worker, "list_tickets",
                              limit=1, cursor=out["next_cursor"])
                assert out2 == rest(client, worker, "/tickets",
                                    limit=1, cursor=out["next_cursor"])
                assert len(out2["items"]) == 1
                assert out2["items"][0]["id"] != out["items"][0]["id"]
    # one ticket gets the label through PATCH; the filter finds only it
    t = w["vis_open"]
    r = client.patch("/api/v1/tickets/{}".format(t["id"]),
                     headers=w["owner"]["headers"],
                     json={"labels": ["backend"]})
    assert r.status_code == 200, r.text
    out = mcp_ok(mcp_port, worker, "list_tickets", label="backend")
    assert out == rest(client, worker, "/tickets", label="backend")
    assert len(out["items"]) == 1
    assert out["items"][0]["labels"] == ["backend"]


def test_s63_get_ticket(client, mcp_port, new_user, new_project):
    w = world(client, new_user, new_project)
    owner = w["owner"]
    for ticket in (w["vis_open"], w["hid_open"]):
        out = mcp_ok(mcp_port, owner, "get_ticket", ticket_id=ticket["ref"])
        assert out == rest(client, owner, "/tickets/{}".format(ticket["id"]))
        out = mcp_ok(mcp_port, owner, "get_ticket", ticket_id=ticket["id"])
        assert out == rest(client, owner, "/tickets/{}".format(ticket["id"]))
    # the ticket that was claimed and completed (in_review): its runs list
    # has one run with state completed
    run = w["hid_run"]
    ticket = rest(client, owner, "/runs/{}".format(run))
    tref = ticket["ticket_ref"]
    out = mcp_ok(mcp_port, owner, "get_ticket", ticket_id=tref)
    assert out == rest(client, owner, "/tickets/{}".format(tref))
    assert len(out["runs"]) == 1
    assert out["runs"][0]["state"] == "completed"


def test_s63_list_runs_and_get_run(client, mcp_port, new_user, new_project):
    w = world(client, new_user, new_project)
    member, worker, verifier = w["member"], w["worker"], w["verifier"]
    out = mcp_ok(mcp_port, member, "list_runs")
    assert out == rest(client, member, "/runs")
    assert len(out["items"]) == 1
    assert out["items"][0]["id"] == w["vis_run"]
    out = mcp_ok(mcp_port, verifier, "list_runs", awaiting="verdict")
    assert out == rest(client, verifier, "/runs", awaiting="verdict")
    assert len(out["items"]) == 2
    # the in-review ticket: its run is completed, so both filters together
    # must return exactly that one run
    t = rest(client, member, "/runs/{}".format(w["vis_run"]))
    assert t["state"] == "completed"
    out = mcp_ok(mcp_port, member, "list_runs",
                 ticket_id=t["ticket_ref"], state="completed", limit=1)
    assert out == rest(client, member, "/runs",
                       ticket_id=t["ticket_ref"], state="completed", limit=1)
    assert len(out["items"]) == 1
    assert out["items"][0]["id"] == w["vis_run"]
    out = mcp_ok(mcp_port, worker, "list_runs", agent_id="me")
    assert out == rest(client, worker, "/runs", agent_id="me")
    assert len(out["items"]) == 2
    out = mcp_ok(mcp_port, worker, "get_run", run_id=w["vis_run"])
    assert out == rest(client, worker, "/runs/{}".format(w["vis_run"]))
    assert list(out.keys())[-1] == "generations"


def test_s63_list_events(client, mcp_port, new_user, new_project):
    w = world(client, new_user, new_project)
    member, worker = w["member"], w["worker"]
    out = mcp_ok(mcp_port, member, "list_events")
    assert out == rest(client, member, "/events")
    assert all(e["project_id"] == w["vis"]["id"] for e in out["items"])
    out = mcp_ok(mcp_port, worker, "list_events", after=2, limit=3)
    assert out == rest(client, worker, "/events", after=2, limit=3)
    assert len(out["items"]) == 3
    assert out["items"][0]["seq"] == 3
    assert out["next_after"] == 5
    out = mcp_ok(mcp_port, member, "list_events",
                 project_id=w["hid"]["key"])
    assert out == rest(client, member, "/events",
                       project_id=w["hid"]["key"])
    assert out["items"] == []


def test_s63_get_cost_report(client, mcp_port, new_user, new_project):
    T = "2026-06-01T12:00:00.000Z"
    clock.set_for_tests(datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc))
    try:
        w = world(client, new_user, new_project)
        member, worker, vis = w["member"], w["worker"], w["vis"]
        date_from, date_to = "2026-06-01T11:00:00.000Z", "2026-06-01T13:00:00.000Z"
        out = mcp_ok(mcp_port, member, "get_cost_report",
                     group_by="project,agent",
                     date_from=date_from, date_to=date_to)
        assert out == rest(client, member, "/reports/cost", **{
                           "group_by": "project,agent",
                           "from": date_from, "to": date_to})
        assert out["totals"]["runs"] == 1
        assert out["from"] == date_from
        out = mcp_ok(mcp_port, worker, "get_cost_report",
                     group_by="project,agent",
                     date_from=date_from, date_to=date_to)
        assert out == rest(client, worker, "/reports/cost", **{
                           "group_by": "project,agent",
                           "from": date_from, "to": date_to})
        assert out["totals"]["runs"] == 2
        out = mcp_ok(mcp_port, worker, "get_cost_report",
                     group_by="project,agent",
                     date_from=date_from, date_to=date_to,
                     project_id=vis["key"])
        assert out == rest(client, worker, "/reports/cost", **{
                           "group_by": "project,agent",
                           "from": date_from, "to": date_to,
                           "project_id": vis["key"]})
        assert out["totals"]["runs"] == 1
        mcp_err(mcp_port, bearer(worker), "get_cost_report",
                "validation_failed", group_by="bogus")
    finally:
        clock.set_for_tests(None)


# --- 6.3: the writing tools ----------------------------------------------------


def test_s63_create_ticket(client, mcp_port, new_user, new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    verifier = api_agent(client, owner, role="verifier")
    member = new_user(role="member")
    r = client.put("/api/v1/projects/{}/permissions/{}"
                    .format(project["id"], member["id"]),
                    headers=owner["headers"],
                    json={"role": "member"})
    assert r.status_code in (200, 201), r.text
    viewer = new_user(role="viewer")
    r = client.put("/api/v1/projects/{}/permissions/{}"
                    .format(project["id"], viewer["id"]),
                    headers=owner["headers"],
                    json={"role": "viewer"})
    assert r.status_code in (200, 201), r.text
    hid_member = new_user(role="member")
    hid = new_project(key="HIDC", grants={hid_member["id"]: "none"})
    # the three required arguments only
    out = mcp_ok(mcp_port, worker, "create_ticket", project_id=project["key"],
                 title="Follow-up", acceptance_criteria="works")
    body = get_ticket(client, owner["headers"], out)
    del body["runs"]
    assert out == body
    assert out["type"] == "task"
    assert out["priority"] == "medium"
    assert out["created_by"] == worker["ref"]
    ev = events_of(client, owner["headers"], out)
    assert ev[0]["kind"] == "created"
    first = out
    # all seven optional arguments
    out = mcp_ok(mcp_port, worker, "create_ticket",
                 project_id=project["key"],
                 title="The full one", acceptance_criteria="works",
                 description="because", type="bug", priority="high",
                 parent_id=first["ref"],
                 labels=["backend", "api"],
                 depends_on=[first["ref"]],
                 machine_check_command="pytest -q")
    assert out["title"] == "The full one"
    assert out["description"] == "because"
    assert out["type"] == "bug"
    assert out["priority"] == "high"
    assert out["parent_id"] == first["id"]
    assert out["labels"] == sorted(["backend", "api"])
    assert out["depends_on"] == [first["id"]]
    assert out["machine_check_command"] == "pytest -q"
    assert out["ready"] is False
    mcp_err(mcp_port, bearer(verifier), "create_ticket", "forbidden",
            project_id=project["key"], title="x",
            acceptance_criteria="y")
    mcp_err(mcp_port, bearer(viewer), "create_ticket", "forbidden",
            project_id=project["key"], title="x",
            acceptance_criteria="y")
    mcp_err(mcp_port, bearer(hid_member), "create_ticket", "not_found",
            project_id=hid["key"], title="x",
            acceptance_criteria="y")


def test_s63_claim_ticket(client, mcp_port, new_user, new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    t = api_ticket(client, owner, project)
    out = mcp_ok(mcp_port, worker, "claim_ticket", ticket_id=t["ref"])
    assert list(out.keys()) == ["ticket", "run"]
    rest_ticket = get_ticket(client, owner["headers"], t)
    del rest_ticket["runs"]
    assert out["ticket"] == rest_ticket
    rest_run = get_run(client, owner["headers"], out["run"]["id"])
    del rest_run["generations"]
    assert out["run"] == rest_run
    mcp_err(mcp_port, bearer(worker), "claim_ticket", "ticket_not_open",
            ticket_id=t["ref"])
    dep = api_ticket(client, owner, project)
    child = api_ticket(client, owner, project, depends_on=[dep["ref"]])
    mcp_err(mcp_port, bearer(worker), "claim_ticket", "dependencies_unmet",
            ticket_id=child["ref"])


def test_s63_fail_run(client, mcp_port, new_user, new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    verifier = api_agent(client, owner, role="verifier")
    t = api_ticket(client, owner, project)
    r = claim(client, worker, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    out = mcp_ok(mcp_port, worker, "fail_run", run_id=run_id,
                 error="tool crashed")
    assert list(out.keys()) == ["ticket", "run"]
    assert out["run"]["state"] == "failed"
    assert out["run"]["error"] == "tool crashed"
    assert out["run"]["result_summary"] is None
    assert out["ticket"]["status"] == "open"
    assert out["ticket"]["attempt_count"] == 1
    t2 = api_ticket(client, owner, project)
    r = claim(client, worker, t2)
    assert r.status_code == 201, r.text
    run_id2 = r.json()["run"]["id"]
    out = mcp_ok(mcp_port, worker, "fail_run", run_id=run_id2,
                 error="tool crashed", result_summary="half done")
    assert out["run"]["result_summary"] == "half done"
    mcp_err(mcp_port, bearer(verifier), "fail_run", "forbidden",
            run_id=run_id2, error="not mine")


def test_s63_release_run(client, mcp_port, new_user, new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    t = api_ticket(client, owner, project)
    r = claim(client, worker, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    out = mcp_ok(mcp_port, worker, "release_run", run_id=run_id,
                 reason="gpu down")
    # 5.5 line 159: the response is {"ticket": ticket, "run": run}
    assert list(out.keys()) == ["ticket", "run"]
    assert assert_run(out["run"])["state"] == "released"
    assert out["run"]["release_reason"] == "gpu down"
    assert out["ticket"]["status"] == "open"
    after = get_run(client, owner["headers"], run_id)
    del after["generations"]
    assert out["run"] == after
    t2 = api_ticket(client, owner, project)
    r = claim(client, worker, t2)
    assert r.status_code == 201, r.text
    run_id2 = r.json()["run"]["id"]
    out = mcp_ok(mcp_port, worker, "release_run", run_id=run_id2)
    assert out["run"]["release_reason"] is None


def test_s63_block_ticket(client, mcp_port, new_user, new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    worker2 = api_agent(client, owner)
    t = api_ticket(client, owner, project)
    r = claim(client, worker, t)
    assert r.status_code == 201, r.text
    out = mcp_ok(mcp_port, worker, "block_ticket", ticket_id=t["ref"],
                 reason="needs the API key")
    after = get_ticket(client, owner["headers"], t)
    del after["runs"]
    assert out == after
    assert out["status"] == "blocked"
    assert out["blocked_reason"] == "needs the API key"
    run = get_run(client, owner["headers"], r.json()["run"]["id"])
    assert run["state"] == "released"
    t2 = api_ticket(client, owner, project)
    r = claim(client, worker, t2)
    assert r.status_code == 201, r.text
    mcp_err(mcp_port, bearer(worker2), "block_ticket", "forbidden",
            ticket_id=t2["ref"], reason="not mine")


def test_s63_record_check_result_then_verdict(client, mcp_port, new_user,
                                              new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    runner = api_agent(client, owner, role="runner")
    verifier = api_agent(client, owner, role="verifier")
    t = policy_ticket(client, owner, project, check=True)
    run_id = in_review(client, worker, t)
    out = mcp_ok(mcp_port, runner, "record_check_result", run_id=run_id,
                 exit_code=0, output_tail="ok")
    assert list(out.keys()) == ["check_result", "ticket", "run"]
    assert out["check_result"]["passed"] is True
    assert out["check_result"]["output_tail"] == "ok"
    assert out["ticket"]["status"] == "in_review"
    out = mcp_ok(mcp_port, verifier, "record_verdict", run_id=run_id,
                 passed=True, score=87.5, notes="clean")
    assert out["verdict"]["score"] == 87.5
    assert out["verdict"]["notes"] == "clean"
    assert out["ticket"]["status"] == "done"
    assert out["run"]["result"] == "passed"
    t2 = policy_ticket(client, owner, project, check=True)
    run_id2 = in_review(client, worker, t2)
    out = mcp_ok(mcp_port, runner, "record_check_result", run_id=run_id2,
                 exit_code=2)
    assert out["check_result"]["passed"] is False
    assert out["run"]["result"] == "rejected"
    assert out["ticket"]["status"] == "open"
    mcp_err(mcp_port, bearer(runner), "record_verdict", "forbidden",
            run_id=run_id2, passed=True, score=90)
    mcp_err(mcp_port, bearer(runner), "record_check_result",
            "not_in_review", run_id=run_id, exit_code=0)


# --- 6.2: visibility through the tools ----------------------------------------


def test_s62_hidden_project_through_every_reader(client, mcp_port, new_user,
                                                 new_project):
    w = world(client, new_user, new_project)
    member, worker, hid, vis = w["member"], w["worker"], w["hid"], w["vis"]
    mcp_err(mcp_port, bearer(member), "get_ticket", "not_found",
            ticket_id=w["hid_open"]["ref"])
    mcp_err(mcp_port, bearer(member), "get_run", "not_found",
            run_id=w["hid_run"])
    mcp_err(mcp_port, bearer(member), "add_comment", "not_found",
            ticket_id=w["hid_open"]["ref"], body="x")
    mcp_err(mcp_port, bearer(member), "create_ticket", "not_found",
            project_id=hid["key"], title="x",
            acceptance_criteria="y")
    # the same four on the visible project succeed
    out = mcp_ok(mcp_port, member, "get_ticket",
                 ticket_id=w["vis_open"]["ref"])
    assert out["id"] == w["vis_open"]["id"]
    out = mcp_ok(mcp_port, member, "get_run", run_id=w["vis_run"])
    assert out["id"] == w["vis_run"]
    out = mcp_ok(mcp_port, member, "add_comment",
                 ticket_id=w["vis_open"]["ref"], body="x")
    assert out["body"] == "x"
    out = mcp_ok(mcp_port, member, "create_ticket", project_id=vis["key"],
                 title="x", acceptance_criteria="y")
    assert out["project_key"] == vis["key"]
    # agents see every project
    out = mcp_ok(mcp_port, worker, "get_ticket",
                 ticket_id=w["hid_open"]["ref"])
    assert out["id"] == w["hid_open"]["id"]
    out = mcp_ok(mcp_port, worker, "get_run", run_id=w["hid_run"])
    assert out["id"] == w["hid_run"]


def test_s62_tool_acts_as_the_token(client, mcp_port, new_user, new_project):
    owner = new_user(role="owner")
    project = new_project()
    w1 = api_agent(client, owner)
    w2 = api_agent(client, owner)
    t = api_ticket(client, owner, project)
    out = mcp_ok(mcp_port, w1, "claim_ticket", ticket_id=t["ref"])
    run_id = out["run"]["id"]
    me1 = mcp_ok(mcp_port, w1, "whoami")
    assert me1["principal"] == w1["ref"]
    me2 = mcp_ok(mcp_port, w2, "whoami")
    assert me2["principal"] == w2["ref"]
    mcp_err(mcp_port, bearer(w2), "complete_run", "forbidden",
            run_id=run_id, result_summary="not my run")
    out = mcp_ok(mcp_port, w1, "complete_run", run_id=run_id,
                 result_summary="did it")
    assert out["run"]["id"] == run_id


# --- 6.2: validation ------------------------------------------------------------


def bad(port, headers, tool, **args):
    result = mcp_call(port, headers, tool, **args)
    assert result.is_error, result.content[0].text
    assert result.content[0].text.startswith(
        "Error executing tool %s: " % tool), result.content[0].text
    return result.content[0].text


def test_s62_validation_failed_field_rules(client, mcp_port, new_user,
                                           new_project):
    owner = new_user(role="owner")
    project = new_project()
    member = new_user(role="member")
    r = client.put("/api/v1/projects/{}/permissions/{}"
                    .format(project["id"], member["id"]),
                    headers=owner["headers"],
                    json={"role": "member"})
    assert r.status_code in (200, 201), r.text
    worker = api_agent(client, owner)
    verifier = api_agent(client, owner, role="verifier")
    t = policy_ticket(client, owner, project, check=True)
    run_id = in_review(client, worker, t)
    text = mcp_err(mcp_port, bearer(member), "add_comment",
                   "validation_failed", ticket_id=t["ref"], body="   ")
    assert "body" in text
    text = mcp_err(mcp_port, bearer(worker), "create_ticket",
                   "validation_failed", project_id=project["key"],
                   title="", acceptance_criteria="works")
    assert "title" in text
    text = mcp_err(mcp_port, bearer(worker), "create_ticket",
                   "validation_failed", project_id=project["key"],
                   title="x", acceptance_criteria="works",
                   labels=["Bad Label"])
    assert "labels.0" in text
    text = mcp_err(mcp_port, bearer(worker), "create_ticket",
                   "validation_failed", project_id=project["key"],
                   title="x", acceptance_criteria="works",
                   type="Not A Type")
    assert "type" in text
    text = mcp_err(mcp_port, bearer(worker), "claim_next",
                   "validation_failed", min_tier_at_least=9)
    assert "min_tier_at_least" in text
    r = claim(client, worker, policy_ticket(client, owner, project))
    assert r.status_code == 201, r.text
    running_id = r.json()["run"]["id"]
    text = mcp_err(mcp_port, bearer(worker), "complete_run",
                   "validation_failed", run_id=running_id,
                   result_summary=" ")
    assert "result_summary" in text
    text = mcp_err(mcp_port, bearer(worker), "complete_run",
                   "validation_failed", run_id=running_id,
                   result_summary="did it",
                   artifacts=[{"label": "a", "url": ""}])
    assert "artifacts.0.url" in text
    r = claim(client, worker, api_ticket(client, owner, project))
    assert r.status_code == 201, r.text
    running_id2 = r.json()["run"]["id"]
    text = mcp_err(mcp_port, bearer(worker), "fail_run", "validation_failed",
                   run_id=running_id2, error="")
    assert "error" in text
    r = claim(client, worker, api_ticket(client, owner, project))
    assert r.status_code == 201, r.text
    running_id3 = r.json()["run"]["id"]
    text = mcp_err(mcp_port, bearer(worker), "block_ticket",
                   "validation_failed", ticket_id=r.json()["ticket"]["ref"],
                   reason="")
    assert "reason" in text
    text = mcp_err(mcp_port, bearer(verifier), "record_verdict",
                   "validation_failed", run_id=run_id, passed=True,
                   score=101)
    assert "score" in text
    # afterwards nothing was written
    r = client.get("/api/v1/tickets/{}/comments".format(t["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["items"] == []
    r = client.get("/api/v1/tickets", headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert len(r.json()["items"]) == 4
    run = get_run(client, owner["headers"], running_id)
    assert run["state"] == "running"
    assert get_run(client, owner["headers"], run_id)["verdict"] is None


def test_s62_strings_are_trimmed(client, mcp_port, new_user, new_project):
    owner = new_user(role="owner")
    project = new_project()
    member = new_user(role="member")
    r = client.put("/api/v1/projects/{}/permissions/{}"
                    .format(project["id"], member["id"]),
                    headers=owner["headers"],
                    json={"role": "member"})
    assert r.status_code in (200, 201), r.text
    worker = api_agent(client, owner)
    t = api_ticket(client, owner, project)
    out = mcp_ok(mcp_port, member, "add_comment", ticket_id=t["ref"],
                 body="  hello  ")
    assert out["body"] == "hello"
    out = mcp_ok(mcp_port, worker, "create_ticket",
                 project_id=project["key"], title="  Trim me  ",
                 acceptance_criteria="works")
    assert out["title"] == "Trim me"


def test_s62_unauthenticated_before_validation(client, mcp_port, new_user,
                                               new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    t = policy_ticket(client, owner, project, check=True)
    run_id = in_review(client, worker, t)
    mcp_err(mcp_port, NO_TOKEN, "add_comment", "unauthenticated",
            ticket_id=t["ref"], body="   ")
    mcp_err(mcp_port, NO_TOKEN, "record_verdict", "unauthenticated",
            run_id=run_id, passed=True, score=101)


def test_s62_wrong_type_or_missing_argument(client, mcp_port, new_user,
                                            new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    verifier = api_agent(client, owner, role="verifier")
    t = policy_ticket(client, owner, project, check=True)
    run_id = in_review(client, worker, t)
    bad(mcp_port, bearer(worker), "add_comment", ticket_id=t["ref"])
    bad(mcp_port, bearer(verifier), "record_verdict", run_id=run_id,
        passed="yes", score=90)
    bad(mcp_port, bearer(verifier), "record_verdict", run_id=run_id,
        passed=1, score=90)
    bad(mcp_port, bearer(worker), "record_check_result", run_id=run_id,
        exit_code="0")
    bad(mcp_port, bearer(worker), "list_runs", limit=500)
    bad(mcp_port, bearer(worker), "list_runs", state="bogus")
    bad(mcp_port, bearer(worker), "list_runs", awaiting="me")
    bad(mcp_port, bearer(worker), "list_tickets", limit=0)
    bad(mcp_port, bearer(worker), "list_events", after=-1)
    bad(mcp_port, bearer(worker), "list_projects", status="deleted")
    # afterwards: no comment, no verdict, no check result
    r = client.get("/api/v1/tickets/{}/comments".format(t["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["items"] == []
    run = get_run(client, owner["headers"], run_id)
    assert run["verdict"] is None
    assert run["check_result"] is None


def test_s62_unknown_tool(client, mcp_port, new_user, new_project):
    owner = new_user(role="owner")
    project = new_project()
    worker = api_agent(client, owner)
    t = api_ticket(client, owner, project)
    r = claim(client, worker, t)
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    before = get_run(client, owner["headers"], run_id)["last_heartbeat_at"]
    result = mcp_call(mcp_port, bearer(worker), "heartbeat", run_id=run_id)
    assert result.is_error, result.content[0].text
    result = mcp_call(mcp_port, bearer(worker), "report_usage",
                      run_id=run_id)
    assert result.is_error, result.content[0].text
    after = get_run(client, owner["headers"], run_id)["last_heartbeat_at"]
    assert before == after
