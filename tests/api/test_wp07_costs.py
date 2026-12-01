"""WP-07: AC-32 to AC-36. Usage merge, cost computation, verification roll-up, mismatch rule.

WP-07 has no endpoint. These tests call the service functions directly:
``compute_costs`` and ``mismatch_reasons`` (pure), ``apply_usage``,
``rollup_verification`` and ``tx.add_generations`` (database). The service
modules do not exist yet (job B), so they are imported inside the functions
that use them.
"""

import json
from datetime import datetime, timezone

import pytest
from clockwork import clock
from clockwork import ids
from tests.store.conftest import make_agent, make_project, make_run, make_ticket

T = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)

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
# spec/03-data-model.md line 568: hash of the canonical form of {}.
PARAM_HASH_EMPTY = "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"

# spec/08-cost.md 8.3: the price row for vendor/model-x.
PRICE_83 = ("vendor/model-x", 0.50, 1.50, 0.05)


@pytest.fixture(autouse=True)
def _reset_clock():
    yield
    clock.set_for_tests(None)


def run_dict(**over):
    """A plain run row for the pure functions (8.2, 8.6)."""
    row = {
        "tokens_input": 12500,
        "tokens_output": 3200,
        "tokens_cache_read": 8000,
        "inference_time_s": None,
        "cost_verified_usd": None,
        "cost_reported_usd": None,
        "model_used_verified": None,
        "model_used_reported": None,
        "model_requested": None,
    }
    row.update(over)
    return row


def endpoint_dict(kind="cloud", per_gpu_hour_usd=None, gpu_count=1):
    return {"kind": kind, "per_gpu_hour_usd": per_gpu_hour_usd, "gpu_count": gpu_count}


def price_dict(model, input_per_mtok, output_per_mtok, cache_read_per_mtok):
    return {
        "model": model,
        "input_per_mtok": input_per_mtok,
        "output_per_mtok": output_per_mtok,
        "cache_read_per_mtok": cache_read_per_mtok,
    }


def seed(store, *, kind="cloud", provider_api="openrouter", per_gpu_hour_usd=None,
         gpu_count=1, state="running", price=None, run_columns=None, key="CWP",
         endpoint_name="wp07-endpoint", agent_name="worker-1"):
    """One project, ticket, endpoint, agent and run, in one transaction.

    ``price`` is ``(model, input_per_mtok, output_per_mtok, cache_read_per_mtok)``
    and adds one model_prices row. Returns the rows the tests need.
    """
    with store.transaction("system") as tx:
        project = make_project(tx, key=key)
        ticket = make_ticket(tx, project)
        endpoint = tx.insert("model_endpoints", {
            "id": ids.new_id(),
            "name": endpoint_name,
            "kind": kind,
            "provider_api": provider_api,
            "per_gpu_hour_usd": per_gpu_hour_usd,
            "gpu_count": gpu_count,
        })
        agent = make_agent(tx, endpoint, name=agent_name)
        run = make_run(tx, ticket, agent, endpoint, state=state)
        if run_columns:
            run = tx.update("runs", {"id": run["id"]}, run_columns)
        if price is not None:
            tx.insert("model_prices", {
                "id": ids.new_id(),
                "endpoint_id": endpoint["id"],
                "model": price[0],
                "input_per_mtok": price[1],
                "output_per_mtok": price[2],
                "cache_read_per_mtok": price[3],
            })
        return {"ticket": ticket, "run": run, "endpoint": endpoint}


def add_gen(tx, run, generation_id, state="verified", model=None, cost=None,
            tokens=(0, 0, 0)):
    """One run_generations row. ``tokens`` fills the three token columns."""
    return tx.insert("run_generations", {
        "id": ids.new_id(),
        "run_id": run["id"],
        "provider_generation_id": generation_id,
        "state": state,
        "attempts": 0,
        "next_attempt_at": tx.now,
        "model": model,
        "cost_usd": cost,
        "tokens_input": tokens[0],
        "tokens_output": tokens[1],
        "tokens_cache_read": tokens[2],
    })


def call_usage(store, seeded, usage):
    """One transaction: lock the ticket, then the run (4.9), then apply_usage."""
    from clockwork.services.runs import apply_usage
    with store.transaction("system") as tx:
        ticket = tx.get("tickets", {"id": seeded["ticket"]["id"]}, for_update=True)
        run = tx.get("runs", {"id": seeded["run"]["id"]}, for_update=True)
        return apply_usage(tx, run, usage)


