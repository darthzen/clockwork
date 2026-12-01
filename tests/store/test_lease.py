"""Contract test 12 of 10.5 (lease_pending_generation) and the
requeue_failed_generations method (10.2). Store and Tx methods only,
never SQL."""

from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor

import pytest

from clockwork import clock

from .conftest import (
    make_agent,
    make_endpoint,
    make_project,
    make_run,
    make_ticket,
)

T = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _reset_clock():
    clock.set_for_tests(T)
    yield
    clock.set_for_tests(None)


def seed_run(tx, n):
    project = make_project(tx, key="L{}".format(n))
    ticket = make_ticket(tx, project)
    endpoint = make_endpoint(tx, name="ep-{}".format(n))
    agent = make_agent(tx, endpoint, name="ag-{}".format(n))
    return make_run(tx, ticket, agent, endpoint, state="released")


def gens_of(tx, run):
    return tx.find("run_generations", {"run_id": run["id"]}, descending=False)


def lease_at(store, at):
    clock.set_for_tests(at)
    with store.transaction("system") as tx:
        return tx.lease_pending_generation()


# Contract test 12: lease_pending_generation


def test_contract_12_a_no_generation_at_all(store):
    with store.transaction("system") as tx:
        seed_run(tx, 1)
    assert lease_at(store, T) is None


def test_contract_12_b_only_due_ones(store):
    with store.transaction("system") as tx:
        run = seed_run(tx, 2)
        tx.add_generations(run["id"], ["g-b1"])
        (gen,) = gens_of(tx, run)
        tx.update("run_generations", {"id": gen["id"]},
                  {"next_attempt_at": T + timedelta(seconds=30)})
    assert lease_at(store, T) is None
    assert lease_at(store, T + timedelta(seconds=29)) is None
    row = lease_at(store, T + timedelta(seconds=30))
    assert row is not None
    assert row["provider_generation_id"] == "g-b1"
    row = lease_at(store, T + timedelta(seconds=31))
    assert row is not None
    assert row["provider_generation_id"] == "g-b1"


def test_contract_12_c_only_pending_ones(store):
    with store.transaction("system") as tx:
        run = seed_run(tx, 3)
        tx.add_generations(run["id"], ["g-c1", "g-c2"])
        g1, g2 = gens_of(tx, run)
        tx.update("run_generations", {"id": g1["id"]}, {"state": "verified"})
        tx.update("run_generations", {"id": g2["id"]}, {"state": "failed"})
    assert lease_at(store, T) is None


def test_contract_12_d_order(store):
    with store.transaction("system") as tx:
        run = seed_run(tx, 4)
        tx.add_generations(run["id"], ["g-d1", "g-d2"])
        g1, g2 = gens_of(tx, run)
        tx.update("run_generations", {"id": g1["id"]},
                  {"next_attempt_at": T})
        tx.update("run_generations", {"id": g2["id"]},
                  {"next_attempt_at": T - timedelta(seconds=60)})
    first = lease_at(store, T)
    assert first["provider_generation_id"] == "g-d2"
    with store.transaction("system") as tx:
        tx.update("run_generations", {"id": first["id"]}, {"state": "verified"})
    second = lease_at(store, T)
    assert second["provider_generation_id"] == "g-d1"
    with store.transaction("system") as tx:
        tx.add_generations(run["id"], ["g-d3", "g-d4"])
        all_rows = gens_of(tx, run)
        for g in all_rows:
            if g["provider_generation_id"] not in ("g-d3", "g-d4"):
                tx.update("run_generations", {"id": g["id"]},
                          {"next_attempt_at": T + timedelta(seconds=1)})
        rows = gens_of(tx, run)
        d3 = [g for g in rows if g["provider_generation_id"] == "g-d3"][0]
        d4 = [g for g in rows if g["provider_generation_id"] == "g-d4"][0]
        assert d3["next_attempt_at"] == d4["next_attempt_at"] == T
        assert d3["id"] < d4["id"]
    third = lease_at(store, T)
    assert third["provider_generation_id"] == "g-d3"


def test_contract_12_e_across_runs(store):
    with store.transaction("system") as tx:
        run1 = seed_run(tx, 5)
        run2 = seed_run(tx, 6)
        tx.add_generations(run1["id"], ["g-e1"])
        tx.add_generations(run2["id"], ["g-e2"])
        (g1,) = gens_of(tx, run1)
        (g2,) = gens_of(tx, run2)
        tx.update("run_generations", {"id": g1["id"]},
                  {"next_attempt_at": T + timedelta(seconds=10)})
        tx.update("run_generations", {"id": g2["id"]},
                  {"next_attempt_at": T - timedelta(seconds=10)})
    row = lease_at(store, T)
    assert row["provider_generation_id"] == "g-e2"


