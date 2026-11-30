"""Contract test 10 of 10.5: event sequencing and ordered reads."""

from .conftest import make_project, make_ticket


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

    # 10.3 lists these under "Each is a method of Tx", but the contract scope
    # put them on Store; calling them on the store (spec oddity, flagged).
    assert store.max_event_seq() == third["seq"]
    after = store.events_after(second["seq"])
    # ticket_events has no id column; seq is the primary key.
    assert [e["seq"] for e in after] == [third["seq"]]
    before = store.events_after(0)
    assert [e["seq"] for e in before] == [first["seq"], second["seq"], third["seq"]]
    filtered = store.events_after(0, project_ids=[other := "no-such-project"])
    assert filtered == []
