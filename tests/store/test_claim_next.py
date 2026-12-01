"""Contract tests 6 to 8 of 10.5: next_ticket_number and select_next_ticket."""

from concurrent.futures import ThreadPoolExecutor

from .conftest import make_agent, make_endpoint, make_project, make_ticket


def test_contract_06a_number_starts_at_one(store):
    with store.transaction("system") as tx:
        project = make_project(tx, key="CN6A")
        assert tx.next_ticket_number(project["id"]) == 1
        assert tx.next_ticket_number(project["id"]) == 2
        assert tx.next_ticket_number(project["id"]) == 3


def test_contract_06b_number_is_per_project(store):
    with store.transaction("system") as tx:
        first = make_project(tx, key="CN6B1")
        second = make_project(tx, key="CN6B2")
        assert tx.next_ticket_number(first["id"]) == 1
        assert tx.next_ticket_number(second["id"]) == 1
        assert tx.next_ticket_number(first["id"]) == 2


def test_contract_07a_priority_then_oldest(store):
    priorities = ["low", "urgent", "medium", "high", "urgent"]
    with store.transaction("system") as tx:
        project = make_project(tx, key="CN7A")
        endpoint = make_endpoint(tx, name="cn7a-ep")
        agent = make_agent(tx, endpoint, name="cn7a-agent", tier=2)
        tickets = [make_ticket(tx, project, number=n, title="t{}".format(n))
                   for n in range(1, 6)]
        for ticket, priority in zip(tickets, priorities):
            tx.update("tickets", {"id": ticket["id"]}, {"priority": priority})
        urgent = sorted((t for t, p in zip(tickets, priorities)
                         if p == "urgent"), key=lambda t: t["id"])
        expected = [urgent[0]["id"], urgent[1]["id"],
                    tickets[3]["id"], tickets[2]["id"], tickets[0]["id"]]
    for expected_id in expected:
        with store.transaction("system") as tx2:
            row = tx2.select_next_ticket(agent, None, None, None)
            assert row["id"] == expected_id
            tx2.update("tickets", {"id": row["id"]}, {"status": "blocked"})
    with store.transaction("system") as tx3:
            assert tx3.select_next_ticket(agent, None, None, None) is None


def test_contract_07b_min_tier(store):
    with store.transaction("system") as tx:
        project = make_project(tx, key="CN7B")
        endpoint = make_endpoint(tx, name="cn7b-ep")
        low = make_agent(tx, endpoint, name="cn7b-low", tier=2)
        equal = make_agent(tx, endpoint, name="cn7b-equal", tier=3)
        high = make_agent(tx, endpoint, name="cn7b-high", tier=4)
        ticket = make_ticket(tx, project, number=1)
        tx.update("tickets", {"id": ticket["id"]}, {"min_tier": 3})
    with store.transaction("system") as tx:
        assert tx.select_next_ticket(low, None, None, None) is None
    with store.transaction("system") as tx:
        row = tx.select_next_ticket(equal, None, None, None)
        assert row["id"] == ticket["id"]
        tx.update("tickets", {"id": row["id"]}, {"status": "blocked"})
        tx.update("tickets", {"id": row["id"]}, {"status": "open"})
    with store.transaction("system") as tx:
        row = tx.select_next_ticket(high, None, None, None)
        assert row["id"] == ticket["id"]
        tx.update("tickets", {"id": row["id"]}, {"status": "open"})


def test_contract_07c_assignee(store):
    with store.transaction("system") as tx:
        project = make_project(tx, key="CN7C")
        endpoint = make_endpoint(tx, name="cn7c-ep")
        a = make_agent(tx, endpoint, name="cn7c-a", tier=2)
        b = make_agent(tx, endpoint, name="cn7c-b", tier=2)
        assigned = make_ticket(tx, project, number=1)
        tx.update("tickets", {"id": assigned["id"]},
                  {"assignee_agent_id": b["id"]})
        unassigned = make_ticket(tx, project, number=2)
    with store.transaction("system") as tx:
        row = tx.select_next_ticket(a, None, None, None)
        assert row["id"] == unassigned["id"]
        tx.update("tickets", {"id": row["id"]}, {"status": "blocked"})
    with store.transaction("system") as tx:
        row = tx.select_next_ticket(b, None, None, None)
        assert row["id"] == assigned["id"]
        tx.update("tickets", {"id": row["id"]}, {"status": "blocked"})
        tx.update("tickets", {"id": row["id"]}, {"status": "open"})
    with store.transaction("system") as tx:
        assert tx.select_next_ticket(a, None, None, None) is None


