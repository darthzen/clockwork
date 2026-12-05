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


def test_ac_90_month(client, store, new_user, monkeypatch):
    clock.set_for_tests(T)
    eps = seed_97(store)
    admin = new_user(role="admin")
    install_fake(monkeypatch, key_usage_97())
    body = recon(client, admin, period="month")
    assert body["period"] == "month"
    assert [row["endpoint_name"] for row in body["rows"]] == ["or-a", "or-b"]
    a = body["rows"][0]
    assert list(a.keys()) == ROW_KEYS
    assert a["endpoint_id"] == eps["or-a"]["id"]
    assert a["billed_usd"] == usd(2.0)
    assert a["recorded_usd"] == usd(0.75)
    assert a["runs"] == 2
    assert a["unattributed_usd"] == usd(1.25)
    assert a["error"] is None
    assert body["from"] == "2026-12-01T00:00:00.000Z"
    assert body["to"] == ts(T)
    assert list(body["totals"].keys()) == TOTAL_KEYS
    assert body["totals"]["billed_usd"] == usd(2.0)
    assert body["totals"]["recorded_usd"] == usd(0.75)
    assert body["totals"]["unattributed_usd"] == usd(1.25)
    assert body["totals"]["endpoints_failed"] == 1


def test_ac_90_default_is_month(client, store, new_user, monkeypatch):
    clock.set_for_tests(T)
    seed_97(store)
    admin = new_user(role="admin")
    install_fake(monkeypatch, key_usage_97())
    body = recon(client, admin)
    assert body["period"] == "month"
    a = row_of(body, "or-a")
    assert a["billed_usd"] == usd(2.0)
    assert a["recorded_usd"] == usd(0.75)
    assert a["runs"] == 2
    assert a["unattributed_usd"] == usd(1.25)


def test_ac_90_week(client, store, new_user, monkeypatch):
    clock.set_for_tests(T)
    seed_97(store)
    admin = new_user(role="admin")
    install_fake(monkeypatch, key_usage_97())
    body = recon(client, admin, period="week")
    assert body["from"] == "2026-12-07T00:00:00.000Z"
    a = row_of(body, "or-a")
    assert a["billed_usd"] == usd(1.0)
    assert a["recorded_usd"] == usd(0.25)
    assert a["runs"] == 1
    assert a["unattributed_usd"] == usd(0.75)


def test_ac_90_day(client, store, new_user, monkeypatch):
    clock.set_for_tests(T)
    seed_97(store)
    admin = new_user(role="admin")
    install_fake(monkeypatch, key_usage_97())
    body = recon(client, admin, period="day")
    a = row_of(body, "or-a")
    assert a["billed_usd"] == usd(0.30)
    assert a["recorded_usd"] == usd(0.25)
    assert a["runs"] == 1
    assert a["unattributed_usd"] == usd(0.05)


def test_ac_90_all(client, store, new_user, monkeypatch):
    clock.set_for_tests(T)
    seed_97(store)
    admin = new_user(role="admin")
    install_fake(monkeypatch, key_usage_97())
    body = recon(client, admin, period="all")
    assert body["from"] is None
    a = row_of(body, "or-a")
    assert a["billed_usd"] == usd(5.0)
    assert a["recorded_usd"] == usd(1.75)
    assert a["runs"] == 3
    assert a["unattributed_usd"] == usd(3.25)


def test_ac_91_provider_error_row(client, store, new_user, monkeypatch):
    from clockwork.provider import ProviderError
    clock.set_for_tests(T)
    seed_97(store)
    admin = new_user(role="admin")
    install_fake(monkeypatch, key_usage_97())
    body = recon(client, admin, period="month")
    b = row_of(body, "or-b")
    assert b["billed_usd"] is None
    assert b["unattributed_usd"] is None
    assert b["recorded_usd"] == usd(0.0)
    assert b["runs"] == 0
    assert b["error"] == "401"
    a = row_of(body, "or-a")
    assert a["error"] is None
    assert a["billed_usd"] == usd(2.0)
    assert a["unattributed_usd"] == usd(1.25)
    # both keys fail: every row errored, totals count only rows without an error
    usage = key_usage_97()
    usage["or-a"] = ProviderError("500", retryable=True)
    install_fake(monkeypatch, usage)
    body = recon(client, admin, period="month")
    assert [row["endpoint_name"] for row in body["rows"]] == ["or-a", "or-b"]
    assert body["rows"][0]["error"] == "500"
    assert body["rows"][0]["billed_usd"] is None
    assert body["rows"][0]["unattributed_usd"] is None
    assert body["rows"][0]["recorded_usd"] == usd(0.75)
    assert body["rows"][0]["runs"] == 2
    assert body["totals"]["endpoints_failed"] == 2
    assert body["totals"]["billed_usd"] == usd(0.0)
    assert body["totals"]["unattributed_usd"] == usd(0.0)
    assert body["totals"]["recorded_usd"] == usd(0.75)


