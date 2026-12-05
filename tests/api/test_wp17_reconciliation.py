"""WP-17: AC-90 to AC-93. Provider key reconciliation (spec 9.7, 8.7, 13.4).

One test file. Helpers are plain functions in it. KeyUsage is imported
INSIDE each test that needs it, never at the top, so the file always
collects before the code job lands.
"""

import httpx
import pytest
from datetime import datetime, timezone

from clockwork import clock, ids
from clockwork.present import ts
from tests.store.conftest import make_agent, make_project, make_run, make_ticket

URL = "/api/v1/reports/reconciliation"
TOP_KEYS = ["period", "from", "to", "rows", "totals"]
ROW_KEYS = ["endpoint_id", "endpoint_name", "billed_usd", "recorded_usd",
            "runs", "unattributed_usd", "error"]
TOTAL_KEYS = ["billed_usd", "recorded_usd", "unattributed_usd",
              "endpoints_failed"]

# 9.7 puts the clock on 2026-12-10T12:00:00Z, a Thursday.
T = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _reset_clock():
    yield
    clock.set_for_tests(None)


def finished(tx, ticket, agent, endpoint, state, at, **columns):
    row = make_run(tx, ticket, agent, endpoint, state=state)
    vals = {"finished_at": at}
    vals.update(columns)
    return tx.update("runs", {"id": row["id"]}, vals)


def seed_97(store):
    """The 9.7 "Test data", exactly as the spec lists it. Returns the endpoints."""
    with store.transaction("system") as tx:
        project = make_project(tx, key="REC")
        or_a = tx.insert("model_endpoints", {
            "id": ids.new_id(), "name": "or-a", "kind": "cloud",
            "provider_api": "openrouter"})
        or_b = tx.insert("model_endpoints", {
            "id": ids.new_id(), "name": "or-b", "kind": "cloud",
            "provider_api": "openrouter"})
        local_a = tx.insert("model_endpoints", {
            "id": ids.new_id(), "name": "local-a", "kind": "local",
            "per_gpu_hour_usd": 0.35, "gpu_count": 1})
        agent_or = make_agent(tx, or_a, name="agent-or", tier=2)
        agent_local = make_agent(tx, local_a, name="agent-local", tier=2)
        t1 = make_ticket(tx, project, number=1)
        t2 = make_ticket(tx, project, number=2)
        t3 = make_ticket(tx, project, number=3)
        t4 = make_ticket(tx, project, number=4)
        t5 = make_ticket(tx, project, number=5)
        finished(tx, t1, agent_or, or_a, "completed",
                 datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc), cost_usd=0.25)
        finished(tx, t2, agent_or, or_a, "failed",
                 datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc), cost_usd=0.50)
        finished(tx, t3, agent_or, or_a, "completed",
                 datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc), cost_usd=1.00)
        finished(tx, t4, agent_or, or_a, "running", None, cost_usd=0)
        finished(tx, t5, agent_local, local_a, "completed",
                 datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc), cost_usd=0.30)
    return {"or-a": or_a, "or-b": or_b, "local-a": local_a}


def key_usage_97():
    """The 9.7 fake key usage. KeyUsage is imported here, never at the top."""
    from clockwork.provider import KeyUsage, ProviderError
    return {
        "or-a": KeyUsage(usage=5.0, usage_daily=0.30,
                         usage_weekly=1.0, usage_monthly=2.0),
        "or-b": ProviderError("401", retryable=False),
    }


def install_fake(monkeypatch, usage):
    """The API provider: runtime._provider swapped inside the test (8.7)."""
    from clockwork.provider import FakeProviderClient
    fake = FakeProviderClient({}, key_usage=usage)
    monkeypatch.setattr("clockwork.runtime._provider", fake)
    return fake


def recon(client, caller, **params):
    r = client.get(URL, headers=caller["headers"], params=params)
    assert r.status_code == 200, r.text
    body = r.json()
    assert list(body.keys()) == TOP_KEYS, list(body.keys())
    return body


def row_of(body, name):
    rows = [row for row in body["rows"] if row["endpoint_name"] == name]
    assert len(rows) == 1, (name, [r["endpoint_name"] for r in body["rows"]])
    assert list(rows[0].keys()) == ROW_KEYS, list(rows[0].keys())
    return rows[0]


def named_fields(body):
    return [f["field"] for f in body["error"]["details"]["fields"]]


def usd(value):
    return pytest.approx(value, abs=1e-8)
