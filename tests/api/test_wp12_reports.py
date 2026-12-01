"""WP-12: AC-69 and AC-70. Cost-performance reports (spec 9.1-9.6, 5.8, 15 AC-69/70)."""

import pytest
from datetime import datetime, timedelta, timezone
from clockwork import clock, ids
from concurrent.futures import ThreadPoolExecutor
from clockwork import canonical
from tests.store.conftest import make_agent, make_project, make_run, make_ticket

@pytest.fixture(autouse=True)
def _reset_clock():
    yield
    clock.set_for_tests(None)

URL = "/api/v1/reports/cost"
T0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)
RANGE = {"from": "2026-11-28T00:00:00Z", "to": "2026-11-30T00:00:00Z"}

METRIC_KEYS = [
    "runs", "runs_completed", "runs_failed", "runs_released", "runs_abandoned",
    "runs_passed", "runs_rejected", "pass_rate", "checks_recorded", "checks_passed",
    "check_pass_rate", "verdicts_recorded", "verdicts_passed", "verdict_pass_rate",
    "verdict_score_avg", "cost_usd", "cost_per_run_usd", "cost_per_pass_usd",
    "tokens_input", "tokens_output", "tokens_cache_read", "cost_per_mtok",
    "latency_p50_ms", "latency_p95_ms", "mismatch_count", "runs_verified", "runs_unverified",
]

INT_KEYS = [
    "runs", "runs_completed", "runs_failed", "runs_released", "runs_abandoned",
    "runs_passed", "runs_rejected", "checks_recorded", "checks_passed",
    "verdicts_recorded", "verdicts_passed", "tokens_input", "tokens_output",
    "tokens_cache_read", "latency_p50_ms", "latency_p95_ms", "mismatch_count",
    "runs_verified", "runs_unverified",
]
TOP_KEYS = ["group_by", "from", "to", "rows", "totals", "labels", "truncated"]

EXPECTED_96 = {
    "rows": [
        {
            "group": {
                "model": "vendor/model-x"
            },
            "metrics": {
                "runs": 5,
                "runs_completed": 4,
                "runs_failed": 1,
                "runs_released": 0,
                "runs_abandoned": 0,
                "runs_passed": 2,
                "runs_rejected": 1,
                "pass_rate": 0.5,
                "checks_recorded": 1,
                "checks_passed": 1,
                "check_pass_rate": 1.0,
                "verdicts_recorded": 3,
                "verdicts_passed": 2,
                "verdict_pass_rate": 0.6667,
                "verdict_score_avg": 70.0,
                "cost_usd": 0.1,
                "cost_per_run_usd": 0.02,
                "cost_per_pass_usd": 0.05,
                "tokens_input": 49000,
                "tokens_output": 9500,
                "tokens_cache_read": 11000,
                "cost_per_mtok": 1.709402,
                "latency_p50_ms": 60000,
                "latency_p95_ms": 114000,
                "mismatch_count": 1,
                "runs_verified": 3,
                "runs_unverified": 2
            }
        },
        {
            "group": {
                "model": "qwen3.8-27b"
            },
            "metrics": {
                "runs": 5,
                "runs_completed": 3,
                "runs_failed": 0,
                "runs_released": 1,
                "runs_abandoned": 1,
                "runs_passed": 2,
                "runs_rejected": 1,
                "pass_rate": 0.6667,
                "checks_recorded": 2,
                "checks_passed": 1,
                "check_pass_rate": 0.5,
                "verdicts_recorded": 2,
                "verdicts_passed": 2,
                "verdict_pass_rate": 1.0,
                "verdict_score_avg": 90.0,
                "cost_usd": 0.02175,
                "cost_per_run_usd": 0.00435,
                "cost_per_pass_usd": 0.010875,
                "tokens_input": 33500,
                "tokens_output": 7500,
                "tokens_cache_read": 0,
                "cost_per_mtok": 0.530488,
                "latency_p50_ms": 62000,
                "latency_p95_ms": 87300,
                "mismatch_count": 0,
                "runs_verified": 0,
                "runs_unverified": 0
            }
        }
    ],
    "totals": {
        "runs": 10,
        "runs_completed": 7,
        "runs_failed": 1,
        "runs_released": 1,
        "runs_abandoned": 1,
        "runs_passed": 4,
        "runs_rejected": 2,
        "pass_rate": 0.5714,
        "checks_recorded": 3,
        "checks_passed": 2,
        "check_pass_rate": 0.6667,
        "verdicts_recorded": 5,
        "verdicts_passed": 4,
        "verdict_pass_rate": 0.8,
        "verdict_score_avg": 78.0,
        "cost_usd": 0.12175,
        "cost_per_run_usd": 0.012175,
        "cost_per_pass_usd": 0.0304375,
        "tokens_input": 82500,
        "tokens_output": 17000,
        "tokens_cache_read": 11000,
        "cost_per_mtok": 1.223618,
        "latency_p50_ms": 60000,
        "latency_p95_ms": 108000,
        "mismatch_count": 1,
        "runs_verified": 3,
        "runs_unverified": 2
    }
}