def test_ac_92_forbidden_below_global_admin(client, store, new_user, monkeypatch):
    clock.set_for_tests(T)
    seed_97(store)
    admin = new_user(role="admin")
    install_fake(monkeypatch, key_usage_97())
    recon(client, admin, period="month")
    member = new_user(role="member")
    r = client.get(URL, headers=member["headers"], params={"period": "month"})
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "forbidden"


def test_ac_92_bad_period(client, store, new_user, monkeypatch):
    clock.set_for_tests(T)
    seed_97(store)
    admin = new_user(role="admin")
    install_fake(monkeypatch, key_usage_97())
    r = client.get(URL, headers=admin["headers"], params={"period": "year"})
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["error"]["code"] == "validation_failed"
    assert "period" in named_fields(body)


def or_key_client(respond):
    """An OpenRouterClient on httpx.MockTransport, as 14.12 and
    tests/api/test_wp11_verification.py lines 1-40 build one."""
    from clockwork.provider import OpenRouterClient
    calls = []

    def handler(request):
        calls.append(request)
        return respond(request)

    client = OpenRouterClient("https://openrouter.test/api/v1",
                              transport=httpx.MockTransport(handler))
    return client, calls


def key_body(**over):
    data = {"usage": 5.0, "usage_daily": 0.3, "usage_weekly": 1.0,
            "usage_monthly": 2.0, "limit": None}
    data.update(over)
    return {"data": data}


def test_ac_93_openrouter_client_key_usage(store, monkeypatch):
    from clockwork.provider import KeyUsage, ProviderError
    monkeypatch.setenv("CLOCKWORK_PROVIDER_KEY_OR_A", "k-test")
    client, calls = or_key_client(
        lambda request: httpx.Response(200, json=key_body()))
    usage = client.fetch_key_usage({"name": "or-a"})
    assert len(calls) == 1, calls
    assert calls[0].method == "GET"
    assert str(calls[0].url.path).endswith("/key"), calls[0].url
    assert calls[0].headers["authorization"] == "Bearer k-test"
    assert usage == KeyUsage(usage=5.0, usage_daily=0.3,
                             usage_weekly=1.0, usage_monthly=2.0)
    # a status other than 200 raises ProviderError with that status as message
    client401, _ = or_key_client(
        lambda request: httpx.Response(401, json={"error": {"message": "no"}}))
    with pytest.raises(ProviderError) as excinfo:
        client401.fetch_key_usage({"name": "or-a"})
    assert str(excinfo.value) == "401"
    # a body without usage_monthly is an invalid provider response
    body = key_body()
    del body["data"]["usage_monthly"]
    clientbad, _ = or_key_client(lambda request: httpx.Response(200, json=body))
    with pytest.raises(ProviderError) as excinfo:
        clientbad.fetch_key_usage({"name": "or-a"})
    assert str(excinfo.value) == "invalid provider response"
    assert excinfo.value.retryable is False


def test_ac_93_missing_key(store, monkeypatch):
    from clockwork.provider import ProviderError
    monkeypatch.delenv("CLOCKWORK_PROVIDER_KEY_OR_A", raising=False)
    client, calls = or_key_client(
        lambda request: httpx.Response(200, json=key_body()))
    with pytest.raises(ProviderError) as excinfo:
        client.fetch_key_usage({"name": "or-a"})
    assert str(excinfo.value) == "provider key not configured"
    assert excinfo.value.retryable is False
    assert calls == []