def call_rollup(store, seeded):
    """One transaction: lock the ticket, then the run (4.9), then roll up."""
    from clockwork.services.verification import rollup_verification
    with store.transaction("system") as tx:
        ticket = tx.get("tickets", {"id": seeded["ticket"]["id"]}, for_update=True)
        run = tx.get("runs", {"id": seeded["run"]["id"]}, for_update=True)
        return rollup_verification(tx, ticket, run)


def run_row(store, seeded):
    with store.transaction("system") as tx:
        return tx.get("runs", {"id": seeded["run"]["id"]})


def gens(store, seeded):
    with store.transaction("system") as tx:
        return tx.find("run_generations", {"run_id": seeded["run"]["id"]},
                       descending=False)


def events(store, seeded):
    with store.transaction("system") as tx:
        return tx.find("ticket_events", {"ticket_id": seeded["ticket"]["id"]},
                       order_by="seq", descending=False)


def _compute_costs(run, endpoint, price):
    from clockwork.services.costs import compute_costs
    return compute_costs(run, endpoint, price)


# 8.3 price dict for the pure-function tests.
PRICE_DICT_83 = price_dict("vendor/model-x", 0.50, 1.50, 0.05)


def test_ac_32_cloud_example_8_3(store):
    result = _compute_costs(run_dict(), endpoint_dict("cloud"), PRICE_DICT_83)
    assert set(result) == {"cost_computed_usd", "throughput_tps",
                           "shadow_cost_per_mtok", "cost_usd", "model_used"}
    assert result["cost_computed_usd"] == pytest.approx(0.01145, abs=1e-8)
    assert result["throughput_tps"] is None
    assert result["shadow_cost_per_mtok"] is None
    # no reported cost: cost_usd is the computed one.
    assert result["cost_usd"] == pytest.approx(0.01145, abs=1e-8)


def test_ac_32_cost_usd_prefers_verified_over_reported(store):
    run = run_dict(cost_reported_usd=0.01145, cost_verified_usd=0.01161)
    result = _compute_costs(run, endpoint_dict("cloud"), PRICE_DICT_83)
    # 8.2 line 115: verified wins.
    assert result["cost_usd"] == pytest.approx(0.01161, abs=1e-8)
    assert result["cost_computed_usd"] == pytest.approx(0.01145, abs=1e-8)


def test_ac_32_cost_usd_reported_when_no_verified(store):
    run = run_dict(cost_reported_usd=0.02)
    result = _compute_costs(run, endpoint_dict("cloud"), PRICE_DICT_83)
    assert result["cost_usd"] == pytest.approx(0.02, abs=1e-8)
    assert result["cost_computed_usd"] == pytest.approx(0.01145, abs=1e-8)


def test_ac_32_cost_usd_zero_reported_is_a_value(store):
    run = run_dict(cost_reported_usd=0.0)
    result = _compute_costs(run, endpoint_dict("cloud"), PRICE_DICT_83)
    # zero is a value, not "missing": it wins over the computed cost.
    assert result["cost_usd"] == pytest.approx(0.0, abs=1e-8)
    assert result["cost_computed_usd"] == pytest.approx(0.01145, abs=1e-8)


def test_ac_32_local_example_8_4(store):
    run = run_dict(inference_time_s=90)
    endpoint = endpoint_dict("local", per_gpu_hour_usd=0.35, gpu_count=1)
    result = _compute_costs(run, endpoint, None)
    assert result["cost_computed_usd"] == pytest.approx(0.00875, abs=1e-8)
    assert result["throughput_tps"] == pytest.approx(174.4444, abs=1e-8)
    assert result["shadow_cost_per_mtok"] == pytest.approx(0.55732484, abs=1e-8)
    assert result["cost_usd"] == pytest.approx(0.00875, abs=1e-8)


def test_ac_32_local_two_gpus(store):
    run = run_dict(inference_time_s=90)
    endpoint = endpoint_dict("local", per_gpu_hour_usd=0.35, gpu_count=2)
    result = _compute_costs(run, endpoint, None)
    assert result["cost_computed_usd"] == pytest.approx(0.0175, abs=1e-8)
    assert result["throughput_tps"] == pytest.approx(174.4444, abs=1e-8)
    assert result["shadow_cost_per_mtok"] == pytest.approx(1.11464968, abs=1e-8)