def report(client, caller, **params):
    r = client.get(URL, headers=caller["headers"], params=params)
    assert r.status_code == 200, r.text
    body = r.json()
    assert list(body.keys()) == TOP_KEYS, list(body.keys())
    return body

def same_metrics(got, want):
    assert list(got.keys()) == METRIC_KEYS, list(got.keys())
    for key in want:
        if want[key] is None:
            assert got[key] is None, key
        elif key in INT_KEYS:
            assert type(got[key]) is int, (key, type(got[key]))
            assert got[key] == want[key], (key, got[key], want[key])
        else:
            assert got[key] == pytest.approx(want[key], abs=1e-8), (key, got[key], want[key])

def finished(tx, ticket, agent, endpoint, state, at, **columns):
    row = make_run(tx, ticket, agent, endpoint, state=state)
    vals = {"finished_at": at}
    vals.update(columns)
    return tx.update("runs", {"id": row["id"]}, vals)

def seed_96(store):
    clock.set_for_tests(T0)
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
        # (ticket_num, agent, state, result, cost, tin, tout, tcache, latency, verif, mismatch, finished_at)
        # ticket numbers per spec 9.6: runs 1-11 map to tickets 1,2,3,3,2,4,4,5,5,6,4
        R = [
            (1, agent_x, "completed", "passed", 0.0200, 10000, 2000, 5000, 60000, "verified", False, datetime(2026,11,28,10,0,tzinfo=timezone.utc)),
            (2, agent_x, "completed", "rejected", 0.0300, 15000, 3000, 0, 90000, "verified", True, datetime(2026,11,28,11,0,tzinfo=timezone.utc)),
            (3, agent_x, "failed", None, 0.0100, 5000, 500, 0, 30000, "failed", False, datetime(2026,11,28,12,0,tzinfo=timezone.utc)),
            (3, agent_x, "completed", "passed", 0.0250, 12000, 2500, 6000, 120000, "verified", False, datetime(2026,11,29,9,0,tzinfo=timezone.utc)),
            (2, agent_q, "completed", "passed", 0.00875, 12500, 3200, 0, 90000, "not_applicable", False, datetime(2026,11,29,10,0,tzinfo=timezone.utc)),
            (4, agent_q, "completed", "rejected", 0.0050, 8000, 1500, 0, 52000, "not_applicable", False, datetime(2026,11,28,13,0,tzinfo=timezone.utc)),
            (4, agent_q, "abandoned", None, 0, 2000, 100, 0, None, "not_applicable", False, datetime(2026,11,28,14,0,tzinfo=timezone.utc)),
            (5, agent_q, "released", None, 0.0010, 1000, 200, 0, 10000, "not_applicable", False, datetime(2026,11,29,11,0,tzinfo=timezone.utc)),
            (5, agent_q, "completed", "passed", 0.0070, 10000, 2500, 0, 72000, "not_applicable", False, datetime(2026,11,29,12,0,tzinfo=timezone.utc)),
            (6, agent_x, "completed", None, 0.0150, 7000, 1500, 0, 45000, "pending", False, datetime(2026,11,29,13,0,tzinfo=timezone.utc)),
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
            run = finished(tx, tickets[tnum-1], agent, ep, state, at, **cols)
            runs.append(run)
        # check results: run1 exit 0, run5 exit 0, run6 exit 2
        for ri, ec in [(0, 0), (4, 0), (5, 2)]:
            tx.insert("check_results", {"id": ids.new_id(), "run_id": runs[ri]["id"],
                                       "exit_code": ec, "passed": ec == 0})
        # verdicts: run1 p90, run2 f40, run4 p80, run5 p85, run9 p95
        for ri, p, s in [(0,True,90),(1,False,40),(3,True,80),(4,True,85),(8,True,95)]:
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

def row_for(body, **group):
    matches = [r for r in body["rows"] if r["group"] == group]
    assert len(matches) == 1, (group, len(matches))
    return matches[0]


# ---------------------------------------------------------------------------
# AC-69: the request of 9.6 returns the expected rows and totals
# ---------------------------------------------------------------------------

def test_ac_69_rows_and_totals(client, store, new_user):
    member = new_user(role="member")
    d = seed_96(store)
    other = seed_other(store, "HID")
    with store.transaction("system") as tx:
        tx.insert("project_permissions", {
            "project_id": other["project"]["id"],
            "user_id": member["id"],
            "role": "none",
        })
    body = report(client, member, group_by="model", **RANGE)
    assert len(body["rows"]) == 2
    for i in range(2):
        row = body["rows"][i]
        assert row["group"] == EXPECTED_96["rows"][i]["group"]
        assert list(row.keys()) == ["group", "metrics"]
        same_metrics(row["metrics"], EXPECTED_96["rows"][i]["metrics"])
    same_metrics(body["totals"], EXPECTED_96["totals"])


def test_ac_69_shape(client, store, new_user):
    member = new_user(role="member")
    seed_96(store)
    body = report(client, member, group_by="model", **RANGE)
    assert body["group_by"] == ["model"]
    assert body["from"] == "2026-11-28T00:00:00.000Z"
    assert body["to"] == "2026-11-30T00:00:00.000Z"
    assert body["labels"] == {}
    assert body["truncated"] is False
    for row in body["rows"]:
        assert list(row["metrics"].keys()) == METRIC_KEYS
    assert list(body["totals"].keys()) == METRIC_KEYS
    qwen = row_for(body, model="qwen3.8-27b")
    assert type(qwen["metrics"]["runs_verified"]) is int
    assert type(qwen["metrics"]["tokens_cache_read"]) is int
    assert isinstance(qwen["metrics"]["pass_rate"], float)


def test_ac_69_project_filter(client, store, new_user):
    member = new_user(role="member")
    d = seed_96(store)
    seed_other(store, "OTH")
    # with project_id="PRJ": same as (a)
    body = report(client, member, group_by="model", project_id="PRJ", **RANGE)
    assert len(body["rows"]) == 2
    for i in range(2):
        row = body["rows"][i]
        assert row["group"] == EXPECTED_96["rows"][i]["group"]
        same_metrics(row["metrics"], EXPECTED_96["rows"][i]["metrics"])
    same_metrics(body["totals"], EXPECTED_96["totals"])
    # with project_id=<the PRJ project's id>: same
    body2 = report(client, member, group_by="model",
                   project_id=d["project"]["id"], **RANGE)
    assert body2["totals"] == body["totals"]
    # without project_id: 12 runs, cost 2.12175
    body3 = report(client, member, group_by="model", **RANGE)
    assert body3["totals"]["runs"] == 12
    assert body3["totals"]["cost_usd"] == pytest.approx(2.12175, abs=1e-8)


def test_ac_69_range_bounds(client, store, new_user):
    owner = new_user(role="owner")
    seed_96(store)
    # from inclusive, to exclusive
    body = report(client, owner, group_by="model",
                  **{"from": "2026-11-28T10:00:00Z", "to": "2026-11-28T11:00:00Z"})
    assert body["totals"]["runs"] == 1
    assert body["totals"]["cost_usd"] == pytest.approx(0.02, abs=1e-8)
    # to=11:00:00.001Z includes run 2
    body2 = report(client, owner, group_by="model",
                   **{"from": "2026-11-28T10:00:00Z", "to": "2026-11-28T11:00:00.001Z"})
    assert body2["totals"]["runs"] == 2
    # range after all data
    body3 = report(client, owner, group_by="model",
                   **{"from": "2026-12-01T00:00:00Z", "to": "2026-12-02T00:00:00Z"})
    assert body3["totals"]["runs"] == 0
    assert body3["rows"] == []
    # running run 11 is in no report: widest range gives 10
    body4 = report(client, owner, group_by="model",
                   **{"from": "2026-01-01T00:00:00Z", "to": "2027-01-01T00:00:00Z"})
    assert body4["totals"]["runs"] == 10


def test_ac_69_default_range(client, store, new_user):
    owner = new_user(role="owner")
    seed_96(store)
    # clock at 2026-11-30T00:00:00Z
    clock.set_for_tests(datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc))
    body = report(client, owner, group_by="model")
    assert body["to"] == "2026-11-30T00:00:00.000Z"
    assert body["from"] == "2026-10-31T00:00:00.000Z"
    assert body["totals"]["runs"] == 10
    # clock at 2026-11-29T09:30:00Z
    clock.set_for_tests(datetime(2026, 11, 29, 9, 30, tzinfo=timezone.utc))
    body2 = report(client, owner, group_by="model")
    assert body2["totals"]["runs"] == 6
    # clock at 2027-01-15
    clock.set_for_tests(datetime(2027, 1, 15, tzinfo=timezone.utc))
    body3 = report(client, owner, group_by="model")
    assert body3["totals"]["runs"] == 0
    # only from=2026-11-29T00:00:00Z, clock T0
    clock.set_for_tests(T0)
    body4 = report(client, owner, group_by="model",
                   **{"from": "2026-11-29T00:00:00Z"})
    assert body4["totals"]["runs"] == 5


