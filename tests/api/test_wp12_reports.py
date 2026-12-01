"""WP-12: AC-69 and AC-70. Cost-performance reports (spec 9.1-9.6, 5.8, 15 AC-69/70)."""

import pytest
from datetime import datetime, timedelta, timezone
from clockwork import clock, ids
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