def test_ac_32_local_no_inference_time(store):
    endpoint = endpoint_dict("local", per_gpu_hour_usd=0.35, gpu_count=1)
    for seconds in (None, 0):
        run = run_dict(inference_time_s=seconds)
        result = _compute_costs(run, endpoint, None)
        assert result["cost_computed_usd"] is None
        assert result["throughput_tps"] is None
        assert result["shadow_cost_per_mtok"] is None
        assert result["cost_usd"] == pytest.approx(0.0, abs=1e-8)


def test_ac_32_local_no_tokens_moved(store):
    run = run_dict(tokens_input=0, tokens_output=0, tokens_cache_read=0,
                   inference_time_s=90)
    endpoint = endpoint_dict("local", per_gpu_hour_usd=0.35, gpu_count=1)
    result = _compute_costs(run, endpoint, None)
    assert result["cost_computed_usd"] == pytest.approx(0.00875, abs=1e-8)
    assert result["throughput_tps"] is None
    assert result["shadow_cost_per_mtok"] is None


def test_ac_32_model_used_falls_back_down_the_chain(store):
    endpoint = endpoint_dict("cloud")
    # verified wins.
    run = run_dict(model_used_verified="v/model", model_used_reported="r/model",
                   model_requested="q/model")
    assert _compute_costs(run, endpoint, None)["model_used"] == "v/model"
    # then reported.
    run = run_dict(model_used_reported="r/model", model_requested="q/model")
    assert _compute_costs(run, endpoint, None)["model_used"] == "r/model"
    # then requested.
    run = run_dict(model_requested="q/model")
    assert _compute_costs(run, endpoint, None)["model_used"] == "q/model"
    # none set.
    run = run_dict()
    run["model_requested"] = None
    assert _compute_costs(run, endpoint, None)["model_used"] is None


def test_ac_32_cloud_zero_tokens_computes_zero(store):
    run = run_dict(tokens_input=0, tokens_output=0, tokens_cache_read=0)
    result = _compute_costs(run, endpoint_dict("cloud"), PRICE_DICT_83)
    assert result["cost_computed_usd"] == pytest.approx(0.0, abs=1e-8)
    assert result["cost_computed_usd"] is not None


def test_ac_33_no_price_pure_reported_cost(store):
    run = run_dict(cost_reported_usd=0.01145)
    result = _compute_costs(run, endpoint_dict("cloud"), None)
    assert result["cost_computed_usd"] is None
    assert result["cost_usd"] == pytest.approx(0.01145, abs=1e-8)


def test_ac_33_no_price_nothing_reported(store):
    result = _compute_costs(run_dict(), endpoint_dict("cloud"), None)
    assert result["cost_computed_usd"] is None
    assert result["cost_usd"] == pytest.approx(0.0, abs=1e-8)
    assert type(result["cost_usd"]) is float


def test_ac_33_no_price_row_through_database(store):
    seeded = seed(store)  # cloud endpoint, no price row
    returned = call_usage(store, seeded, json.loads(USAGE_81))
    row = run_row(store, seeded)
    assert returned["cost_computed_usd"] is None
    assert row["cost_computed_usd"] is None
    assert returned["cost_usd"] == pytest.approx(0.01145, abs=1e-8)
    assert row["cost_usd"] == pytest.approx(0.01145, abs=1e-8)


def test_ac_33_price_look_up_uses_model_used(store):
    seeded = seed(store, price=PRICE_83)  # row for vendor/model-x only
    # 8.2 line 113: look up by model_used_reported, or model_requested when
    # nothing was reported yet. openrouter/auto has no row: no computed cost.
    returned = call_usage(store, seeded, {
        "model_requested": "openrouter/auto",
        "tokens": {"input": 12500, "output": 3200, "cache_read": 8000},
    })
    row = run_row(store, seeded)
    assert returned["cost_computed_usd"] is None
    assert row["cost_computed_usd"] is None
    # the harness now reports the model that has a price row.
    returned = call_usage(store, seeded, {"model_used": "vendor/model-x"})
    row = run_row(store, seeded)
    assert returned["cost_computed_usd"] == pytest.approx(0.01145, abs=1e-8)
    assert row["cost_computed_usd"] == pytest.approx(0.01145, abs=1e-8)
    assert row["model_used"] == "vendor/model-x"


