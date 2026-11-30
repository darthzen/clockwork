"""WP-05 services: agents, endpoints and prices (5.7, 3.4, 3.5, 11.4)."""

from clockwork import auth, canonical, ids
from clockwork.errors import ApiError
from clockwork.present import agent, endpoint, page, price
from clockwork.store import UniqueViolation


def _validation(fields: list[tuple[str, str]]) -> None:
    raise ApiError("validation_failed", "The request is not valid.",
                   {"fields": [{"field": f, "message": m} for f, m in fields]})


def _by_id_or_name(tx, table: str, value: str) -> dict:
    row = tx.get(table, {"id": value})
    if row is None:
        row = tx.get(table, {"name": value})
    if row is None:
        raise ApiError("not_found", "No such resource.")
    return row


def _agent_view(tx, row: dict) -> dict:
    name = None
    if row["endpoint_id"] is not None:
        ep = tx.get("model_endpoints", {"id": row["endpoint_id"]})
        name = ep["name"] if ep is not None else None
    return agent(row, name)


def _agent_row(tx, id_or_name: str, changes: dict) -> dict:
    """The stored row with the sent fields laid over it."""
    row = _by_id_or_name(tx, "agents", id_or_name)
    out = dict(row)
    for field in ("endpoint_id", "model", "parameters", "parameters_hash",
                  "tools", "tier", "is_active"):
        if field in changes:
            out[field] = changes[field]
    return out


def _check_agent_row(tx, row: dict) -> None:
    """The two-field rules of 3.5, on the row as it will be."""
    fields = []
    if row["role"] == "worker" and row["endpoint_id"] is None:
        fields.append(("endpoint_id", "required when the role is worker"))
    if row["role"] == "worker" and row["model"] is None and row["endpoint_id"] is not None:
        fields.append(("model", "required when the role is worker"))
    if row["endpoint_id"] is not None and tx.get("model_endpoints", {"id": row["endpoint_id"]}) is None:
        fields.append(("endpoint_id", "no such endpoint"))
    if fields:
        _validation(fields)


def _endpoint_row(tx, id_or_name: str, changes: dict) -> dict:
    row = _by_id_or_name(tx, "model_endpoints", id_or_name)
    out = dict(row)
    for field in ("base_url", "provider_api", "per_gpu_hour_usd", "gpu_count",
                  "is_active"):
        if field in changes:
            out[field] = changes[field]
    return out


def _check_endpoint_row(tx, row: dict) -> None:
    """The local rules of 3.4, on the row as it will be."""
    fields = []
    if row["kind"] == "local" and row["per_gpu_hour_usd"] is None:
        fields.append(("per_gpu_hour_usd", "required when the kind is local"))
    if row["kind"] == "local" and row["provider_api"] != "none":
        fields.append(("provider_api", "must be none when the kind is local"))
    if fields:
        _validation(fields)


def list_agents(store, principal, role: str | None, is_active: bool | None,
                limit: int, cursor: str | None) -> dict:
    with store.transaction(principal.ref) as tx:
        where = {}
        if role is not None:
            where["role"] = role
        if is_active is not None:
            where["is_active"] = is_active
        rows = tx.find("agents", where or None, limit=limit + 1, before=cursor)
        names = {r["id"]: r["name"] for r in tx.find("model_endpoints")}
        return page(rows, limit,
                    lambda r: agent(r, names.get(r["endpoint_id"])))


def create_agent(store, principal, body: dict) -> dict:
    with store.transaction(principal.ref) as tx:
        auth.require_global_role(principal, "admin")
        row = {
            "name": body["name"],
            "role": body["role"],
            "endpoint_id": body["endpoint_id"],
            "model": body["model"],
            "parameters": canonical.normalize(body["parameters"]),
            "parameters_hash": canonical.parameters_hash(body["parameters"]),
            "tools": body["tools"],
            "tier": body["tier"],
            "is_active": body["is_active"],
        }
        _check_agent_row(tx, row)
        try:
            row = tx.insert("agents", {"id": ids.new_id(), **row})
        except UniqueViolation:
            raise ApiError("name_taken", "An agent with this name already exists.") from None
        return _agent_view(tx, row)


def get_agent(store, principal, id_or_name: str) -> dict:
    with store.transaction(principal.ref) as tx:
        return _agent_view(tx, _by_id_or_name(tx, "agents", id_or_name))