# ---------------------------------------------------------------------------
# AC-70: the two further expected results of 9.6
# ---------------------------------------------------------------------------

def test_ac_70_type_filter(client, store, new_user):
    owner = new_user(role="owner")
    seed_96(store)
    body = report(client, owner, group_by="model", type="bug", **RANGE)
    assert len(body["rows"]) == 2
    assert body["rows"][0]["group"]["model"] == "vendor/model-x"
    assert body["rows"][0]["metrics"]["runs"] == 2
    assert body["rows"][0]["metrics"]["cost_usd"] == pytest.approx(0.035, abs=1e-8)
    assert body["rows"][1]["group"]["model"] == "qwen3.8-27b"
    assert body["rows"][1]["metrics"]["runs"] == 2
    assert body["rows"][1]["metrics"]["cost_usd"] == pytest.approx(0.008, abs=1e-8)
    assert body["totals"]["runs"] == 4
    assert body["totals"]["cost_usd"] == pytest.approx(0.043, abs=1e-8)
    # type=task
    body2 = report(client, owner, group_by="model", type="task", **RANGE)
    assert body2["totals"]["runs"] == 6
    # type=chore (no such ticket)
    body3 = report(client, owner, group_by="model", type="chore", **RANGE)
    assert body3["rows"] == []
    assert body3["totals"]["runs"] == 0


