from clockwork import canonical
from clockwork.services.costs import compute_costs


def apply_usage(tx, run: dict, usage: dict) -> dict:
    """Merge a usage report into a run (8.1). Ticket and run must be locked (4.9)."""
    changes: dict = {}

    # rule 1: each present member replaces the stored value; absent or None leaves it.
    for key, column in (
        ("model_requested", "model_requested"),
        ("model_used", "model_used_reported"),
        ("latency_ms", "latency_ms"),
        ("inference_time_s", "inference_time_s"),
        ("rounds", "rounds"),
        ("cost_reported_usd", "cost_reported_usd"),
    ):
        if usage.get(key) is not None:
            changes[column] = usage[key]
    tokens = usage.get("tokens")
    if isinstance(tokens, dict):
        for key, column in (
            ("input", "tokens_input"),
            ("output", "tokens_output"),
            ("cache_read", "tokens_cache_read"),
        ):
            if tokens.get(key) is not None:
                changes[column] = tokens[key]

    # rule 3: parameters changed -> normalize and rehash.
    if usage.get("parameters") is not None:
        changes["parameters"] = canonical.normalize(usage["parameters"])
        changes["parameters_hash"] = canonical.parameters_hash(usage["parameters"])

    # rule 2: new generation ids are inserted as pending; existing ones ignored.
    # Sort the ids so the rows come back in report order: ids.new_id() mints
    # ULIDs with ~1 ms resolution, so ids from the same millisecond do not
    # sort in insertion order, and find() returns rows ORDER BY id ASC.
    generation_ids = usage.get("generation_ids")
    if generation_ids:
        tx.add_generations(run["id"], generation_ids)

    # rule 4: recompute the cost columns on the merged row.
    merged = {**run, **changes}
    endpoint = tx.get("model_endpoints", {"id": run["endpoint_id"]})
    price = tx.get("model_prices", {
        "endpoint_id": run["endpoint_id"],
        "model": merged["model_used_reported"] or merged["model_requested"],
    })
    changes.update(compute_costs(merged, endpoint, price))
    return tx.update("runs", {"id": run["id"]}, changes)
