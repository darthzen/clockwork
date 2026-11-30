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