def test_ac_70_day(client, store, new_user):
    owner = new_user(role="owner")
    seed_96(store)
    body = report(client, owner, group_by="day", **RANGE)
    assert len(body["rows"]) == 2
    assert body["rows"][0]["group"]["day"] == "2026-11-28"
    assert body["rows"][0]["metrics"]["runs"] == 5
    assert body["rows"][0]["metrics"]["cost_usd"] == pytest.approx(0.065, abs=1e-8)
    assert body["rows"][0]["metrics"]["pass_rate"] == pytest.approx(0.25, abs=1e-8)
    assert body["rows"][1]["group"]["day"] == "2026-11-29"
    assert body["rows"][1]["metrics"]["runs"] == 5
    assert body["rows"][1]["metrics"]["cost_usd"] == pytest.approx(0.05675, abs=1e-8)
    assert body["rows"][1]["metrics"]["pass_rate"] == pytest.approx(1.0, abs=1e-8)


def test_ac_70_every_dimension(client, store, new_user):
    owner = new_user(role="owner")
    d = seed_96(store)
    # agent
    body = report(client, owner, group_by="agent", **RANGE)
    assert set(r["group"]["agent"] for r in body["rows"]) == {d["agent_x"]["id"], d["agent_q"]["id"]}
    for r in body["rows"]:
        assert r["metrics"]["runs"] == 5
    # endpoint
    body = report(client, owner, group_by="endpoint", **RANGE)
    assert set(r["group"]["endpoint"] for r in body["rows"]) == {d["cloud"]["id"], d["local"]["id"]}
    for r in body["rows"]:
        assert r["metrics"]["runs"] == 5
    # endpoint_kind
    body = report(client, owner, group_by="endpoint_kind", **RANGE)
    assert set(r["group"]["endpoint_kind"] for r in body["rows"]) == {"cloud", "local"}
    for r in body["rows"]:
        assert r["metrics"]["runs"] == 5
    # tier
    body = report(client, owner, group_by="tier", **RANGE)
    assert set(r["group"]["tier"] for r in body["rows"]) == {"3", "2"}
    for r in body["rows"]:
        assert r["metrics"]["runs"] == 5
    # project
    body = report(client, owner, group_by="project", **RANGE)
    assert len(body["rows"]) == 1
    assert body["rows"][0]["group"]["project"] == d["project"]["id"]
    assert body["rows"][0]["metrics"]["runs"] == 10
    # ticket_type
    body = report(client, owner, group_by="ticket_type", **RANGE)
    assert len(body["rows"]) == 2
    assert body["rows"][0]["group"]["ticket_type"] == "task"
    assert body["rows"][0]["metrics"]["runs"] == 6
    assert body["rows"][0]["metrics"]["cost_usd"] == pytest.approx(0.07875, abs=1e-8)
    assert body["rows"][1]["group"]["ticket_type"] == "bug"
    assert body["rows"][1]["metrics"]["runs"] == 4
    assert body["rows"][1]["metrics"]["cost_usd"] == pytest.approx(0.043, abs=1e-8)
    # parameters
    body = report(client, owner, group_by="parameters", **RANGE)
    assert len(body["rows"]) == 1
    assert body["rows"][0]["group"]["parameters"] == "abc123"
    assert body["rows"][0]["metrics"]["runs"] == 10
    # each row's group has exactly the one requested key
    for dim in ["agent", "endpoint", "endpoint_kind", "tier", "project", "ticket_type", "parameters"]:
        b = report(client, owner, group_by=dim, **RANGE)
        for r in b["rows"]:
            assert list(r["group"].keys()) == [dim]


def test_ac_70_two_and_three_dimensions(client, store, new_user):
    owner = new_user(role="owner")
    seed_96(store)
    # group_by="ticket_type,model"
    body = report(client, owner, group_by="ticket_type,model", **RANGE)
    assert body["group_by"] == ["ticket_type", "model"]
    assert len(body["rows"]) == 4
    expected = [
        ({"ticket_type": "task", "model": "vendor/model-x"}, 3, 0.065),
        ({"ticket_type": "bug", "model": "vendor/model-x"}, 2, 0.035),
        ({"ticket_type": "task", "model": "qwen3.8-27b"}, 3, 0.01375),
        ({"ticket_type": "bug", "model": "qwen3.8-27b"}, 2, 0.008),
    ]
    for i, (grp, runs, cost) in enumerate(expected):
        assert body["rows"][i]["group"] == grp
        assert body["rows"][i]["metrics"]["runs"] == runs
        assert body["rows"][i]["metrics"]["cost_usd"] == pytest.approx(cost, abs=1e-8)
        assert list(body["rows"][i]["group"].keys()) == ["ticket_type", "model"]
    # group_by="day,model,ticket_type"
    body2 = report(client, owner, group_by="day,model,ticket_type", **RANGE)
    total_runs = 0
    prev_cost = None
    for r in body2["rows"]:
        assert list(r["group"].keys()) == ["day", "model", "ticket_type"]
        total_runs += r["metrics"]["runs"]
        if prev_cost is not None:
            assert r["metrics"]["cost_usd"] <= prev_cost + 1e-9
        prev_cost = r["metrics"]["cost_usd"]
    assert total_runs == 10