def test_ac_34_usage_object_8_1(store):
    clock.set_for_tests(T)
    seeded = seed(store, price=PRICE_83)
    usage = json.loads(USAGE_81)
    returned = call_usage(store, seeded, usage)
    row = run_row(store, seeded)
    for value in (returned, row):
        assert value["model_requested"] == "openrouter/auto"
        assert value["model_used_reported"] == "vendor/model-x"
        assert value["parameters"] == {"temperature": 0.8, "top_k": 40, "min_p": 0.05}
        assert value["parameters_hash"] == PARAM_HASH_81
        assert value["tokens_input"] == 12500
        assert value["tokens_output"] == 3200
        assert value["tokens_cache_read"] == 8000
        assert value["latency_ms"] == 184000
        assert value["inference_time_s"] is None
        assert value["rounds"] == 4
        assert value["cost_reported_usd"] == pytest.approx(0.01145, abs=1e-8)
        assert value["cost_computed_usd"] == pytest.approx(0.01145, abs=1e-8)
        assert value["cost_usd"] == pytest.approx(0.01145, abs=1e-8)
        assert value["model_used"] == "vendor/model-x"
        assert value["state"] == "running"
    rows = gens(store, seeded)
    assert [g["provider_generation_id"] for g in rows] == [
        "gen-aaa", "gen-bbb", "gen-ccc", "gen-ddd"]
    for g in rows:
        assert g["state"] == "pending"
        assert g["attempts"] == 0
        assert g["next_attempt_at"] == T
        assert g["model"] is None
        assert g["created_by"] == "system"
    assert events(store, seeded) == []


def test_ac_34_present_replaces_absent_stays(store):
    clock.set_for_tests(T)
    seeded = seed(store, price=PRICE_83)
    call_usage(store, seeded, json.loads(USAGE_81))
    before = run_row(store, seeded)
    returned = call_usage(store, seeded, {"tokens": {"output": 4000}, "rounds": 5})
    row = run_row(store, seeded)
    # totals, not increments; only the present members change.
    assert returned["tokens_output"] == 4000
    assert row["tokens_output"] == 4000
    assert returned["rounds"] == 5
    assert row["rounds"] == 5
    assert row["tokens_input"] == 12500
    assert row["tokens_cache_read"] == 8000
    for column in ("model_requested", "model_used_reported", "parameters",
                   "parameters_hash", "latency_ms", "cost_reported_usd"):
        assert row[column] == before[column]
    # rule 4: the cost columns are recomputed on the new tokens.
    assert returned["cost_computed_usd"] == pytest.approx(0.01265, abs=1e-8)
    assert row["cost_computed_usd"] == pytest.approx(0.01265, abs=1e-8)
    assert len(gens(store, seeded)) == 4


def test_ac_34_empty_and_none_members_change_nothing(store):
    clock.set_for_tests(T)
    seeded = seed(store, price=PRICE_83)
    call_usage(store, seeded, json.loads(USAGE_81))
    before = run_row(store, seeded)
    call_usage(store, seeded, {})
    row = run_row(store, seeded)
    for column in before:
        assert row[column] == before[column]
    # a member whose value is None counts as absent.
    call_usage(store, seeded, {
        "rounds": None, "cost_reported_usd": None, "model_used": None,
        "parameters": None, "tokens": {"input": None}, "generation_ids": None,
    })
    row = run_row(store, seeded)
    for column in before:
        assert row[column] == before[column]
    assert len(gens(store, seeded)) == 4


def test_ac_34_generation_ids_accumulate(store):
    clock.set_for_tests(T)
    seeded = seed(store, price=PRICE_83)
    call_usage(store, seeded, {"generation_ids": ["gen-aaa", "gen-bbb"]})
    rows = gens(store, seeded)
    assert len(rows) == 2
    with store.transaction("system") as tx:
        aaa = [g for g in rows if g["provider_generation_id"] == "gen-aaa"][0]
        tx.update("run_generations", {"id": aaa["id"]}, {"state": "verified"})
    before = [g["id"] for g in rows]
    call_usage(store, seeded, {"generation_ids": ["gen-bbb", "gen-ccc", "gen-ccc"]})
    rows = gens(store, seeded)
    # bbb and the duplicated ccc are ignored; only ccc is new.
    assert len(rows) == 3
    aaa = [g for g in rows if g["provider_generation_id"] == "gen-aaa"][0]
    assert aaa["state"] == "verified"
    assert [g["id"] for g in rows[:2]] == before
    call_usage(store, seeded, {"rounds": 1})
    assert len(gens(store, seeded)) == 3


