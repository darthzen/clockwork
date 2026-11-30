"""Contract test 10 of 10.5: event sequencing and ordered reads."""

from .conftest import make_project, make_ticket


def test_contract_10_events_rising_seq_and_order(store):
    with store.transaction("user:alice") as tx:
        project = make_project(tx)
        ticket = make_ticket(tx, project)
        first = tx.append_event(ticket, "ticket.created")
        second = tx.append_event(ticket, "ticket.edited", detail={"what": "title"})
        third = tx.append_event(ticket, "ticket.status_changed",
                                run_id=None, detail={"to": "in_progress"})
    assert first["seq"] < second["seq"] < third["seq"]
    assert first["detail"] == {}
    assert second["detail"] == {"what": "title"}
    assert third["kind"] == "ticket.status_changed"

    with store.transaction("user:alice") as tx:
        assert tx.max_event_seq() == third["seq"]
        after = tx.events_after(second["seq"])
        assert [e["id"] for e in after] == [third["id"]]
        before = tx.events_after(0)
        assert [e["seq"] for e in before] == [first["seq"], second["seq"], third["seq"]]
        filtered = tx.events_after(0, project_ids=[other := "no-such-project"])
        assert filtered == []