def test_contract_07d_filter_project(store):
    with store.transaction("system") as tx:
        p1 = make_project(tx, key="CN7D1")
        p2 = make_project(tx, key="CN7D2")
        endpoint = make_endpoint(tx, name="cn7d-ep")
        agent = make_agent(tx, endpoint, name="cn7d-agent", tier=2)
        t1 = make_ticket(tx, p1, number=1)
        t2 = make_ticket(tx, p2, number=1)
    with store.transaction("system") as tx:
        row = tx.select_next_ticket(agent, p2["id"], None, None)
        assert row["id"] == t2["id"]
        tx.update("tickets", {"id": row["id"]}, {"status": "blocked"})
    with store.transaction("system") as tx:
        row = tx.select_next_ticket(agent, p1["id"], None, None)
        assert row["id"] == t1["id"]
        tx.update("tickets", {"id": row["id"]}, {"status": "open"})
    with store.transaction("system") as tx:
        assert tx.select_next_ticket(agent, p2["id"], None, None) is None


def test_contract_07d_filter_type(store):
    with store.transaction("system") as tx:
        project = make_project(tx, key="CN7E")
        endpoint = make_endpoint(tx, name="cn7e-ep")
        agent = make_agent(tx, endpoint, name="cn7e-agent", tier=2)
        bug = make_ticket(tx, project, number=1)
        tx.update("tickets", {"id": bug["id"]}, {"type": "bug"})
        task = make_ticket(tx, project, number=2)
        assert task["type"] == "task"
    with store.transaction("system") as tx:
        row = tx.select_next_ticket(agent, None, "bug", None)
        assert row["id"] == bug["id"]
        tx.update("tickets", {"id": row["id"]}, {"status": "blocked"})
    with store.transaction("system") as tx:
        row = tx.select_next_ticket(agent, None, "task", None)
        assert row["id"] == task["id"]
        tx.update("tickets", {"id": row["id"]}, {"status": "open"})
    with store.transaction("system") as tx:
        assert tx.select_next_ticket(agent, None, "bug", None) is None


def test_contract_07d_filter_min_tier(store):
    with store.transaction("system") as tx:
        project = make_project(tx, key="CN7F")
        endpoint = make_endpoint(tx, name="cn7f-ep")
        agent = make_agent(tx, endpoint, name="cn7f-agent", tier=4)
        older = make_ticket(tx, project, number=1)
        tx.update("tickets", {"id": older["id"]}, {"min_tier": 2})
        newer = make_ticket(tx, project, number=2)
        tx.update("tickets", {"id": newer["id"]}, {"min_tier": 3})
    with store.transaction("system") as tx:
        row = tx.select_next_ticket(agent, None, None, 3)
        assert row["id"] == newer["id"]
        tx.update("tickets", {"id": row["id"]}, {"status": "blocked"})
    with store.transaction("system") as tx:
        assert tx.select_next_ticket(agent, None, None, 3) is None


def test_contract_07e_dependencies(store):
    with store.transaction("system") as tx:
        project = make_project(tx, key="CN7G")
        endpoint = make_endpoint(tx, name="cn7g-ep")
        agent = make_agent(tx, endpoint, name="cn7g-agent", tier=2)
        t1 = make_ticket(tx, project, number=1)
        t2 = make_ticket(tx, project, number=2)
        tx.insert("ticket_dependencies",
                  {"ticket_id": t2["id"], "depends_on_ticket_id": t1["id"]})
    for status in ("blocked", "cancelled", "in_progress"):
        with store.transaction("system") as tx:
            tx.update("tickets", {"id": t1["id"]}, {"status": status})
        with store.transaction("system") as tx:
            assert tx.select_next_ticket(agent, None, None, None) is None
    with store.transaction("system") as tx:
        tx.update("tickets", {"id": t1["id"]}, {"status": "done"})
    with store.transaction("system") as tx:
        row = tx.select_next_ticket(agent, None, None, None)
        assert row["id"] == t2["id"]
        tx.update("tickets", {"id": row["id"]}, {"status": "open"})


