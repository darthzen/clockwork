"""Contract tests 1 to 5 and 9 of 10.5, against the Store and Tx interface."""

import pytest

from clockwork import clock
from psycopg.errors import UniqueViolation

from .conftest import (make_agent, make_endpoint, make_project, make_run,
                       make_ticket, make_user)

ACTOR = "user:alice"


def test_contract_01_audit_columns(store):
    from clockwork import ids

    with store.transaction(ACTOR) as tx:
        fixed = tx.now  # the transaction's own clock.now(), captured at entry
        row = tx.insert("users", {
            "id": ids.new_id(), "email": "a@b.c", "display_name": "A",
            "password_hash": "x", "role": "owner"})
        assert row["created_by"] == ACTOR
        assert row["created_at"] == fixed
        assert row["updated_by"] == ACTOR
        assert row["updated_at"] == fixed

    # A second, committed transaction must see the row (10.5 contract 1:
    # audit columns come from the transaction's actor and clock).
    from datetime import timedelta
    later = fixed + timedelta(seconds=5)
    clock.set_for_tests(later)
    try:
        with store.transaction("user:bob") as tx2:
            updated = tx2.update("users", {"id": row["id"]},
                                 {"display_name": "A2"})
    finally:
        clock.set_for_tests(None)
    assert updated["updated_by"] == "user:bob"
    assert updated["updated_at"] == later
    assert updated["created_by"] == ACTOR
    assert updated["created_at"] == fixed


def test_contract_02_get_missing_update_missing(store):
    with store.transaction(ACTOR) as tx:
        assert tx.get("users", {"id": "does-not-exist"}) is None
        with pytest.raises(LookupError):
            tx.update("users", {"id": "does-not-exist"}, {"display_name": "X"})


def test_contract_03_jsonb_roundtrip(store):
    from clockwork import ids

    blob = {"a": [1, 2, 3], "b": {"nested": True}}
    with store.transaction(ACTOR) as tx:
        row = tx.insert("agents", {
            "id": ids.new_id(), "name": "json-blob",
            "parameters": blob, "parameters_hash": "h",
            "endpoint_id": None, "model": None, "role": "verifier"})
    with store.transaction(ACTOR) as tx2:
        read_back = tx2.get("agents", {"id": row["id"]})
        assert read_back["parameters"] == blob

    # Contract 3: a top-level list too. agents.tools is a jsonb column whose
    # natural value is a list (spec 3.1, line 131).
    tool_list = ["read_file", "write_file", "shell"]
    with store.transaction(ACTOR) as tx3:
        row2 = tx3.insert("agents", {
            "id": ids.new_id(), "name": "json-list",
            "parameters": {}, "parameters_hash": "h",
            "endpoint_id": None, "model": None, "role": "verifier",
            "tools": tool_list})
    with store.transaction(ACTOR) as tx4:
        read_list = tx4.get("agents", {"id": row2["id"]})
        assert read_list["tools"] == tool_list


def test_contract_04_find_pagination(store):
    from clockwork import ids

    with store.transaction(ACTOR) as tx:
        for n in range(10):
            tx.insert("users", {
                "id": ids.new_id(), "email": f"u{n}@b.c",
                "display_name": f"U{n:02d}", "password_hash": "x",
                "role": "member"})

    pages, seen = [], []
    cursor = None
    with store.transaction(ACTOR) as tx:
        for _ in range(3):
            page = tx.find("users", order_by="id", descending=True, limit=4,
                           before=cursor)
            pages.append(page)
            seen.extend(r["id"] for r in page)
            cursor = page[-1]["id"]
    assert len(pages[0]) == 4 and len(pages[1]) == 4 and len(pages[2]) == 2
    assert len(set(seen)) == 10
    ordered = [r["id"] for page in pages for r in page]
    assert ordered == sorted(ordered, reverse=True)

    # `before` continues exactly after the last row, no gap, no repeat.
    with store.transaction(ACTOR) as tx:
        page1 = tx.find("users", order_by="id", descending=True, limit=4)
        page2 = tx.find("users", order_by="id", descending=True, limit=4,
                        before=page1[-1]["id"])
    assert [r["id"] for r in page1 + page2] == ordered[:8]


def test_contract_05_rollback_and_commit(store):
    from clockwork import ids

    new_id = ids.new_id()
    with pytest.raises(RuntimeError):
        with store.transaction(ACTOR) as tx:
            tx.insert("users", {
                "id": new_id, "email": "gone@b.c", "display_name": "G",
                "password_hash": "x", "role": "member"})
            raise RuntimeError("boom")
    with store.transaction(ACTOR) as tx:
        assert tx.get("users", {"id": new_id}) is None

    kept_id = ids.new_id()
    with store.transaction(ACTOR) as tx:
        tx.insert("users", {
            "id": kept_id, "email": "kept@b.c", "display_name": "K",
            "password_hash": "x", "role": "member"})
    with store.transaction(ACTOR) as tx:
        assert tx.get("users", {"id": kept_id}) is not None


def test_contract_09_one_running_run_per_ticket(store):
    with store.transaction(ACTOR) as tx:
        user = make_user(tx)
        project = make_project(tx)
        endpoint = make_endpoint(tx)
        agent = make_agent(tx, endpoint)
        ticket = make_ticket(tx, project)
        make_run(tx, ticket, agent, endpoint)
        with pytest.raises(UniqueViolation):
            make_run(tx, ticket, agent, endpoint)