def test_ac_34_add_generations_counts_new_ids(store):
    seeded = seed(store, price=PRICE_83)
    with store.transaction("system") as tx:
        run = tx.get("runs", {"id": seeded["run"]["id"]}, for_update=True)
        assert tx.add_generations(run["id"], ["gen-aaa", "gen-bbb"]) == 2
        assert tx.add_generations(run["id"], ["gen-bbb", "gen-ccc"]) == 1
        assert tx.add_generations(run["id"], []) == 0


def test_ac_34_parameters_hash_follows_parameters(store):
    clock.set_for_tests(T)
    seeded = seed(store, price=PRICE_83)
    row = run_row(store, seeded)
    assert row["parameters_hash"] == "abc123"
    # a usage without parameters leaves the hash alone.
    call_usage(store, seeded, {"tokens": {"input": 12500, "output": 3200}})
    row = run_row(store, seeded)
    assert row["parameters_hash"] == "abc123"
    # changed parameters: normalized, nulls dropped, ints stay ints.
    returned = call_usage(store, seeded, {
        "parameters": {"top_k": 40.0, "min_p": 0.05, "temperature": 0.8,
                       "top_p": None}})
    row = run_row(store, seeded)
    assert returned["parameters_hash"] == PARAM_HASH_81
    assert row["parameters_hash"] == PARAM_HASH_81
    assert "top_p" not in row["parameters"]
    assert type(row["parameters"]["top_k"]) is int
    assert row["parameters"] == {"temperature": 0.8, "top_k": 40, "min_p": 0.05}
    # the hash follows the stored parameters, not other fields.
    returned = call_usage(store, seeded, {"parameters": {}})
    row = run_row(store, seeded)
    assert returned["parameters_hash"] == PARAM_HASH_EMPTY
    assert row["parameters"] == {}
    returned = call_usage(store, seeded, {"rounds": 1})
    row = run_row(store, seeded)
    assert returned["parameters_hash"] == PARAM_HASH_EMPTY
    assert row["parameters_hash"] == PARAM_HASH_EMPTY


def test_ac_34_local_run_costs(store):
    clock.set_for_tests(T)
    seeded = seed(store, kind="local", provider_api="none",
                  per_gpu_hour_usd=0.35)
    returned = call_usage(store, seeded, {
        "tokens": {"input": 12500, "output": 3200}, "inference_time_s": 90})
    row = run_row(store, seeded)
    for value in (returned, row):
        assert value["cost_computed_usd"] == pytest.approx(0.00875, abs=1e-8)
        assert value["throughput_tps"] == pytest.approx(174.4444, abs=1e-8)
        assert value["shadow_cost_per_mtok"] == pytest.approx(0.55732484, abs=1e-8)
        assert value["cost_usd"] == pytest.approx(0.00875, abs=1e-8)
        assert value["cost_reported_usd"] is None
        assert value["verification_state"] == "not_applicable"


_seeded_83_counter = 0


def _seeded_83(store):
    """The 8.3 run, finished, with its reported values on the row."""
    global _seeded_83_counter
    _seeded_83_counter += 1
    return seed(store, state="completed", price=PRICE_83, key="CWP{}".format(_seeded_83_counter),
                endpoint_name="wp07-endpoint-{}".format(_seeded_83_counter),
                agent_name="worker-{}".format(_seeded_83_counter),
                run_columns={
                    "tokens_input": 12500, "tokens_output": 3200, "tokens_cache_read": 8000,
                    "cost_reported_usd": 0.01145, "model_used_reported": "vendor/model-x",
                })


def _add_83_gens(tx, run):
    add_gen(tx, run, "gen-aaa", model="vendor/model-x", cost=0.00310,
            tokens=(3000, 800, 2000))
    add_gen(tx, run, "gen-bbb", model="vendor/model-x", cost=0.00295,
            tokens=(3000, 800, 2000))
    add_gen(tx, run, "gen-ccc", model="vendor/model-x", cost=0.00286,
            tokens=(3000, 800, 2000))
    add_gen(tx, run, "gen-ddd", model="vendor/model-x", cost=0.00270,
            tokens=(3000, 800, 2000))