def test_contract_12_f_the_row(store):
    with store.transaction("system") as tx:
        run = seed_run(tx, 7)
        tx.add_generations(run["id"], ["g-f1"])
        (gen,) = gens_of(tx, run)
        before = tx.get("run_generations", {"id": gen["id"]})
    row = lease_at(store, T)
    assert row == before
    with store.transaction("system") as tx:
        after = tx.get("run_generations", {"id": before["id"]})
    assert after["attempts"] == 0
    assert after["next_attempt_at"] == before["next_attempt_at"]


def _worker_lease(store):
    with store.transaction("system") as tx:
        row = tx.lease_pending_generation()
        return None if row is None else row["id"]


def test_contract_12_g_each_one_to_a_single_caller(store):
    with store.transaction("system") as tx:
        run = seed_run(tx, 8)
        tx.add_generations(run["id"], ["g-g1", "g-g2"])
    a = lease_at(store, T)
    with store.transaction("system") as tx1:
        a = tx1.lease_pending_generation()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_worker_lease, store)
            b = future.result(timeout=10)
    assert a is not None
    assert b is not None
    assert b != a["id"]


def test_contract_12_h_skip_locked_never_waits(store):
    with store.transaction("system") as tx:
        run = seed_run(tx, 9)
        tx.add_generations(run["id"], ["g-h1"])
    with store.transaction("system") as tx1:
        a = tx1.lease_pending_generation()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_worker_lease, store)
            b = future.result(timeout=10)
    assert a is not None
    assert b is None
    again = lease_at(store, T)
    assert again is not None
    assert again["id"] == a["id"]


# The re-queue method


def test_ac_67_requeue_i_only_failed_generations(store):
    with store.transaction("system") as tx:
        run1 = seed_run(tx, 10)
        run2 = seed_run(tx, 11)
        tx.add_generations(run1["id"], ["g-i1", "g-i2", "g-i3"])
        tx.add_generations(run2["id"], ["g-i4"])
        f, v, p = gens_of(tx, run1)
        (f2,) = gens_of(tx, run2)
        tx.update("run_generations", {"id": f["id"]},
                  {"state": "failed", "attempts": 5,
                   "error": "provider record not found",
                   "next_attempt_at": T - timedelta(seconds=1000)})
        tx.update("run_generations", {"id": v["id"]},
                  {"state": "verified", "attempts": 1, "model": "m",
                   "cost_usd": 0.5, "tokens_input": 1, "tokens_output": 1,
                   "tokens_cache_read": 1, "verified_at": T})
        tx.update("run_generations", {"id": p["id"]},
                  {"attempts": 2,
                   "next_attempt_at": T + timedelta(seconds=600)})
        tx.update("run_generations", {"id": f2["id"]},
                  {"state": "failed", "next_attempt_at": T + timedelta(seconds=30)})
        f, v, p = gens_of(tx, run1)
        (f2,) = gens_of(tx, run2)
    at = T + timedelta(seconds=600)
    clock.set_for_tests(at)
    with store.transaction("user:someone") as tx:
        changed = tx.requeue_failed_generations(run1["id"])
    assert changed == 1
    with store.transaction("system") as tx:
        f_now, v_now, p_now = gens_of(tx, run1)
        (f2_now,) = gens_of(tx, run2)
    assert f_now["state"] == "pending"
    assert f_now["attempts"] == 0
    assert f_now["next_attempt_at"] == at
    assert f_now["updated_by"] == "user:someone"
    assert f_now["updated_at"] == at
    assert f_now["created_by"] == "system"
    assert v_now == v
    assert p_now == p
    assert f2_now == f2
    row = lease_at(store, at)
    assert row is not None
    assert row["id"] == f["id"]


def test_ac_67_requeue_j_nothing_to_do(store):
    with store.transaction("system") as tx:
        run = seed_run(tx, 12)
        tx.add_generations(run["id"], ["g-j1", "g-j2"])
        g1, g2 = gens_of(tx, run)
        tx.update("run_generations", {"id": g1["id"]}, {"state": "verified"})
    with store.transaction("system") as tx:
        assert tx.requeue_failed_generations(run["id"]) == 0
        assert tx.requeue_failed_generations("no-such-run") == 0
