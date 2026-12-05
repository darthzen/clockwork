"""WP-12 services: the cost-performance report (9.1-9.3)."""

from datetime import datetime, timedelta, timezone

from clockwork import auth
from clockwork.errors import ApiError
from clockwork.present import ts
from clockwork.provider import ProviderError
from clockwork.services.projects import find_project

DIMENSIONS = ("model", "parameters", "agent", "project", "ticket_type",
              "endpoint", "endpoint_kind", "tier", "day")


def _validation(field: str, message: str) -> ApiError:
    return ApiError("validation_failed", "The request is not valid.",
                    {"fields": [{"field": field, "message": message}]})


def _metrics(row: dict) -> dict:
    runs = int(row["runs"])
    runs_passed = int(row["runs_passed"])
    runs_rejected = int(row["runs_rejected"])
    runs_failed = int(row["runs_failed"])
    checks_recorded = int(row["checks_recorded"])
    checks_passed = int(row["checks_passed"])
    verdicts_recorded = int(row["verdicts_recorded"])
    verdicts_passed = int(row["verdicts_passed"])
    cost_usd = round(float(row["cost_usd"]), 8)
    tokens_input = int(row["tokens_input"])
    tokens_output = int(row["tokens_output"])
    tokens_cache_read = int(row["tokens_cache_read"])
    divisor = runs_passed + runs_rejected + runs_failed
    pass_rate = round(runs_passed / divisor, 4) if divisor else None
    check_pass_rate = round(checks_passed / checks_recorded, 4) if checks_recorded else None
    verdict_pass_rate = round(verdicts_passed / verdicts_recorded, 4) if verdicts_recorded else None
    verdict_score_avg = (round(float(row["verdict_score_avg"]), 2)
                         if row["verdict_score_avg"] is not None else None)
    cost_per_run_usd = round(cost_usd / runs, 8) if runs else None
    cost_per_pass_usd = round(cost_usd / runs_passed, 8) if runs_passed else None
    token_sum = tokens_input + tokens_output
    cost_per_mtok = (round(cost_usd / (token_sum / 1e6), 6)
                     if token_sum else None)
    p50 = (int(round(float(row["latency_p50_ms"])))
           if row["latency_p50_ms"] is not None else None)
    p95 = (int(round(float(row["latency_p95_ms"])))
           if row["latency_p95_ms"] is not None else None)
    return {
        "runs": runs,
        "runs_completed": int(row["runs_completed"]),
        "runs_failed": runs_failed,
        "runs_released": int(row["runs_released"]),
        "runs_abandoned": int(row["runs_abandoned"]),
        "runs_passed": runs_passed,
        "runs_rejected": runs_rejected,
        "pass_rate": pass_rate,
        "checks_recorded": checks_recorded,
        "checks_passed": checks_passed,
        "check_pass_rate": check_pass_rate,
        "verdicts_recorded": verdicts_recorded,
        "verdicts_passed": verdicts_passed,
        "verdict_pass_rate": verdict_pass_rate,
        "verdict_score_avg": verdict_score_avg,
        "cost_usd": cost_usd,
        "cost_per_run_usd": cost_per_run_usd,
        "cost_per_pass_usd": cost_per_pass_usd,
        "tokens_input": tokens_input,
        "tokens_output": tokens_output,
        "tokens_cache_read": tokens_cache_read,
        "cost_per_mtok": cost_per_mtok,
        "latency_p50_ms": p50,
        "latency_p95_ms": p95,
        "mismatch_count": int(row["mismatch_count"]),
        "runs_verified": int(row["runs_verified"]),
        "runs_unverified": int(row["runs_unverified"]),
    }


def _parse_ts(value: str, field: str) -> datetime:
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        raise _validation(field, "A timestamp is not valid.")
    if result.tzinfo is None:
        raise _validation(field, "A timestamp needs an offset.")
    return result