def test_ac_35_no_generations_is_failed(store):
    clock.set_for_tests(T)
    seeded = _seeded_83(store)
    with store.transaction("system") as tx:
        tx.get("runs", {"id": seeded["run"]["id"]})
    returned = call_rollup(store, seeded)
    row = run_row(store, seeded)
    for value in (returned, row):
        assert value["verification_state"] == "failed"
        assert value["verification_error"] == "no generation ids reported"
        assert value["cost_verified_usd"] is None
        assert value["verified_at"] is None
        assert value["cost_usd"] == pytest.approx(0.01145, abs=1e-8)
    rows = events(store, seeded)
    assert len(rows) == 1
    assert rows[0]["kind"] == "cost_verified"
    assert rows[0]["run_id"] == seeded["run"]["id"]
    assert rows[0]["detail"] == {"verification_state": "failed",
                                 "mismatch": False, "mismatch_reasons": []}


def test_ac_35_any_pending_keeps_pending(store):
    clock.set_for_tests(T)
    seeded = _seeded_83(store)
    with store.transaction("system") as tx:
        run = tx.get("runs", {"id": seeded["run"]["id"]})
        add_gen(tx, run, "gen-aaa", state="pending")
        add_gen(tx, run, "gen-bbb", model="vendor/model-x", cost=0.00310,
                tokens=(3000, 800, 2000))
        add_gen(tx, run, "gen-ccc", model="vendor/model-x", cost=0.00295,
                tokens=(3000, 800, 2000))
    returned = call_rollup(store, seeded)
    row = run_row(store, seeded)
    for value in (returned, row):
        assert value["verification_state"] == "pending"
        assert value["verification_error"] is None
        assert value["cost_verified_usd"] is None
        assert value["model_used_verified"] is None
        assert value["tokens_input_verified"] is None
        assert value["tokens_output_verified"] is None
        assert value["tokens_cache_read_verified"] is None
        assert value["verified_at"] is None
        assert value["models_verified"] == []
    assert events(store, seeded) == []


def test_ac_35_any_failed_is_failed(store):
    clock.set_for_tests(T)
    seeded = _seeded_83(store)
    with store.transaction("system") as tx:
        run = tx.get("runs", {"id": seeded["run"]["id"]})
        add_gen(tx, run, "gen-aaa", state="failed")
        add_gen(tx, run, "gen-bbb", model="vendor/model-x", cost=0.00310,
                tokens=(3000, 800, 2000))
        add_gen(tx, run, "gen-ccc", model="vendor/model-x", cost=0.00295,
                tokens=(3000, 800, 2000))
    returned = call_rollup(store, seeded)
    row = run_row(store, seeded)
    for value in (returned, row):
        assert value["verification_state"] == "failed"
        assert value["verification_error"] == "1 of 3 generation records unavailable"
        assert value["cost_verified_usd"] is None
    rows = events(store, seeded)
    assert len(rows) == 1
    assert rows[0]["kind"] == "cost_verified"


def test_ac_35_all_verified_is_8_3(store):
    clock.set_for_tests(T)
    seeded = _seeded_83(store)
    with store.transaction("system") as tx:
        run = tx.get("runs", {"id": seeded["run"]["id"]})
        _add_83_gens(tx, run)
    returned = call_rollup(store, seeded)
    row = run_row(store, seeded)
    for value in (returned, row):
        assert value["verification_state"] == "verified"
        assert value["cost_verified_usd"] == pytest.approx(0.01161, abs=1e-8)
        assert value["cost_reported_usd"] == pytest.approx(0.01145, abs=1e-8)
        assert value["cost_computed_usd"] == pytest.approx(0.01145, abs=1e-8)
        # spec lines 143-145: the verified cost is the effective cost.
        assert value["cost_usd"] == pytest.approx(0.01161, abs=1e-8)
        assert value["mismatch"] is False
        assert value["mismatch_reasons"] == []
        assert value["model_used_verified"] == "vendor/model-x"
        assert value["model_used"] == "vendor/model-x"
        assert value["models_verified"] == ["vendor/model-x"]
        assert value["tokens_input_verified"] == 12000
        assert value["tokens_output_verified"] == 3200
        assert value["tokens_cache_read_verified"] == 8000
        assert value["verified_at"] == T
        assert value["verification_error"] is None
        # the reported token counts are untouched by the roll-up.
        assert value["tokens_input"] == 12500
    rows = events(store, seeded)
    assert len(rows) == 1
    assert rows[0]["kind"] == "cost_verified"
    assert rows[0]["detail"] == {"verification_state": "verified",
                                 "mismatch": False, "mismatch_reasons": []}