def test_ac_70_filters(client, store, new_user):
    owner = new_user(role="owner")
    d = seed_96(store)
    # model filter
    body = report(client, owner, group_by="model", model="qwen3.8-27b", **RANGE)
    assert len(body["rows"]) == 1
    assert body["totals"]["runs"] == 5
    assert body["totals"]["cost_usd"] == pytest.approx(0.02175, abs=1e-8)
    # agent_id by id and by name give the same body
    body_id = report(client, owner, group_by="model",
                     agent_id=d["agent_x"]["id"], **RANGE)
    body_name = report(client, owner, group_by="model",
                       agent_id="agent-x", **RANGE)
    assert body_id["totals"] == body_name["totals"]
    assert body_id["totals"]["runs"] == 5
    assert body_id["totals"]["cost_usd"] == pytest.approx(0.1, abs=1e-8)
    # endpoint_id by id and by name
    body_ep_id = report(client, owner, group_by="model",
                        endpoint_id=d["local"]["id"], **RANGE)
    body_ep_name = report(client, owner, group_by="model",
                          endpoint_id="local-a", **RANGE)
    assert body_ep_id["totals"] == body_ep_name["totals"]
    assert body_ep_id["totals"]["runs"] == 5
    # two filters combine with AND
    body_and = report(client, owner, group_by="model",
                      agent_id="agent-x", type="bug", **RANGE)
    assert body_and["totals"]["runs"] == 2
    # a value that names nothing: 200, empty rows
    for params in [
        {"agent_id": "nobody"},
        {"endpoint_id": "nowhere"},
        {"model": "none/such"},
    ]:
        b = report(client, owner, group_by="model", **params, **RANGE)
        assert b["rows"] == []
        assert b["totals"]["runs"] == 0


def test_ac_70_order_and_unknown_model(client, store, new_user):
    owner = new_user(role="owner")
    seed_other(store, "AAA", model="b-model", cost=0.5)
    seed_other(store, "BBB", model="a-model", cost=0.5)
    seed_other(store, "CCC", model=None, cost=0.1)
    # group_by="model": a-model, b-model (equal cost: group value ascending), unknown
    body = report(client, owner, group_by="model", **RANGE)
    assert len(body["rows"]) == 3
    assert body["rows"][0]["group"]["model"] == "a-model"
    assert body["rows"][1]["group"]["model"] == "b-model"
    assert body["rows"][2]["group"]["model"] == "unknown"
    # group_by="project,model": first two rows have equal cost;
    # their order is the order of the two project ids ascending
    body2 = report(client, owner, group_by="project,model", **RANGE)
    # AAA and BBB both have cost 1.0 (2 runs * 0.5), CCC has cost 0.2
    # AAA and BBB should come first, ordered by project id ascending
    assert body2["rows"][0]["metrics"]["cost_usd"] == pytest.approx(1.0, abs=1e-8)
    assert body2["rows"][1]["metrics"]["cost_usd"] == pytest.approx(1.0, abs=1e-8)
    assert body2["rows"][0]["group"]["project"] < body2["rows"][1]["group"]["project"]
def expect_error(response, status, code):
    assert response.status_code == status
    body = response.json()
    assert body["error"]["code"] == code
    return body


def named_fields(body):
    return [f["field"] for f in body["error"]["details"]["fields"]]

EMPTY_TOTALS = {
    "runs": 0, "runs_completed": 0, "runs_failed": 0, "runs_released": 0,
    "runs_abandoned": 0, "runs_passed": 0, "runs_rejected": 0,
    "pass_rate": None, "checks_recorded": 0, "checks_passed": 0,
    "check_pass_rate": None, "verdicts_recorded": 0, "verdicts_passed": 0,
    "verdict_pass_rate": None, "verdict_score_avg": None, "cost_usd": 0,
    "cost_per_run_usd": None, "cost_per_pass_usd": None, "tokens_input": 0,
    "tokens_output": 0, "tokens_cache_read": 0, "cost_per_mtok": None,
    "latency_p50_ms": None, "latency_p95_ms": None, "mismatch_count": 0,
    "runs_verified": 0, "runs_unverified": 0,
}

def hide(store, project_id, user):
    with store.transaction("system") as tx:
        tx.insert("project_permissions", {
            "project_id": project_id, "user_id": user["id"], "role": "none"})

def three_projects(store, user):
    prj = seed_96(store)
    oth = seed_other(store, "OTH")
    hid = seed_other(store, "HID")
    hide(store, hid["project"]["id"], user)
    return prj, oth, hid


# ---------------------------------------------------------------------------
# AC-71: 422 cases and the order of checks
# ---------------------------------------------------------------------------

def test_ac_71_unknown_dimension(client, store, new_user):
    owner = new_user(role="owner")
    seed_96(store)
    for group_by in ["bogus", "model,bogus", "Model", " model", "model,", ",", ""]:
        r = client.get(URL, headers=owner["headers"],
                       params={"group_by": group_by, **RANGE})
        body = expect_error(r, 422, "validation_failed")
        assert "group_by" in named_fields(body), group_by


