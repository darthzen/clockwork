from clockwork.services.costs import compute_costs


MISMATCH_THRESHOLD = 0.05


def mismatch_reasons(run: dict, verified_cost: float, models_verified: list[str]) -> list[str]:
    reasons = []
    reported_model = run["model_used_reported"]
    if reported_model is not None and reported_model not in models_verified:
        reasons.append("model")
    reported_cost = run["cost_reported_usd"]
    if reported_cost is not None:
        if verified_cost > 0:
            if abs(reported_cost - verified_cost) / verified_cost > MISMATCH_THRESHOLD:
                reasons.append("cost")
        elif reported_cost > 0.000001:
            reasons.append("cost")
    return reasons


def rollup_verification(tx, ticket: dict, run: dict) -> dict:
    """Recompute verification columns of a run. Ticket and run must be locked (4.9)."""
    endpoint = tx.get("model_endpoints", {"id": run["endpoint_id"]})
    old_state = run["verification_state"]
    changes = {"verification_error": None, "mismatch": False, "mismatch_reasons": [],
               "cost_verified_usd": None, "model_used_verified": None, "models_verified": [],
               "tokens_input_verified": None, "tokens_output_verified": None,
               "tokens_cache_read_verified": None, "verified_at": None}

    if endpoint["provider_api"] != "openrouter":
        state = "not_applicable"
    elif run["state"] == "running":
        state = "pending"
    else:
        gens = tx.find("run_generations", {"run_id": run["id"]})
        failed = [g for g in gens if g["state"] == "failed"]
        if not gens:
            state = "failed"
            changes["verification_error"] = "no generation ids reported"
        elif any(g["state"] == "pending" for g in gens):
            state = "pending"
        elif failed:
            state = "failed"
            changes["verification_error"] = (
                f"{len(failed)} of {len(gens)} generation records unavailable")
        else:
            state = "verified"
            cost_by_model: dict[str, float] = {}
            for g in gens:
                cost_by_model[g["model"]] = cost_by_model.get(g["model"], 0.0) + g["cost_usd"]
            # the model that cost the most; ties go to the alphabetically first name
            top_model = sorted(cost_by_model, key=lambda m: (-cost_by_model[m], m))[0]
            verified_cost = round(sum(g["cost_usd"] for g in gens), 8)
            changes.update({
                "cost_verified_usd": verified_cost,
                "model_used_verified": top_model,
                "models_verified": sorted(cost_by_model),
                "tokens_input_verified": sum(g["tokens_input"] for g in gens),
                "tokens_output_verified": sum(g["tokens_output"] for g in gens),
                "tokens_cache_read_verified": sum(g["tokens_cache_read"] for g in gens),
                "verified_at": tx.now,
            })
            reasons = mismatch_reasons(run, verified_cost, changes["models_verified"])  # 8.6
            changes["mismatch"] = bool(reasons)
            changes["mismatch_reasons"] = reasons

    changes["verification_state"] = state
    merged = {**run, **changes}
    price = tx.get("model_prices", {"endpoint_id": run["endpoint_id"],
                                    "model": run["model_used_reported"] or run["model_requested"]})
    changes.update(compute_costs(merged, endpoint, price))
    run = tx.update("runs", {"id": run["id"]}, changes)
    if state != old_state and state in ("verified", "failed"):
        tx.append_event(ticket, "cost_verified", run_id=run["id"],
                        detail={"verification_state": state, "mismatch": run["mismatch"],
                                "mismatch_reasons": run["mismatch_reasons"]})
    return run