def test_ac_35_rollup_is_idempotent(store):
    clock.set_for_tests(T)
    seeded = _seeded_83(store)
    with store.transaction("system") as tx:
        run = tx.get("runs", {"id": seeded["run"]["id"]})
        _add_83_gens(tx, run)
    first = call_rollup(store, seeded)
    second = call_rollup(store, seeded)
    for column in ("verification_state", "cost_verified_usd", "cost_usd",
                   "model_used_verified", "models_verified", "verified_at",
                   "tokens_input_verified"):
        assert second[column] == first[column]
    assert len(events(store, seeded)) == 1


def test_ac_35_model_with_highest_summed_cost(store):
    clock.set_for_tests(T)
    seeded = _seeded_83(store)
    with store.transaction("system") as tx:
        run = tx.get("runs", {"id": seeded["run"]["id"]})
        add_gen(tx, run, "gen-aaa", model="b-model", cost=0.002)
        add_gen(tx, run, "gen-bbb", model="b-model", cost=0.002)
        add_gen(tx, run, "gen-ccc", model="a-model", cost=0.003)
    returned = call_rollup(store, seeded)
    row = run_row(store, seeded)
    for value in (returned, row):
        # 0.004 beats 0.003.
        assert value["model_used_verified"] == "b-model"
        assert value["models_verified"] == ["a-model", "b-model"]
        assert value["cost_verified_usd"] == pytest.approx(0.007, abs=1e-8)
        # the run reported vendor/model-x and 0.01145: both disagree.
        assert value["mismatch"] is True
        assert value["mismatch_reasons"] == ["model", "cost"]
    rows = events(store, seeded)
    assert len(rows) == 1
    assert rows[0]["detail"]["mismatch"] is True
    assert rows[0]["detail"]["mismatch_reasons"] == ["model", "cost"]
    # a tie goes to the alphabetically first name.
    seeded2 = _seeded_83(store)
    with store.transaction("system") as tx:
        run = tx.get("runs", {"id": seeded2["run"]["id"]})
        add_gen(tx, run, "gen-aaa", model="b-model", cost=0.002)
        add_gen(tx, run, "gen-bbb", model="a-model", cost=0.002)
    returned = call_rollup(store, seeded2)
    assert returned["model_used_verified"] == "a-model"
    assert returned["models_verified"] == ["a-model", "b-model"]


def test_ac_35_rollup_tracks_the_current_rows(store):
    clock.set_for_tests(T)
    seeded = _seeded_83(store)
    with store.transaction("system") as tx:
        run = tx.get("runs", {"id": seeded["run"]["id"]})
        _add_83_gens(tx, run)
    call_rollup(store, seeded)
    assert run_row(store, seeded)["verification_state"] == "verified"
    # one generation goes back to pending: the roll-up follows the rows.
    rows = gens(store, seeded)
    with store.transaction("system") as tx:
        tx.update("run_generations", {"id": rows[0]["id"]}, {"state": "pending"})
    returned = call_rollup(store, seeded)
    row = run_row(store, seeded)
    for value in (returned, row):
        assert value["verification_state"] == "pending"
        assert value["cost_verified_usd"] is None
        assert value["verified_at"] is None
        assert value["model_used_verified"] is None
        assert value["cost_usd"] == pytest.approx(0.01145, abs=1e-8)
    # pending is not a terminal state: still exactly one event.
    assert len(events(store, seeded)) == 1
    # a run that failed with no generations is repaired by one verified record.
    seeded2 = _seeded_83(store)
    call_rollup(store, seeded2)
    assert run_row(store, seeded2)["verification_state"] == "failed"
    with store.transaction("system") as tx:
        run = tx.get("runs", {"id": seeded2["run"]["id"]})
        add_gen(tx, run, "gen-aaa", model="vendor/model-x", cost=0.00310,
                tokens=(3000, 800, 2000))
    returned = call_rollup(store, seeded2)
    assert returned["verification_state"] == "verified"
    assert run_row(store, seeded2)["verification_state"] == "verified"
    assert len(events(store, seeded2)) == 2


