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
         gpu_count=1, state="running", price=None, run_columns=None):
    """One project, ticket, endpoint, agent and run, in one transaction.

    ``price`` is ``(model, input_per_mtok, output_per_mtok, cache_read_per_mtok)``
    and adds one model_prices row. Returns the rows the tests need.
    """
    with store.transaction("system") as tx:
        project = make_project(tx, key="CWP")
        ticket = make_ticket(tx, project)
        endpoint = tx.insert("model_endpoints", {
            "id": ids.new_id(),
            "name": "wp07-endpoint",
            "kind": kind,
            "provider_api": provider_api,
            "per_gpu_hour_usd": per_gpu_hour_usd,
            "gpu_count": gpu_count,
        })
        agent = make_agent(tx, endpoint)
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
        return tx.find("run_generations", {"run_id": seeded["run"]["id"]})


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
