"""Contract test 10 of 10.5: event sequencing and ordered reads."""

from .conftest import make_project, make_ticket

ACTOR = "user:alice"


def test_contract_10_events_rising_seq_and_order(store):
    with store.transaction("user:alice") as tx:
        project = make_project(tx)
        ticket = make_ticket(tx, project)
        # 0001_init.sql CHECK whitelist uses bare kinds, not dotted ones.
        first = tx.append_event(ticket, "created")
        second = tx.append_event(ticket, "updated", detail={"what": "title"})
        third = tx.append_event(ticket, "updated",
                                run_id=None, detail={"to": "in_progress"})
    assert first["seq"] < second["seq"] < third["seq"]
    assert first["detail"] == {}
    assert second["detail"] == {"what": "title"}
    assert third["kind"] == "updated"

    # A second project with its own ticket and event.
    with store.transaction("user:bob") as tx:
        project2 = make_project(tx, key="BRA")
        ticket2 = make_ticket(tx, project2)
        other = tx.append_event(ticket2, "created")

    # 10.3: each named query is a method of Tx.
    with store.transaction(ACTOR) as tx:
        assert tx.max_event_seq() == other["seq"]
        after = tx.events_after(second["seq"])
        # ticket_events has no id column; seq is the primary key.
        assert [e["seq"] for e in after] == [third["seq"], other["seq"]]
        before = tx.events_after(0)
        assert [e["seq"] for e in before] == [first["seq"], second["seq"], third["seq"], other["seq"]]

        # project_ids holding one project returns only that project's events, in seq order.
        mine = tx.events_after(0, project_ids=[project["id"]])
        assert [e["seq"] for e in mine] == [first["seq"], second["seq"], third["seq"]]
        theirs = tx.events_after(0, project_ids=[project2["id"]])
        assert [e["seq"] for e in theirs] == [other["seq"]]

        # An empty list matches nothing (10.3).
        assert tx.events_after(0, project_ids=[]) == []

        # limit cuts the list.
        limited = tx.events_after(0, limit=2)
        assert [e["seq"] for e in limited] == [first["seq"], second["seq"]]