def test_ac_35_not_finished_or_not_openrouter(store):
    clock.set_for_tests(T)
    # a running run stays pending even with verified generations.
    seeded = seed(store, state="running", price=PRICE_83)
    with store.transaction("system") as tx:
        run = tx.get("runs", {"id": seeded["run"]["id"]})
        _add_83_gens(tx, run)
    returned = call_rollup(store, seeded)
    row = run_row(store, seeded)
    for value in (returned, row):
        assert value["verification_state"] == "pending"
    assert events(store, seeded) == []
    # a local endpoint is not openrouter: not applicable.
    seeded2 = seed(store, kind="local", provider_api="none",
                   per_gpu_hour_usd=0.35, state="completed", key="CWL",
                   endpoint_name="wp07-endpoint-local", agent_name="worker-local")
    returned = call_rollup(store, seeded2)
    row = run_row(store, seeded2)
    for value in (returned, row):
        assert value["verification_state"] == "not_applicable"
    assert events(store, seeded2) == []


def _mismatch_reasons(run, verified_cost, models_verified):
    from clockwork.services.verification import mismatch_reasons
    return mismatch_reasons(run, verified_cost, models_verified)


def test_ac_36_example_8_3_has_no_reasons(store):
    run = run_dict(model_used_reported="vendor/model-x", cost_reported_usd=0.01145)
    assert _mismatch_reasons(run, 0.01161, ["vendor/model-x"]) == []


def test_ac_36_model_reason(store):
    run = run_dict(model_used_reported="vendor/model-x", cost_reported_usd=0.01145)
    assert _mismatch_reasons(run, 0.01161, ["other/model"]) == ["model"]
    # the comparison is exact and case-sensitive.
    assert _mismatch_reasons(run, 0.01161, ["Vendor/Model-X"]) == ["model"]
    # no reported model: no model reason.
    run = run_dict(cost_reported_usd=0.01145)
    run["model_used_reported"] = None
    assert _mismatch_reasons(run, 0.01161, ["other/model"]) == []
    # the reported model is among the verified models.
    run = run_dict(model_used_reported="vendor/model-x", cost_reported_usd=0.01145)
    assert _mismatch_reasons(run, 0.01161,
                             ["other/model", "vendor/model-x"]) == []


def test_ac_36_cost_reason(store):
    # verified 1.0: more than 5% off is flagged, within 5% is not.
    # a difference of exactly 5% is not tested: floats make 1.05 against 1.0
    # come out just above 0.05.
    run = run_dict(cost_reported_usd=1.06)
    run["model_used_reported"] = None
    assert _mismatch_reasons(run, 1.0, ["vendor/model-x"]) == ["cost"]
    run = run_dict(cost_reported_usd=1.04)
    run["model_used_reported"] = None
    assert _mismatch_reasons(run, 1.0, ["vendor/model-x"]) == []
    run = run_dict(cost_reported_usd=0.94)
    run["model_used_reported"] = None
    assert _mismatch_reasons(run, 1.0, ["vendor/model-x"]) == ["cost"]
    run = run_dict(cost_reported_usd=0.96)
    run["model_used_reported"] = None
    assert _mismatch_reasons(run, 1.0, ["vendor/model-x"]) == []
    # no reported cost: no cost reason.
    run = run_dict()
    run["cost_reported_usd"] = None
    assert _mismatch_reasons(run, 1.0, ["vendor/model-x"]) == []


def test_ac_36_verified_cost_zero(store):
    run = run_dict(cost_reported_usd=0.000002)
    run["model_used_reported"] = None
    # above one millionth of a dollar is flagged.
    assert _mismatch_reasons(run, 0, ["vendor/model-x"]) == ["cost"]
    run = run_dict(cost_reported_usd=0.0000005)
    run["model_used_reported"] = None
    assert _mismatch_reasons(run, 0, ["vendor/model-x"]) == []
    run = run_dict(cost_reported_usd=0.0)
    run["model_used_reported"] = None
    assert _mismatch_reasons(run, 0, ["vendor/model-x"]) == []
    run = run_dict()
    run["cost_reported_usd"] = None
    assert _mismatch_reasons(run, 0, ["vendor/model-x"]) == []


def test_ac_36_both_reasons_in_order(store):
    run = run_dict(model_used_reported="vendor/model-x", cost_reported_usd=2.0)
    assert _mismatch_reasons(run, 1.0, ["other/model"]) == ["model", "cost"]
