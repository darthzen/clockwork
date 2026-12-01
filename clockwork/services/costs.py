def compute_costs(run: dict, endpoint: dict, price: dict | None) -> dict:
    """Return the cost columns to store on the run.

    run: the run row after the usage merge.
    endpoint: the row of model_endpoints for run["endpoint_id"].
    price: the row of model_prices for (endpoint, model), or None.
    """
    tokens_in = run["tokens_input"]
    tokens_out = run["tokens_output"]
    tokens_cache = run["tokens_cache_read"]
    computed = throughput = shadow = None

    if endpoint["kind"] == "cloud":
        if price is not None:
            computed = (tokens_in / 1e6 * price["input_per_mtok"]
                        + tokens_out / 1e6 * price["output_per_mtok"]
                        + tokens_cache / 1e6 * price["cache_read_per_mtok"])
    else:
        seconds = run["inference_time_s"]
        if seconds is not None and seconds > 0:
            computed = seconds / 3600 * endpoint["per_gpu_hour_usd"] * endpoint["gpu_count"]
            moved = tokens_in + tokens_out
            if moved > 0:
                throughput = round(moved / seconds, 4)
                shadow = round(computed / (moved / 1e6), 8)

    if computed is not None:
        computed = round(computed, 8)

    effective = 0.0
    for candidate in (run["cost_verified_usd"], run["cost_reported_usd"], computed):
        if candidate is not None:
            effective = candidate
            break

    return {
        "cost_computed_usd": computed,
        "throughput_tps": throughput,
        "shadow_cost_per_mtok": shadow,
        "cost_usd": round(effective, 8),
        "model_used": (run["model_used_verified"] or run["model_used_reported"]
                       or run["model_requested"]),
    }
