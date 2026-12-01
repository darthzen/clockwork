from datetime import datetime, timezone


def ts(value: datetime | None) -> str | None:
    if value is None:
        return None
    value = value.astimezone(timezone.utc)
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"


def user(row: dict) -> dict:
    """5.2: the users row minus password_hash, in column order, datetimes via ts."""
    return {k: ts(v) if k.endswith("_at") else v for k, v in row.items() if k != "password_hash"}


def token(row: dict) -> dict:
    """5.2: the api_tokens row minus token_hash, in column order, datetimes via ts."""
    return {k: ts(v) if k.endswith("_at") else v for k, v in row.items() if k != "token_hash"}


def page(rows: list, limit: int, present) -> dict:
    """2.8: given up to limit + 1 rows, return the page and its next_cursor."""
    if len(rows) > limit:
        items, next_cursor = rows[:limit], rows[limit - 1]["id"]
    else:
        items, next_cursor = rows, None
    return {"items": [present(row) for row in items], "next_cursor": next_cursor}


def project(row: dict) -> dict:
    """5.2: the projects row in column order, datetimes via ts."""
    return {k: ts(v) if k.endswith("_at") else v for k, v in row.items()}


def permission(row: dict) -> dict:
    """5.2: the project_permissions row in column order, datetimes via ts."""
    return {k: ts(v) if k.endswith("_at") else v for k, v in row.items()}


def endpoint(row: dict) -> dict:
    """5.2: the model_endpoints row in column order, datetimes via ts."""
    return {k: ts(v) if k.endswith("_at") else v for k, v in row.items()}


def price(row: dict) -> dict:
    """5.2: the model_prices row in column order, datetimes via ts."""
    return {k: ts(v) if k.endswith("_at") else v for k, v in row.items()}


def agent(row: dict, endpoint_name: str | None) -> dict:
    """5.2: the agents row in column order, datetimes via ts, with
    endpoint_name as the last key."""
    out = {k: ts(v) if k.endswith("_at") else v for k, v in row.items()}
    out["endpoint_name"] = endpoint_name
    return out


def ticket_ref(key: str, number: int) -> str:
    """2.2: the project key, a hyphen, the number padded to at least 3 digits."""
    return "{}-{:03d}".format(key, number)


def ticket(row: dict, project_key: str, extras: dict) -> dict:
    """5.2: the tickets row in column order, datetimes via ts, with ref,
    project_key, labels, depends_on and ready as the last keys."""
    out = {k: ts(v) if k.endswith("_at") else v for k, v in row.items()}
    out["ref"] = ticket_ref(project_key, row["number"])
    out["project_key"] = project_key
    out["labels"] = extras["labels"]
    out["depends_on"] = extras["depends_on"]
    out["ready"] = extras["ready"]
    return out


def comment(row: dict) -> dict:
    """5.2: the ticket_comments row in column order, datetimes via ts."""
    return {k: ts(v) if k.endswith("_at") else v for k, v in row.items()}


def event(row: dict, ticket_ref: str) -> dict:
    """5.2: the ticket_events row in column order, datetimes via ts, with
    ticket_ref as the last key."""
    out = {k: ts(v) if k.endswith("_at") else v for k, v in row.items()}
    out["ticket_ref"] = ticket_ref
    return out

def check_result(row: dict) -> dict:
    """3.11: the check_results row in column order, datetimes via ts."""
    return {k: ts(v) if k.endswith("_at") else v for k, v in row.items()}


def verdict(row: dict) -> dict:
    """3.11: the verdicts row in column order, datetimes via ts."""
    return {k: ts(v) if k.endswith("_at") else v for k, v in row.items()}


def run(row: dict, ticket_ref: str, agent_name: str, extras: dict) -> dict:
    """5.5: the runs row in column order, datetimes via ts, with
    ticket_ref, agent_name, check_result and verdict as the last keys.
    extras is the run_extras entry for this run."""
    out = {k: ts(v) if k.endswith("_at") else v for k, v in row.items()}
    out["ticket_ref"] = ticket_ref
    out["agent_name"] = agent_name
    check = extras.get("check_result")
    out["check_result"] = check_result(check) if check is not None else None
    verdict = extras.get("verdict")
    out["verdict"] = verdict(verdict) if verdict is not None else None
    return out


def generation(row: dict) -> dict:
    """3.10: the run_generations row in column order, datetimes via ts."""
    return {k: ts(v) if k.endswith("_at") else v for k, v in row.items()}