def test_ac_71_repeated_dimension(client, store, new_user):
    owner = new_user(role="owner")
    seed_96(store)
    for group_by in ["model,model", "day,model,day"]:
        r = client.get(URL, headers=owner["headers"],
                       params={"group_by": group_by, **RANGE})
        body = expect_error(r, 422, "validation_failed")
        assert "group_by" in named_fields(body), group_by


def test_ac_71_four_dimensions(client, store, new_user):
    owner = new_user(role="owner")
    seed_96(store)
    r = client.get(URL, headers=owner["headers"],
                   params={"group_by": "model,agent,project,day", **RANGE})
    body = expect_error(r, 422, "validation_failed")
    assert "group_by" in named_fields(body)
    # control: three dimensions are accepted
    body = report(client, owner, group_by="model,agent,project", **RANGE)
    assert body["group_by"] == ["model", "agent", "project"]


def test_ac_71_missing_group_by(client, store, new_user):
    owner = new_user(role="owner")
    seed_96(store)
    r = client.get(URL, headers=owner["headers"], params={**RANGE})
    body = expect_error(r, 422, "validation_failed")
    assert "group_by" in named_fields(body)


def test_ac_71_to_not_later_than_from(client, store, new_user):
    owner = new_user(role="owner")
    seed_96(store)
    # from and to equal
    r = client.get(URL, headers=owner["headers"],
                   params={"group_by": "model",
                           "from": "2026-11-28T00:00:00Z",
                           "to": "2026-11-28T00:00:00Z"})
    body = expect_error(r, 422, "validation_failed")
    assert "to" in named_fields(body)
    # to one second before from
    r = client.get(URL, headers=owner["headers"],
                   params={"group_by": "model",
                           "from": "2026-11-28T00:00:00Z",
                           "to": "2026-11-27T23:59:59Z"})
    body = expect_error(r, 422, "validation_failed")
    assert "to" in named_fields(body)
    # only from in the future, clock at T0: default to is the clock, earlier
    r = client.get(URL, headers=owner["headers"],
                   params={"group_by": "model",
                           "from": "2026-12-25T00:00:00Z"})
    body = expect_error(r, 422, "validation_failed")
    assert "to" in named_fields(body)
    # the same instant written with two offsets is equal
    r = client.get(URL, headers=owner["headers"],
                   params={"group_by": "model",
                           "from": "2026-11-28T01:00:00+01:00",
                           "to": "2026-11-28T00:00:00Z"})
    body = expect_error(r, 422, "validation_failed")
    assert "to" in named_fields(body)


def test_ac_71_timestamps(client, store, new_user):
    owner = new_user(role="owner")
    seed_96(store)
    # relative timestamp
    r = client.get(URL, headers=owner["headers"],
                   params={"group_by": "model", "from": "yesterday"})
    body = expect_error(r, 422, "validation_failed")
    assert "from" in named_fields(body)
    # bad calendar values
    r = client.get(URL, headers=owner["headers"],
                   params={"group_by": "model", "to": "2026-13-45",
                           "from": "2026-11-28T00:00:00Z"})
    body = expect_error(r, 422, "validation_failed")
    assert "to" in named_fields(body)
    # timestamp without an offset
    r = client.get(URL, headers=owner["headers"],
                   params={"group_by": "model",
                           "from": "2026-11-28T00:00:00",
                           "to": "2026-11-30T00:00:00Z"})
    body = expect_error(r, 422, "validation_failed")
    assert "from" in named_fields(body)
    # control: an offset written as +01:00 is accepted and converted
    body = report(client, owner, group_by="model",
                  **{"from": "2026-11-28T01:00:00+01:00",
                     "to": "2026-11-30T00:00:00Z"})
    assert body["from"] == "2026-11-28T00:00:00.000Z"
    assert body["totals"]["runs"] == 10


def test_ac_71_order_of_checks(client, store, new_user):
    owner = new_user(role="owner")
    seed_96(store)
    # no Authorization header: 401 before any 422, valid group_by
    r = client.get(URL, params={"group_by": "model", **RANGE})
    expect_error(r, 401, "unauthenticated")
    # no Authorization header and a bad group_by: still 401
    r = client.get(URL, params={"group_by": "bogus", **RANGE})
    expect_error(r, 401, "unauthenticated")
    # a wrong token: 401
    r = client.get(URL, headers={"Authorization": "Bearer cwk_nope"},
                   params={"group_by": "model", **RANGE})
    expect_error(r, 401, "unauthenticated")


def test_ac_71_from_default_out_of_range(client, store, new_user):
    owner = new_user(role="owner")
    seed_96(store)
    # no from: the default from is to minus 30 days, which overflows
    r = client.get(URL, headers=owner["headers"],
                   params={"group_by": "model",
                           "to": "0001-01-10T00:00:00Z"})
    body = expect_error(r, 422, "validation_failed")
    assert "to" in named_fields(body)


# ---------------------------------------------------------------------------
# AC-72: hidden projects, agents and owners
# ---------------------------------------------------------------------------