def cost_report(store, principal, group_by: str | None, date_from: str | None,
                date_to: str | None, project_id: str | None,
                agent_id: str | None, endpoint_id: str | None,
                model: str | None, ticket_type: str | None) -> dict:
    with store.transaction(principal.ref) as tx:
        if group_by is None:
            raise _validation("group_by", "One to three dimension names are required.")
        dimensions = group_by.split(",")
        if not 1 <= len(dimensions) <= 3:
            raise _validation("group_by", "One to three dimension names are required.")
        for name in dimensions:
            if name not in DIMENSIONS:
                raise _validation("group_by", "A dimension name is not valid.")
        if len(set(dimensions)) != len(dimensions):
            raise _validation("group_by", "A dimension name is repeated.")

        to = _parse_ts(date_to, "to") if date_to is not None else tx.now
        if date_from is None:
            try:
                date_from = (to - timedelta(days=30)).isoformat()
            except OverflowError:
                raise _validation("to", "Must be later than from.")
        date_from_dt = _parse_ts(date_from, "from")
        if to <= date_from_dt:
            raise _validation("to", "Must be later than from.")

        project_ids = (tx.visible_project_ids(principal.row)
                       if principal.kind == "user" else None)
        if project_id is not None:
            project = find_project(tx, project_id)
            if project is None or (project_ids is not None
                                   and project["id"] not in project_ids):
                project_ids = []
            else:
                project_ids = [project["id"]]

        if agent_id is not None:
            row = tx.get("agents", {"id": agent_id})
            if row is None:
                row = tx.get("agents", {"name": agent_id})
            agent_id = row["id"] if row is not None else agent_id
        if endpoint_id is not None:
            row = tx.get("model_endpoints", {"id": endpoint_id})
            if row is None:
                row = tx.get("model_endpoints", {"name": endpoint_id})
            endpoint_id = row["id"] if row is not None else endpoint_id

        filters = {"date_from": date_from_dt, "date_to": to,
                   "project_ids": project_ids, "agent_id": agent_id,
                   "endpoint_id": endpoint_id, "model": model,
                   "ticket_type": ticket_type}
        rows, totals = tx.cost_report(dimensions, filters)
        truncated = len(rows) > 1000
        kept = rows[:1000]

        labels: dict = {}
        if "agent" in dimensions:
            ids = {r["g1" if dimensions.index("agent") == 0
                   else "g" + str(dimensions.index("agent") + 1)]
                   for r in kept}
            labels["agent"] = {a["id"]: a["name"] for a in tx.find("agents")
                               if a["id"] in ids}
        if "project" in dimensions:
            col = "g" + str(dimensions.index("project") + 1)
            ids = {r[col] for r in kept}
            labels["project"] = {p["id"]: p["key"] for p in tx.find("projects")
                                 if p["id"] in ids}
        if "endpoint" in dimensions:
            col = "g" + str(dimensions.index("endpoint") + 1)
            ids = {r[col] for r in kept}
            labels["endpoint"] = {e["id"]: e["name"]
                                  for e in tx.find("model_endpoints")
                                  if e["id"] in ids}
        if "parameters" in dimensions:
            col = "g" + str(dimensions.index("parameters") + 1)
            labels["parameters"] = tx.parameters_by_hash([r[col] for r in kept])

        out_rows = [{"group": {name: r["g" + str(i)]
                               for i, name in enumerate(dimensions, 1)},
                     "metrics": _metrics(r)} for r in kept]
        return {"group_by": dimensions,
                "from": ts(date_from_dt), "to": ts(to),
                "rows": out_rows, "totals": _metrics(totals),
                "labels": labels, "truncated": truncated}


PERIODS = ("day", "week", "month", "all")


def period_start(period: str, now: datetime) -> datetime | None:
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "day":
        return day
    if period == "week":
        return day - timedelta(days=day.weekday())
    if period == "month":
        return day.replace(day=1)
    return None


USAGE_FIELD = {"day": "usage_daily", "week": "usage_weekly",
               "month": "usage_monthly", "all": "usage"}


def reconciliation_report(store, provider, principal, period: str | None) -> dict:
    period = period or "month"
    if period not in PERIODS:
        raise _validation("period", "Must be day, week, month or all.")
    auth.require_global_role(principal, "admin")
    with store.transaction(principal.ref) as tx:
        now = tx.now
        start = period_start(period, now)
        endpoints = sorted((e for e in tx.find("model_endpoints")
                            if e["provider_api"] == "openrouter"),
                           key=lambda e: e["name"])
        recorded = {}
        for e in endpoints:
            filters = {"date_from": start or datetime(1970, 1, 1, tzinfo=timezone.utc),
                       "date_to": now, "project_ids": None, "agent_id": None,
                       "endpoint_id": e["id"], "model": None, "ticket_type": None}
            _rows, totals = tx.cost_report(["endpoint"], filters)
            recorded[e["id"]] = (round(float(totals["cost_usd"]), 8), int(totals["runs"]))

    # Provider calls happen outside any transaction (as in 8.5).
    rows = []
    for e in endpoints:
        cost, runs = recorded[e["id"]]
        billed, error = None, None
        try:
            usage = provider.fetch_key_usage(e)
            billed = round(float(getattr(usage, USAGE_FIELD[period])), 8)
        except ProviderError as err:
            error = str(err)
        rows.append({"endpoint_id": e["id"], "endpoint_name": e["name"],
                     "billed_usd": billed, "recorded_usd": cost, "runs": runs,
                     "unattributed_usd": None if billed is None else round(billed - cost, 8),
                     "error": error})
    ok = [r for r in rows if r["error"] is None]
    return {"period": period,
            "from": ts(start) if start else None, "to": ts(now),
            "rows": rows,
            "totals": {"billed_usd": round(sum(r["billed_usd"] for r in ok), 8),
                       "recorded_usd": round(sum(r["recorded_usd"] for r in rows), 8),
                       "unattributed_usd": round(sum(r["unattributed_usd"] for r in ok), 8),
                       "endpoints_failed": len(rows) - len(ok)}}