def patch_agent(store, principal, id_or_name: str, changes: dict) -> dict:
    with store.transaction(principal.ref) as tx:
        row = _agent_row(tx, id_or_name, changes)
        auth.require_global_role(principal, "admin")
        _check_agent_row(tx, row)
        values = {}
        for field in ("endpoint_id", "model", "tools", "tier", "is_active"):
            if field in changes:
                values[field] = changes[field]
        if "parameters" in changes:
            values["parameters"] = canonical.normalize(changes["parameters"])
            values["parameters_hash"] = canonical.parameters_hash(changes["parameters"])
        row = tx.update("agents", {"id": row["id"]}, values)
        return _agent_view(tx, row)


def list_endpoints(store, principal, limit: int, cursor: str | None) -> dict:
    with store.transaction(principal.ref) as tx:
        rows = tx.find("model_endpoints", limit=limit + 1, before=cursor)
        return page(rows, limit, endpoint)


def create_endpoint(store, principal, body: dict) -> dict:
    with store.transaction(principal.ref) as tx:
        auth.require_global_role(principal, "admin")
        row = {
            "name": body["name"],
            "kind": body["kind"],
            "base_url": body["base_url"],
            "provider_api": body["provider_api"],
            "per_gpu_hour_usd": body["per_gpu_hour_usd"],
            "gpu_count": body["gpu_count"],
            "is_active": body["is_active"],
        }
        _check_endpoint_row(tx, row)
        try:
            row = tx.insert("model_endpoints", {"id": ids.new_id(), **row})
        except UniqueViolation:
            raise ApiError("name_taken", "An endpoint with this name already exists.") from None
        return endpoint(row)


def get_endpoint(store, principal, id_or_name: str) -> dict:
    with store.transaction(principal.ref) as tx:
        return endpoint(_by_id_or_name(tx, "model_endpoints", id_or_name))


def patch_endpoint(store, principal, id_or_name: str, changes: dict) -> dict:
    with store.transaction(principal.ref) as tx:
        row = _endpoint_row(tx, id_or_name, changes)
        auth.require_global_role(principal, "admin")
        _check_endpoint_row(tx, row)
        values = {}
        for field in ("base_url", "provider_api", "per_gpu_hour_usd", "gpu_count",
                      "is_active"):
            if field in changes:
                values[field] = changes[field]
        row = tx.update("model_endpoints", {"id": row["id"]}, values)
        return endpoint(row)


def list_prices(store, principal, id_or_name: str) -> dict:
    with store.transaction(principal.ref) as tx:
        ep = _by_id_or_name(tx, "model_endpoints", id_or_name)
        rows = tx.find("model_prices", {"endpoint_id": ep["id"]},
                       order_by="model", descending=False)
        return {"items": [price(r) for r in rows]}


def put_price(store, principal, id_or_name: str, body: dict) -> dict:
    with store.transaction(principal.ref) as tx:
        ep = _by_id_or_name(tx, "model_endpoints", id_or_name)
        auth.require_global_role(principal, "admin")
        existing = tx.get("model_prices", {"endpoint_id": ep["id"], "model": body["model"]})
        if existing is not None:
            row = tx.update("model_prices", {"id": existing["id"]}, {
                "input_per_mtok": body["input_per_mtok"],
                "output_per_mtok": body["output_per_mtok"],
                "cache_read_per_mtok": body["cache_read_per_mtok"],
            })
        else:
            row = tx.insert("model_prices", {
                "id": ids.new_id(),
                "endpoint_id": ep["id"],
                "model": body["model"],
                "input_per_mtok": body["input_per_mtok"],
                "output_per_mtok": body["output_per_mtok"],
                "cache_read_per_mtok": body["cache_read_per_mtok"],
            })
        return price(row)


def delete_price(store, principal, id_or_name: str, price_id: str) -> dict:
    with store.transaction(principal.ref) as tx:
        ep = _by_id_or_name(tx, "model_endpoints", id_or_name)
        row = tx.get("model_prices", {"id": price_id})
        if row is None or row["endpoint_id"] != ep["id"]:
            raise ApiError("not_found", "No such resource.")
        auth.require_global_role(principal, "admin")
        tx.delete("model_prices", {"id": price_id})
        return {"deleted": True}