def test_ac_72_user_leaves_out_hidden(client, store, new_user):
    member = new_user(role="member")
    prj, oth, hid = three_projects(store, member)
    r = client.get(URL, headers=member["headers"],
                   params={"group_by": "project", **RANGE})
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["rows"]) == 2
    values = sorted(row["group"]["project"] for row in body["rows"])
    assert values == sorted([prj["project"]["id"], oth["project"]["id"]])
    assert body["totals"]["runs"] == 12
    assert body["totals"]["cost_usd"] == pytest.approx(2.12175, abs=1e-8)
    assert hid["project"]["id"] not in r.text
    assert "HID" not in r.text
    body = report(client, member, group_by="model", **RANGE)
    assert row_for(body, model="vendor/model-x")["metrics"]["runs"] == 7


def test_ac_72_agent_covers_all(client, store, new_user, new_agent):
    member = new_user(role="member")
    three_projects(store, member)
    agent = new_agent()
    body = report(client, agent, group_by="project", **RANGE)
    assert len(body["rows"]) == 3
    assert body["totals"]["runs"] == 14
    assert body["totals"]["cost_usd"] == pytest.approx(4.12175, abs=1e-8)


def test_ac_72_owner_covers_all(client, store, new_user):
    owner = new_user(role="owner")
    prj, oth, hid = three_projects(store, owner)
    body = report(client, owner, group_by="project", **RANGE)
    assert len(body["rows"]) == 3
    assert body["totals"]["runs"] == 14


def test_ac_72_project_filter_hidden(client, store, new_user, new_agent):
    member = new_user(role="member")
    prj, oth, hid = three_projects(store, member)
    # the member, by key
    body = report(client, member, group_by="project", project_id="HID", **RANGE)
    assert body["rows"] == []
    same_metrics(body["totals"], EMPTY_TOTALS)
    # the member, by id
    body = report(client, member, group_by="project",
                  project_id=hid["project"]["id"], **RANGE)
    assert body["rows"] == []
    same_metrics(body["totals"], EMPTY_TOTALS)
    # the agent sees the hidden project
    agent = new_agent()
    body = report(client, agent, group_by="project", project_id="HID", **RANGE)
    assert body["totals"]["runs"] == 2
    # no such project: the empty report for both callers
    body = report(client, member, group_by="project", project_id="NOPE", **RANGE)
    assert body["rows"] == []
    same_metrics(body["totals"], EMPTY_TOTALS)
    body = report(client, agent, group_by="project", project_id="NOPE", **RANGE)
    assert body["rows"] == []
    same_metrics(body["totals"], EMPTY_TOTALS)


def test_ac_72_global_none_user(client, store, new_user):
    outsider = new_user(role="none")
    prj, oth, hid = three_projects(store, outsider)
    body = report(client, outsider, group_by="project", **RANGE)
    assert body["rows"] == []
    same_metrics(body["totals"], EMPTY_TOTALS)
    # a viewer grant on OTH: exactly that project
    with store.transaction("system") as tx:
        tx.insert("project_permissions", {
            "project_id": oth["project"]["id"],
            "user_id": outsider["id"], "role": "viewer"})
    body = report(client, outsider, group_by="project", **RANGE)
    assert body["totals"]["runs"] == 2
    assert len(body["rows"]) == 1
    assert body["rows"][0]["group"]["project"] == oth["project"]["id"]


def test_ac_72_other_filters_do_not_widen(client, store, new_user, new_agent):
    member = new_user(role="member")
    prj, oth, hid = three_projects(store, member)
    agent = new_agent()
    # member: the HID agent by id, by name, and the HID endpoint by name
    for params in [{"agent_id": hid["agent"]["id"]},
                   {"agent_id": "ag-hid"},
                   {"endpoint_id": "ep-hid"}]:
        body = report(client, member, group_by="model", **params, **RANGE)
        assert body["rows"] == [], params
        same_metrics(body["totals"], EMPTY_TOTALS)
    # member: the model filter still sees the visible runs
    body = report(client, member, group_by="model",
                  model="vendor/model-x", **RANGE)
    assert body["totals"]["runs"] == 7
    # the same four requests by the agent: 2, 2, 2 and 9 runs
    runs = []
    for params in [{"agent_id": hid["agent"]["id"]},
                   {"agent_id": "ag-hid"},
                   {"endpoint_id": "ep-hid"},
                   {"model": "vendor/model-x"}]:
        body = report(client, agent, group_by="model", **params, **RANGE)
        runs.append(body["totals"]["runs"])
    assert runs == [2, 2, 2, 9]


# ---------------------------------------------------------------------------
# AC-73: labels, the empty report; 9.3 the limit; 4.9 no row lock
# ---------------------------------------------------------------------------