def test_contract_07f_status_and_project(store):
    with store.transaction("system") as tx:
        project = make_project(tx, key="CN7H")
        endpoint = make_endpoint(tx, name="cn7h-ep")
        agent = make_agent(tx, endpoint, name="cn7h-agent", tier=2)
        statuses = ["in_progress", "in_review", "blocked", "done",
                    "needs_human", "cancelled"]
        for i, status in enumerate(statuses):
            ticket = make_ticket(tx, project, number=i + 1)
            tx.update("tickets", {"id": ticket["id"]}, {"status": status})
        paused = make_project(tx, key="CN7H2")
        tx.update("projects", {"id": paused["id"]}, {"status": "paused"})
        t_paused = make_ticket(tx, paused, number=1)
        archived = make_project(tx, key="CN7H3")
        tx.update("projects", {"id": archived["id"]}, {"status": "archived"})
        t_archived = make_ticket(tx, archived, number=1)
        assert t_paused["status"] == "open"
        assert t_archived["status"] == "open"
    with store.transaction("system") as tx:
        assert tx.select_next_ticket(agent, None, None, None) is None


def test_contract_07g_row_keys_match_get(store):
    with store.transaction("system") as tx:
        project = make_project(tx, key="CN7I")
        endpoint = make_endpoint(tx, name="cn7i-ep")
        agent = make_agent(tx, endpoint, name="cn7i-agent", tier=2)
        ticket = make_ticket(tx, project, number=1)
    with store.transaction("system") as tx:
        row = tx.select_next_ticket(agent, None, None, None)
        assert row is not None
        assert list(row.keys()) == list(
            tx.get("tickets", {"id": row["id"]}).keys())
        tx.update("tickets", {"id": row["id"]}, {"status": "open"})


def _second_call(store, agent):
    with store.transaction("system") as tx2:
        row = tx2.select_next_ticket(agent, None, None, None)
        if row is None:
            return None
        tx2.update("tickets", {"id": row["id"]}, {"status": "blocked"})
        return row["id"]


def test_contract_08a_two_tickets_two_transactions(store):
    with store.transaction("system") as tx:
        project = make_project(tx, key="CN8A")
        endpoint = make_endpoint(tx, name="cn8a-ep")
        agent = make_agent(tx, endpoint, name="cn8a-agent", tier=2)
        t1 = make_ticket(tx, project, number=1)
        t2 = make_ticket(tx, project, number=2)
        assert t1["id"] < t2["id"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        with store.transaction("system") as tx1:
            first = tx1.select_next_ticket(agent, None, None, None)
            assert first["id"] == t1["id"]
            second = pool.submit(_second_call, store, agent).result(timeout=10)
            assert second == t2["id"]
            tx1.update("tickets", {"id": t1["id"]}, {"status": "blocked"})


def test_contract_08b_one_ticket_two_transactions(store):
    with store.transaction("system") as tx:
        project = make_project(tx, key="CN8B")
        endpoint = make_endpoint(tx, name="cn8b-ep")
        agent = make_agent(tx, endpoint, name="cn8b-agent", tier=2)
        ticket = make_ticket(tx, project, number=1)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with store.transaction("system") as tx1:
            first = tx1.select_next_ticket(agent, None, None, None)
            assert first["id"] == ticket["id"]
            second = pool.submit(_second_call, store, agent).result(timeout=10)
            assert second is None
            tx1.update("tickets", {"id": ticket["id"]}, {"status": "open"})
    with store.transaction("system") as tx3:
        row = tx3.select_next_ticket(agent, None, None, None)
        assert row["id"] == ticket["id"]
        tx3.update("tickets", {"id": row["id"]}, {"status": "open"})