def test_ac_73_labels(client, store, new_user):
    owner = new_user(role="owner")
    d = seed_96(store)
    body = report(client, owner, group_by="agent,project,endpoint", **RANGE)
    assert body["labels"] == {
        "agent": {d["agent_x"]["id"]: "agent-x",
                  d["agent_q"]["id"]: "agent-q"},
        "project": {d["project"]["id"]: "PRJ"},
        "endpoint": {d["cloud"]["id"]: "cloud-a",
                     d["local"]["id"]: "local-a"},
    }
    body = report(client, owner, group_by="model,day", **RANGE)
    assert body["labels"] == {}
    body = report(client, owner, group_by="agent", **RANGE)
    assert list(body["labels"].keys()) == ["agent"]


def test_ac_73_labels_only_for_rows(client, store, new_user):
    member = new_user(role="member")
    prj, oth, hid = three_projects(store, member)
    r = client.get(URL, headers=member["headers"],
                   params={"group_by": "agent,project,endpoint", **RANGE})
    assert r.status_code == 200, r.text
    body = r.json()
    for dim in ["agent", "project", "endpoint"]:
        in_rows = {row["group"][dim] for row in body["rows"]}
        assert set(body["labels"][dim].keys()) == in_rows, dim
        assert hid["agent"]["id"] not in body["labels"][dim], dim
        assert hid["project"]["id"] not in body["labels"][dim], dim
        assert hid["endpoint"]["id"] not in body["labels"][dim], dim
    assert "ag-hid" not in r.text
    assert "ep-hid" not in r.text
    # the owner filtered to one agent: exactly that one label
    owner = new_user(role="owner")
    body = report(client, owner, group_by="agent", agent_id="agent-x", **RANGE)
    assert len(body["labels"]["agent"]) == 1


def test_ac_73_labels_parameters(client, store, new_user):
    owner = new_user(role="owner")
    P = {"temperature": 0.2, "top_p": 0.9}
    h_p = canonical.parameters_hash(P)
    h_empty = canonical.parameters_hash({})
    aaa = seed_other(store, "AAA")
    bbb = seed_other(store, "BBB")
    with store.transaction("system") as tx:
        for run in aaa["runs"]:
            tx.update("runs", {"id": run["id"]},
                      {"parameters": P, "parameters_hash": h_p})
        for run in bbb["runs"]:
            tx.update("runs", {"id": run["id"]},
                      {"parameters": {}, "parameters_hash": h_empty})
    body = report(client, owner, group_by="parameters", **RANGE)
    assert len(body["rows"]) == 2
    assert {r["group"]["parameters"] for r in body["rows"]} == {h_p, h_empty}
    assert body["labels"] == {"parameters": {h_p: P, h_empty: {}}}


def test_ac_73_empty_report(client, store, new_user):
    owner = new_user(role="owner")
    r = client.get(URL, headers=owner["headers"],
                   params={"group_by": "agent", **RANGE})
    assert r.status_code == 200, r.text
    body = r.json()
    assert list(body.keys()) == TOP_KEYS
    assert body["rows"] == []
    same_metrics(body["totals"], EMPTY_TOTALS)
    assert body["totals"]["cost_usd"] == 0
    assert body["labels"] == {"agent": {}}
    assert body["truncated"] is False
    # data exists, but the range holds no run: the same empty report
    seed_96(store)
    body = report(client, owner, group_by="agent",
                  **{"from": "2025-01-01T00:00:00Z",
                     "to": "2025-02-01T00:00:00Z"})
    assert body["rows"] == []
    same_metrics(body["totals"], EMPTY_TOTALS)
    assert body["labels"] == {"agent": {}}
    assert body["truncated"] is False


def test_s93_at_most_1000_rows(client, store, new_user):
    owner = new_user(role="owner")
    at = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)
    with store.transaction("system") as tx:
        project = make_project(tx, key="BIG")
        endpoint = tx.insert("model_endpoints", {
            "id": ids.new_id(), "name": "big-a", "kind": "local",
            "per_gpu_hour_usd": 0.35, "gpu_count": 1})
        agent = make_agent(tx, endpoint, name="ag-big", tier=2)
        ticket = make_ticket(tx, project, number=1)
        for i in range(1001):
            finished(tx, ticket, agent, endpoint, "completed", at,
                     cost_usd=0.001, parameters_hash="h%04d" % i)
    body = report(client, owner, group_by="parameters", **RANGE)
    assert len(body["rows"]) == 1000
    assert body["truncated"] is True
    assert body["totals"]["runs"] == 1001
    assert len(body["labels"]["parameters"]) == 1000
    body = report(client, owner, group_by="model", **RANGE)
    assert len(body["rows"]) == 1
    assert body["truncated"] is False


def test_s95_report_takes_no_row_lock(client, store, new_user):
    owner = new_user(role="owner")
    d = seed_96(store)
    run = d["runs"][0]

    def worker():
        return client.get(URL, headers=owner["headers"],
                          params={"group_by": "model", **RANGE})

    with ThreadPoolExecutor(max_workers=1) as pool:
        with store.transaction("system") as tx:
            tx.get("runs", {"id": run["id"]}, for_update=True)
            tx.get("tickets", {"id": run["ticket_id"]}, for_update=True)
            tx.get("projects", {"id": d["project"]["id"]}, for_update=True)
            future = pool.submit(worker)
            r = future.result(timeout=30)
    assert r.status_code == 200, r.text
    assert r.json()["totals"]["runs"] == 10
