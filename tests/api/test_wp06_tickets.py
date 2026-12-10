"""WP-06: AC-23 to AC-27. Tickets, create and PATCH (14.6)."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from clockwork import clock
from clockwork.present import ts

FIXED = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)

TICKET_KEYS = ["id", "project_id", "number", "title", "description",
               "acceptance_criteria", "type", "status", "priority",
               "assignee_agent_id", "claimant_run_id", "parent_id", "due_at",
               "estimate", "blocked_reason", "machine_check_command",
               "requires_verdict", "min_tier", "max_attempts", "attempt_count",
               "timeout_count", "started_at", "completed_at", "metadata",
               "created_by", "created_at", "updated_by", "updated_at", "ref",
               "project_key", "labels", "depends_on", "ready"]
GET_TICKET_KEYS = TICKET_KEYS + ["runs"]
EVENT_KEYS = ["seq", "project_id", "ticket_id", "run_id", "kind", "detail",
              "created_by", "created_at", "updated_by", "updated_at",
              "ticket_ref"]


def expect_error(response, status, code):
    assert response.status_code == status
    body = response.json()
    assert body["error"]["code"] == code
    return body


def named_fields(body):
    return [f["field"] for f in body["error"]["details"]["fields"]]


def assert_ticket(obj):
    assert list(obj.keys()) == TICKET_KEYS
    return obj


def assert_get_ticket(obj):
    assert list(obj.keys()) == GET_TICKET_KEYS
    return obj


def assert_event(obj):
    assert list(obj.keys()) == EVENT_KEYS
    return obj


def make_agent_token(client, admin_headers, role):
    """A verifier or runner with a working token, made through the API."""
    body = {"name": "wp06-{}-{}".format(role, role), "role": role}
    if role == "worker":
        ep = client.post("/api/v1/endpoints", headers=admin_headers,
                         json={"name": "wp06-endpoint-{}".format(role),
                               "kind": "local",
                               "per_gpu_hour_usd": 0.5})
        assert ep.status_code == 201, ep.text
        body["endpoint_id"] = ep.json()["id"]
        body["model"] = "wp06-model"
    r = client.post("/api/v1/agents", headers=admin_headers, json=body)
    assert r.status_code == 201, r.text
    agent = r.json()
    r = client.post("/api/v1/auth/tokens", headers=admin_headers,
                    json={"name": "t",
                          "principal": "agent:{}".format(agent["id"])})
    assert r.status_code == 201, r.text
    token = r.json()["token"]
    return {"id": agent["id"], "ref": "agent:{}".format(agent["id"]),
            "headers": {"Authorization": "Bearer " + token}}


def create_ticket(client, headers, project_id, **fields):
    body = {"title": "Do the thing", "acceptance_criteria": "it works"}
    body.update(fields)
    return client.post("/api/v1/projects/{}/tickets".format(project_id),
                       headers=headers, json=body)


def events_of(client, headers, ticket_id):
    r = client.get("/api/v1/tickets/{}/events?limit=200".format(ticket_id),
                   headers=headers)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    return sorted(items, key=lambda e: e["seq"])


def list_project_tickets(client, headers, project_id):
    r = client.get("/api/v1/projects/{}/tickets?limit=200".format(project_id),
                   headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["items"]


# --- AC-23: create and numbering ---------------------------------------------


def test_ac_23_create_defaults_and_event(client, new_user, new_project):
    clock.set_for_tests(FIXED)
    m = new_user(role="member")
    proj = new_project(key="PRJ", grants={m["id"]: "member"})

    r = create_ticket(client, m["headers"], proj["id"])
    assert r.status_code == 201, r.text
    t = assert_ticket(r.json())
    assert t["number"] == 1
    assert t["ref"] == "PRJ-001"
    assert t["project_key"] == "PRJ"
    assert t["project_id"] == proj["id"]
    assert t["title"] == "Do the thing"
    assert t["description"] == ""
    assert t["acceptance_criteria"] == "it works"
    assert t["type"] == "task"
    assert t["status"] == "open"
    assert t["priority"] == "medium"
    assert t["requires_verdict"] is True
    assert t["min_tier"] == 2
    assert t["max_attempts"] == 5
    assert t["attempt_count"] == 0
    assert t["timeout_count"] == 0
    assert t["metadata"] == {}
    assert t["labels"] == []
    assert t["depends_on"] == []
    assert t["ready"] is True
    for key in ("assignee_agent_id", "claimant_run_id", "parent_id", "due_at",
                "estimate", "blocked_reason", "machine_check_command",
                "started_at", "completed_at"):
        assert t[key] is None
    assert t["created_by"] == m["ref"]
    assert t["updated_by"] == m["ref"]
    assert t["created_at"] == ts(FIXED)
    assert t["updated_at"] == ts(FIXED)

    r = client.get("/api/v1/tickets/{}".format(t["id"]), headers=m["headers"])
    assert r.status_code == 200, r.text
    g = assert_get_ticket(r.json())
    assert g["runs"] == []
    for key in TICKET_KEYS:
        assert g[key] == t[key]

    events = events_of(client, m["headers"], t["id"])
    assert len(events) == 1
    e = assert_event(events[0])
    assert e["kind"] == "created"
    assert e["run_id"] is None
    assert e["detail"] == {"status_to": "open"}
    assert e["created_by"] == m["ref"]
    assert e["ticket_ref"] == "PRJ-001"


def test_ac_23_numbering_per_project(client, store, new_user, new_project):
    m = new_user(role="member")
    proj = new_project(key="PRJ", grants={m["id"]: "member"})
    r1 = create_ticket(client, m["headers"], proj["id"])
    assert r1.status_code == 201
    t2 = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    t3 = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    assert t2["number"] == 2 and t2["ref"] == "PRJ-002"
    assert t3["number"] == 3 and t3["ref"] == "PRJ-003"

    other = new_project(key="OTH")
    t = assert_ticket(create_ticket(client, m["headers"], other["id"]).json())
    assert t["number"] == 1 and t["ref"] == "OTH-001"

    proj1234 = new_project(key="NUM")
    # new_project is a factory, not a wrapper: seed the counter through the
    # store (the test has no user with a grant on this project).
    with store.transaction("system") as tx:
        tx.update("projects", {"id": proj1234["id"]},
                  {"next_ticket_number": 1234})
    t = assert_ticket(create_ticket(client, m["headers"], proj1234["id"]).json())
    assert t["number"] == 1234 and t["ref"] == "NUM-1234"


def test_ac_23_ten_simultaneous_creates(client, new_user, new_project):
    m = new_user(role="member")
    proj = new_project(key="PRJ", grants={m["id"]: "member"})
    barrier = threading.Barrier(10)
    lock = threading.Lock()
    results = []

    def one():
        barrier.wait()
        r = create_ticket(client, m["headers"], proj["id"])
        with lock:
            results.append(r)

    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(one) for _ in range(10)]
        for f in futures:
            f.result()

    assert all(r.status_code == 201 for r in results), \
        [r.status_code for r in results]
    tickets = [assert_ticket(r.json()) for r in results]
    assert sorted(t["number"] for t in tickets) == list(range(1, 11))
    assert len({t["ref"] for t in tickets}) == 10
    items = list_project_tickets(client, m["headers"], proj["id"])
    assert len(items) == 10


def test_ac_23_create_all_optional_fields(client, new_user, new_project,
                                          new_agent):
    m = new_user(role="member")
    proj = new_project(key="PRJ", grants={m["id"]: "member"})
    t1 = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    assert create_ticket(client, m["headers"], proj["id"]).status_code == 201
    agent = new_agent()

    body = {
        "title": "Full ticket",
        "acceptance_criteria": "it works",
        "description": "The description",
        "type": "bug",
        "priority": "urgent",
        "due_at": "2026-12-01T10:00:00+02:00",
        "estimate": 2.5,
        "labels": ["b", "a", "b"],
        "assignee_agent_id": agent["id"],
        "machine_check_command": "make check",
        "metadata": {"k": [1, 2]},
        "parent_id": t1["ref"],
        "depends_on": [t1["id"], "PRJ-2"],
    }
    r = client.post("/api/v1/projects/{}/tickets".format(proj["id"]),
                    headers=m["headers"], json=body)
    assert r.status_code == 201, r.text
    t = assert_ticket(r.json())
    assert t["number"] == 3
    assert t["description"] == "The description"
    assert t["type"] == "bug"
    assert t["priority"] == "urgent"
    assert t["due_at"] == "2026-12-01T08:00:00.000Z"
    assert t["estimate"] == 2.5
    assert t["labels"] == ["a", "b"]
    assert t["assignee_agent_id"] == agent["id"]
    assert t["machine_check_command"] == "make check"
    assert t["metadata"] == {"k": [1, 2]}
    assert t["parent_id"] == t1["id"]
    id2 = _ticket2_id(client, m["headers"], proj)
    assert t["depends_on"] == sorted([t1["id"], id2])
    assert t["ready"] is False

    r = client.get("/api/v1/tickets/{}".format(t["id"]), headers=m["headers"])
    assert r.status_code == 200
    g = assert_get_ticket(r.json())
    for key in TICKET_KEYS:
        assert g[key] == t[key]


def _ticket2_id(client, headers, proj):
    for item in list_project_tickets(client, headers, proj["id"]):
        if item["number"] == 2:
            return item["id"]
    raise AssertionError("ticket 2 not found")


def test_ac_23_create_who(client, new_user, new_project, new_agent):
    m = new_user(role="owner")
    owner = new_user(role="owner")
    proj = new_project(key="PRJ")
    viewer = new_user(role="viewer")
    none_user = new_user(role="none")
    client.put("/api/v1/projects/{}/permissions/{}".format(proj["id"],
                   viewer["id"]), headers=owner["headers"],
               json={"role": "viewer"})
    client.put("/api/v1/projects/{}/permissions/{}".format(proj["id"],
                   none_user["id"]), headers=owner["headers"],
               json={"role": "none"})

    r = create_ticket(client, viewer["headers"], proj["id"])
    expect_error(r, 403, "forbidden")

    r = create_ticket(client, {}, proj["id"])
    expect_error(r, 401, "unauthenticated")

    # control: M sees the project (global owner sees all projects)
    r = create_ticket(client, m["headers"], proj["id"])
    assert r.status_code == 201, r.text
    t = assert_ticket(r.json())

    # none grant: 404, body equal to a truly missing project.
    # m is a global owner and sees all projects (10.3), so the control
    # must use a user with no grant at all and no role that sees projects.
    r_none = create_ticket(client, none_user["headers"], proj["id"])
    expect_error(r_none, 404, "not_found")
    r_missing = create_ticket(client, none_user["headers"], "0" * 26)
    expect_error(r_missing, 404, "not_found")
    assert r_none.json() == r_missing.json()

    # after the 403 and the 404 the project has exactly the control ticket
    items = list_project_tickets(client, owner["headers"], proj["id"])
    assert [i["id"] for i in items] == [t["id"]]

    # a member grant on a global viewer: 201
    global_viewer = new_user(role="viewer")
    client.put("/api/v1/projects/{}/permissions/{}".format(proj["id"],
                   global_viewer["id"]), headers=owner["headers"],
               json={"role": "member"})
    r = create_ticket(client, global_viewer["headers"], proj["id"])
    assert r.status_code == 201, r.text
    assert_ticket(r.json())


def test_ac_23_create_project_status(client, new_user, new_project):
    m = new_user(role="member")
    archived = new_project(key="ARC", status="archived",
                           grants={m["id"]: "member"})
    r = create_ticket(client, m["headers"], archived["id"])
    body = expect_error(r, 409, "project_not_active")
    assert body["error"]["details"] == {"status": "archived"}

    paused = new_project(key="PSD", status="paused",
                         grants={m["id"]: "member"})
    r = create_ticket(client, m["headers"], paused["id"])
    assert r.status_code == 201, r.text
    assert_ticket(r.json())

    # the path accepts the project key as well as the id (2.2)
    proj = new_project(key="KEY", grants={m["id"]: "member"})
    r = client.post("/api/v1/projects/KEY/tickets", headers=m["headers"],
                    json={"title": "By key", "acceptance_criteria": "it works"})
    assert r.status_code == 201, r.text
    t = assert_ticket(r.json())
    assert t["project_id"] == proj["id"]
    assert t["project_key"] == "KEY"


def test_ac_23_create_validation(client, new_user, new_project, new_agent):
    m = new_user(role="member")
    proj = new_project(key="VAL", grants={m["id"]: "member"})

    def invalid(body, fields):
        r = client.post("/api/v1/projects/{}/tickets".format(proj["id"]),
                        headers=m["headers"], json=body)
        b = expect_error(r, 422, "validation_failed")
        for f in fields:
            assert any(x == f or x.startswith(f + ".")
                       for x in named_fields(b)), (f, named_fields(b))

    base = {"title": "t", "acceptance_criteria": "c"}
    invalid({"acceptance_criteria": "c"}, ["title"])
    invalid({**base, "title": ""}, ["title"])
    invalid({**base, "title": "   "}, ["title"])
    invalid({**base, "title": "x" * 201}, ["title"])
    invalid({"title": "t"}, ["acceptance_criteria"])
    invalid({**base, "type": "Bad"}, ["type"])
    invalid({**base, "priority": "asap"}, ["priority"])
    invalid({**base, "estimate": -1}, ["estimate"])
    invalid({**base, "labels": ["Bad"]}, ["labels"])
    invalid({**base, "labels": ["a"] * 21}, ["labels"])
    invalid({**base, "depends_on": ["x"] * 51}, ["depends_on"])
    invalid({**base, "min_tier": 0}, ["min_tier"])
    invalid({**base, "min_tier": 5}, ["min_tier"])
    invalid({**base, "max_attempts": 0}, ["max_attempts"])
    invalid({**base, "max_attempts": 21}, ["max_attempts"])
    invalid({**base, "metadata": [1]}, ["metadata"])
    invalid({**base, "due_at": "2026-12-01T10:00:00"}, ["due_at"])
    invalid({**base, "status": "open"}, ["status"])
    invalid({**base, "number": 1}, ["number"])

    verifier = make_agent_token(client, new_user(role="admin")["headers"],
                                "verifier")
    invalid({**base, "assignee_agent_id": verifier["id"]},
            ["assignee_agent_id"])
    invalid({**base, "assignee_agent_id": "0" * 26},
            ["assignee_agent_id"])

    # afterwards the project has no ticket; control: the list answers 200
    items = list_project_tickets(client, m["headers"], proj["id"])
    assert items == []


# --- AC-24: one ticket, three names ------------------------------------------


def _seven(client, headers, proj):
    for i in range(1, 8):
        r = create_ticket(client, headers, proj["id"], title="t{}".format(i))
        assert r.status_code == 201, r.text
    for item in list_project_tickets(client, headers, proj["id"]):
        if item["number"] == 7:
            return item
    raise AssertionError("ticket 7 not found")


def test_ac_24_three_names_same_ticket(client, new_user, new_project):
    m = new_user(role="member")
    proj = new_project(key="PRJ", grants={m["id"]: "member"})
    t7 = _seven(client, m["headers"], proj)

    bodies = []
    for name in ("PRJ-7", "PRJ-007", "PRJ-0007", t7["id"]):
        r = client.get("/api/v1/tickets/{}".format(name), headers=m["headers"])
        assert r.status_code == 200, r.text
        g = assert_get_ticket(r.json())
        assert g["number"] == 7
        bodies.append(r.json())
    assert bodies[1] == bodies[0]
    assert bodies[2] == bodies[0]
    assert bodies[3] == bodies[0]


def test_ac_24_bad_names_are_404(client, new_user, new_project):
    m = new_user(role="member")
    proj = new_project(key="PRJ", grants={m["id"]: "member"})
    t7 = _seven(client, m["headers"], proj)

    # control: the ticket exists
    r = client.get("/api/v1/tickets/{}".format(t7["id"]), headers=m["headers"])
    assert r.status_code == 200

    for name in ("PRJ-8", "PRJ-x", "NOPE-1", "prj-7", "PRJ-99999999999",
                 "A" * 26):
        r = client.get("/api/v1/tickets/{}".format(name), headers=m["headers"])
        expect_error(r, 404, "not_found")


def test_ac_24_visibility(client, new_user, new_project, new_agent):
    m = new_user(role="member")
    none_user = new_user(role="none")
    viewer = new_user(role="viewer")
    proj = new_project(key="PRJ", grants={m["id"]: "member",
                                          none_user["id"]: "none",
                                          viewer["id"]: "viewer"})
    t7 = _seven(client, m["headers"], proj)

    # control: M gets 200
    r = client.get("/api/v1/tickets/{}".format(t7["id"]), headers=m["headers"])
    assert r.status_code == 200

    r_none_id = client.get("/api/v1/tickets/{}".format(t7["id"]),
                           headers=none_user["headers"])
    expect_error(r_none_id, 404, "not_found")
    r_none_ref = client.get("/api/v1/tickets/PRJ-7",
                            headers=none_user["headers"])
    expect_error(r_none_ref, 404, "not_found")
    r_missing = client.get("/api/v1/tickets/PRJ-8", headers=m["headers"])
    expect_error(r_missing, 404, "not_found")
    assert r_none_id.json() == r_missing.json()
    assert r_none_ref.json() == r_missing.json()

    r = client.get("/api/v1/tickets/PRJ-7", headers=viewer["headers"])
    assert r.status_code == 200, r.text

    agent = new_agent()
    r = client.get("/api/v1/tickets/PRJ-7", headers=agent["headers"])
    assert r.status_code == 200, r.text


# --- AC-25: policy defaults ---------------------------------------------------


_POL_KEYS = ["POL", "POL2", "POL3"]
_POL_N = 0


def _policy_project(client, admin):
    global _POL_N
    key = _POL_KEYS[_POL_N % 3]
    _POL_N += 1
    r = client.post("/api/v1/projects", headers=admin["headers"],
                    json={"key": key, "name": "Policy",
                          "default_requires_verdict": False,
                          "default_min_tier": 3,
                          "default_max_attempts": 7})
    assert r.status_code == 201, r.text
    return r.json()


def test_ac_25_defaults_copied(client, new_user, new_project):
    admin = new_user(role="admin")
    proj = _policy_project(client, admin)
    m = new_user(role="member")
    client.put("/api/v1/projects/{}/permissions/{}".format(proj["id"],
                   m["id"]), headers=admin["headers"],
               json={"role": "member"})
    r = create_ticket(client, m["headers"], proj["id"])
    assert r.status_code == 201, r.text
    t = assert_ticket(r.json())
    assert t["requires_verdict"] is False
    assert t["min_tier"] == 3
    assert t["max_attempts"] == 7


def test_ac_25_explicit_fields_win(client, new_user, new_project):
    admin = new_user(role="admin")
    proj = _policy_project(client, admin)
    m = new_user(role="member")
    client.put("/api/v1/projects/{}/permissions/{}".format(proj["id"],
                   m["id"]), headers=admin["headers"],
               json={"role": "member"})
    r = create_ticket(client, m["headers"], proj["id"],
                      requires_verdict=True, min_tier=4, max_attempts=9)
    assert r.status_code == 201, r.text
    t = assert_ticket(r.json())
    assert t["requires_verdict"] is True
    assert t["min_tier"] == 4
    assert t["max_attempts"] == 9


def _chat_project(client, admin, key, verdict):
    """A policy project like _policy_project, with the verdict default given
    and tier 2 / 5 attempts so a tier-2 worker can claim in it (D25 tests)."""
    r = client.post("/api/v1/projects", headers=admin["headers"],
                    json={"key": key, "name": "Chat policy",
                          "default_requires_verdict": verdict,
                          "default_min_tier": 2,
                          "default_max_attempts": 5})
    assert r.status_code == 201, r.text
    return r.json()


def test_ac_25_agent_and_roles(client, new_user, new_project, new_agent):
    admin = new_user(role="admin")
    proj = _policy_project(client, admin)

    worker = new_agent()
    r = create_ticket(client, worker["headers"], proj["id"],
                      requires_verdict=False, min_tier=1, max_attempts=20)
    assert r.status_code == 201, r.text
    t = assert_ticket(r.json())
    assert t["requires_verdict"] is True
    assert t["min_tier"] == 3
    assert t["max_attempts"] == 7
    assert t["created_by"] == worker["ref"]

    r = client.get("/api/v1/tickets/{}".format(t["id"]),
                   headers=worker["headers"])
    assert r.status_code == 200
    g = assert_get_ticket(r.json())
    assert g["requires_verdict"] is True
    assert g["min_tier"] == 3
    assert g["max_attempts"] == 7

    verifier = make_agent_token(client, admin["headers"], "verifier")
    r = create_ticket(client, verifier["headers"], proj["id"])
    expect_error(r, 403, "forbidden")
    runner = make_agent_token(client, admin["headers"], "runner")
    r = create_ticket(client, runner["headers"], proj["id"])
    expect_error(r, 403, "forbidden")

    items = list_project_tickets(client, admin["headers"], proj["id"])
    assert [i["id"] for i in items] == [t["id"]]


def test_ac_25_agent_chat_ticket_takes_project_default(client, new_user,
                                                       new_project, new_agent):
    """D25, 4.8, 5.4: an agent-created chat ticket takes the project's
    default_requires_verdict; the request's value is ignored; every other
    type an agent creates is still forced to true."""
    admin = new_user(role="admin")
    off = _chat_project(client, admin, "CHTOFF", False)
    on = _chat_project(client, admin, "CHTON", True)
    worker = new_agent()

    # the false project, the request says true
    r = create_ticket(client, worker["headers"], off["id"], type="chat",
                      requires_verdict=True)
    assert r.status_code == 201, r.text
    t_off = assert_ticket(r.json())
    assert t_off["requires_verdict"] is False
    assert t_off["type"] == "chat"
    assert t_off["min_tier"] == 2
    assert t_off["max_attempts"] == 5
    r = client.get("/api/v1/tickets/{}".format(t_off["id"]),
                   headers=worker["headers"])
    assert r.status_code == 200
    g = assert_get_ticket(r.json())
    assert g["requires_verdict"] is False

    # the true project, the request says false
    r = create_ticket(client, worker["headers"], on["id"], type="chat",
                      requires_verdict=False)
    assert r.status_code == 201, r.text
    t_on = assert_ticket(r.json())
    assert t_on["requires_verdict"] is True
    assert t_on["type"] == "chat"
    assert t_on["min_tier"] == 2
    assert t_on["max_attempts"] == 5
    r = client.get("/api/v1/tickets/{}".format(t_on["id"]),
                   headers=worker["headers"])
    assert r.status_code == 200
    g = assert_get_ticket(r.json())
    assert g["requires_verdict"] is True

    # in the false project, another type is still forced to true
    r = create_ticket(client, worker["headers"], off["id"], type="task",
                      requires_verdict=False)
    assert r.status_code == 201, r.text
    t_task = assert_ticket(r.json())
    assert t_task["requires_verdict"] is True
    r = client.get("/api/v1/tickets/{}".format(t_task["id"]),
                   headers=worker["headers"])
    assert r.status_code == 200
    assert assert_get_ticket(r.json())["requires_verdict"] is True


def test_ac_25_agent_chat_ticket_closes_on_complete(client, new_user,
                                                    new_project, new_agent):
    """D25: in a project whose default is false, an agent-created chat ticket
    the agent holds closes on completion instead of waiting in in_review."""
    admin = new_user(role="admin")
    off = _chat_project(client, admin, "CHTCLOSE", False)
    worker = new_agent()

    r = create_ticket(client, worker["headers"], off["id"], type="chat",
                      requires_verdict=True, assignee_agent_id=worker["id"])
    assert r.status_code == 201, r.text
    t = assert_ticket(r.json())
    assert t["requires_verdict"] is False

    r = client.post("/api/v1/tickets/{}/claim".format(t["id"]),
                    headers=worker["headers"], json={})
    assert r.status_code == 201, r.text
    body = r.json()
    assert_ticket(body["ticket"])
    run_id = body["run"]["id"]

    r = client.post("/api/v1/runs/{}/complete".format(run_id),
                    headers=worker["headers"],
                    json={"result_summary": "conversation recorded"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert assert_ticket(body["ticket"])["status"] == "done"
    assert body["run"]["requires_verdict"] is False

    r = client.get("/api/v1/tickets/{}".format(t["id"]),
                   headers=worker["headers"])
    assert r.status_code == 200
    g = assert_get_ticket(r.json())
    assert g["status"] == "done"
    assert g["requires_verdict"] is False
    assert g["runs"][0]["requires_verdict"] is False


def test_d27_record_only_types(client, new_user, new_project, new_agent):
    """D27: a type the project lists in record_only_types is treated like
    chat when an agent creates it; unlisted types are still forced true;
    the list is set by PATCH, sorted and de-duplicated, and validated."""
    admin = new_user(role="admin")
    off = _chat_project(client, admin, "RECOFF", False)
    worker = new_agent()
    url = "/api/v1/projects/{}".format(off["id"])
    assert off["record_only_types"] == []

    for bad in (["Extract"], [""], "extract", None, ["x"] * 21):
        r = client.patch(url, headers=admin["headers"], json={"record_only_types": bad})
        expect_error(r, 422, "validation_failed")
    r = client.patch(url, headers=admin["headers"],
                     json={"record_only_types": ["extract", "extract", "audit"]})
    assert r.status_code == 200, r.text
    assert r.json()["record_only_types"] == ["audit", "extract"]

    r = create_ticket(client, worker["headers"], off["id"], type="extract",
                      requires_verdict=True, assignee_agent_id=worker["id"])
    assert r.status_code == 201, r.text
    t = assert_ticket(r.json())
    assert t["requires_verdict"] is False
    run_id = client.post("/api/v1/tickets/{}/claim".format(t["id"]),
                         headers=worker["headers"], json={}).json()["run"]["id"]
    r = client.post("/api/v1/runs/{}/complete".format(run_id),
                    headers=worker["headers"], json={"result_summary": "extracted"})
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["status"] == "done"

    r = create_ticket(client, worker["headers"], off["id"], type="canon",
                      requires_verdict=False)
    assert assert_ticket(r.json())["requires_verdict"] is True

    # a person's ticket is untouched by the list
    r = create_ticket(client, admin["headers"], off["id"], type="extract",
                      requires_verdict=True)
    assert assert_ticket(r.json())["requires_verdict"] is True

# --- AC-26: PATCH --------------------------------------------------------------


def _patch_setup(client, new_user, new_project, new_agent):
    m = new_user(role="member")
    n = new_user(role="member")
    admin = new_user(role="admin")
    proj = new_project(key="PAT", grants={m["id"]: "member",
                                          n["id"]: "member"})
    t = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    return m, n, admin, proj, t


def _patch(client, headers, ticket_id, body):
    return client.patch("/api/v1/tickets/{}".format(ticket_id),
                        headers=headers, json=body)


def test_ac_26_absent_unchanged(client, new_user, new_project, new_agent):
    m, n, admin, proj, t = _patch_setup(client, new_user, new_project,
                                        new_agent)
    before = dict(t)
    r = _patch(client, n["headers"], t["ref"], {"title": "New"})
    assert r.status_code == 200, r.text
    t2 = assert_ticket(r.json())
    assert t2["title"] == "New"
    assert t2["updated_by"] == n["ref"]
    assert t2["status"] == "open"
    for key in TICKET_KEYS:
        if key in ("title", "updated_by", "updated_at"):
            continue
        assert t2[key] == before[key], key


def test_ac_26_null_clears(client, new_user, new_project, new_agent):
    m, n, admin, proj, t0 = _patch_setup(client, new_user, new_project,
                                         new_agent)
    worker = new_agent()
    # a ticket with all five set, made through the API
    t = assert_ticket(create_ticket(
        client, m["headers"], proj["id"],
        assignee_agent_id=worker["id"], due_at="2026-12-01T08:00:00Z",
        estimate=1.5, machine_check_command="make check").json())
    # set the remaining two through PATCH (parent_id needs a real ticket)
    r = _patch(client, n["headers"], t["id"],
               {"parent_id": t0["id"]})
    assert r.status_code == 200, r.text
    t = assert_ticket(r.json())
    assert t["parent_id"] == t0["id"]
    assert t["due_at"] is not None
    assert t["estimate"] == 1.5
    assert t["machine_check_command"] == "make check"

    r = _patch(client, n["headers"], t["id"],
               {"assignee_agent_id": None, "parent_id": None,
                "due_at": None, "estimate": None,
                "machine_check_command": None})
    assert r.status_code == 200, r.text
    t2 = assert_ticket(r.json())
    for key in ("assignee_agent_id", "parent_id", "due_at", "estimate",
                "machine_check_command"):
        assert t2[key] is None, key

    r = client.get("/api/v1/tickets/{}".format(t["id"]), headers=n["headers"])
    assert r.status_code == 200
    g = assert_get_ticket(r.json())
    for key in ("assignee_agent_id", "parent_id", "due_at", "estimate",
                "machine_check_command"):
        assert g[key] is None, key

    # create, set parent_id, clear five fields: three events (3.12, 5.4)
    events = events_of(client, n["headers"], t["id"])
    assert len(events) == 3
    e = assert_event(events[2])
    assert e["kind"] == "updated"
    assert set(e["detail"]["changes"].keys()) == {
        "assignee_agent_id", "parent_id", "due_at", "estimate",
        "machine_check_command"}


def test_ac_26_null_on_required(client, new_user, new_project, new_agent):
    m, n, admin, proj, t = _patch_setup(client, new_user, new_project,
                                        new_agent)
    before = assert_get_ticket(client.get("/api/v1/tickets/{}".format(t["id"]),
                                          headers=n["headers"]).json())
    before_body = {k: before[k] for k in TICKET_KEYS}
    events_before = events_of(client, n["headers"], t["id"])

    for field in ("title", "acceptance_criteria", "description", "type",
                  "priority", "labels", "depends_on", "requires_verdict",
                  "min_tier", "max_attempts", "metadata"):
        r = _patch(client, n["headers"], t["id"], {field: None})
        b = expect_error(r, 422, "validation_failed")
        assert any(x == field or x.startswith(field + ".")
                   for x in named_fields(b)), (field, named_fields(b))
        r = client.get("/api/v1/tickets/{}".format(t["id"]),
                       headers=n["headers"])
        after = assert_get_ticket(r.json())
        for key in TICKET_KEYS:
            assert after[key] == before_body[key], (field, key)
    assert len(events_of(client, n["headers"], t["id"])) == len(events_before)


def test_ac_26_arrays_replace(client, new_user, new_project, new_agent):
    m, n, admin, proj, t = _patch_setup(client, new_user, new_project,
                                        new_agent)
    r = _patch(client, n["headers"], t["id"], {"labels": ["a", "b"]})
    assert r.status_code == 200, r.text
    t = assert_ticket(r.json())
    assert t["labels"] == ["a", "b"]

    r = _patch(client, n["headers"], t["id"], {"labels": ["c", "b"]})
    assert r.status_code == 200, r.text
    t = assert_ticket(r.json())
    assert t["labels"] == ["b", "c"]

    r = _patch(client, n["headers"], t["id"], {"labels": []})
    assert r.status_code == 200, r.text
    assert assert_ticket(r.json())["labels"] == []

    t1 = t
    t2 = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    t3 = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    r = _patch(client, n["headers"], t1["id"],
               {"depends_on": [t2["id"], t3["id"]]})
    assert r.status_code == 200, r.text
    t = assert_ticket(r.json())
    assert t["depends_on"] == sorted([t2["id"], t3["id"]])

    r = _patch(client, n["headers"], t1["id"],
               {"depends_on": [t3["ref"]]})
    assert r.status_code == 200, r.text
    t = assert_ticket(r.json())
    assert t["depends_on"] == [t3["id"]]

    r = _patch(client, n["headers"], t1["id"], {"depends_on": []})
    assert r.status_code == 200, r.text
    assert assert_ticket(r.json())["depends_on"] == []


def test_ac_26_event_lists_changes(client, new_user, new_project, new_agent):
    clock.set_for_tests(FIXED)
    m, n, admin, proj, t = _patch_setup(client, new_user, new_project,
                                        new_agent)
    events = events_of(client, n["headers"], t["id"])
    assert len(events) == 1

    new_time = FIXED + timedelta(hours=1)
    clock.set_for_tests(new_time)
    old_title = t["title"]
    r = _patch(client, n["headers"], t["id"],
               {"title": "Changed", "priority": t["priority"],
                "due_at": "2026-12-02T09:30:00Z", "labels": ["z", "y"]})
    assert r.status_code == 200, r.text
    assert_ticket(r.json())

    events = events_of(client, n["headers"], t["id"])
    assert len(events) == 2
    e = assert_event(events[1])
    assert e["kind"] == "updated"
    assert e["run_id"] is None
    assert e["created_by"] == n["ref"]
    assert e["created_at"] == ts(new_time)
    assert e["detail"] == {
        "changes": {
            "title": [old_title, "Changed"],
            "due_at": [None, "2026-12-02T09:30:00.000Z"],
            "labels": [[], ["y", "z"]],
        }
    }
    assert "priority" not in e["detail"]["changes"]


def test_ac_26_no_change_no_event(client, new_user, new_project, new_agent):
    clock.set_for_tests(FIXED)
    m, n, admin, proj, t = _patch_setup(client, new_user, new_project,
                                        new_agent)
    r = _patch(client, n["headers"], t["id"], {"title": "Set once"})
    assert r.status_code == 200, r.text
    t = assert_ticket(r.json())
    r = _patch(client, n["headers"], t["id"],
               {"due_at": "2026-12-01T10:00:00+02:00", "labels": ["a", "b"]})
    assert r.status_code == 200, r.text
    t = assert_ticket(r.json())
    updated_at = t["updated_at"]
    updated_by = t["updated_by"]

    clock.set_for_tests(FIXED + timedelta(hours=1))
    for body in ({},
                 {"title": "Set once"},
                 {"labels": ["b", "a"]},
                 {"due_at": "2026-12-01T09:00:00+01:00"}):
        r = _patch(client, n["headers"], t["id"], body)
        assert r.status_code == 200, r.text
        after = assert_ticket(r.json())
        assert after["updated_at"] == updated_at
        assert after["updated_by"] == updated_by
    assert len(events_of(client, n["headers"], t["id"])) == 3


def test_ac_26_policy_and_assignee(client, new_user, new_project, new_agent):
    m, n, admin, proj, t = _patch_setup(client, new_user, new_project,
                                        new_agent)
    r = _patch(client, n["headers"], t["id"],
               {"requires_verdict": False, "min_tier": 4, "max_attempts": 1})
    assert r.status_code == 200, r.text
    t2 = assert_ticket(r.json())
    assert t2["requires_verdict"] is False
    assert t2["min_tier"] == 4
    assert t2["max_attempts"] == 1

    verifier = make_agent_token(client, admin["headers"], "verifier")
    r = _patch(client, n["headers"], t["id"],
               {"assignee_agent_id": verifier["id"]})
    b = expect_error(r, 422, "validation_failed")
    assert any(x == "assignee_agent_id" or
               x.startswith("assignee_agent_id.") for x in named_fields(b))


def test_ac_26_who(client, new_user, new_project, new_agent):
    m = new_user(role="member")
    n = new_user(role="member")
    viewer = new_user(role="viewer")
    none_user = new_user(role="none")
    proj = new_project(key="WHO", grants={m["id"]: "member",
                                          n["id"]: "member",
                                          viewer["id"]: "viewer",
                                          none_user["id"]: "none"})
    t = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())

    r = _patch(client, viewer["headers"], t["id"], {"title": "x"})
    expect_error(r, 403, "forbidden")

    # control: M gets 200
    r = _patch(client, n["headers"], t["id"], {"title": "By N"})
    assert r.status_code == 200, r.text

    r = _patch(client, none_user["headers"], t["id"], {"title": "x"})
    expect_error(r, 404, "not_found")

    r = _patch(client, {}, t["id"], {"title": "x"})
    expect_error(r, 401, "unauthenticated")

    r = _patch(client, n["headers"], "PRJ-9", {"title": "x"})
    expect_error(r, 404, "not_found")

    # archived: 409 with details; paused: 200
    archived = new_project(key="ARC", status="archived",
                           grants={m["id"]: "member", n["id"]: "member"})
    r = create_ticket(client, m["headers"], archived["id"])
    body = expect_error(r, 409, "project_not_active")
    assert body["error"]["details"] == {"status": "archived"}
    ta = r.json()

    paused = new_project(key="PSD", status="paused",
                         grants={m["id"]: "member", n["id"]: "member"})
    tp = assert_ticket(create_ticket(client, m["headers"], paused["id"]).json())
    r = _patch(client, m["headers"], tp["id"], {"title": "Paused ok"})
    assert r.status_code == 200, r.text
    assert assert_ticket(r.json())["title"] == "Paused ok"

    # after each refusal the title is unchanged
    r = client.get("/api/v1/tickets/{}".format(t["id"]), headers=m["headers"])
    assert assert_get_ticket(r.json())["title"] == "By N"


def test_ac_26_patch_in_every_status(client, new_user, new_project, new_agent,
                                     new_ticket):
    m, n, admin, proj, t = _patch_setup(client, new_user, new_project,
                                        new_agent)
    done = new_ticket(proj, status="done")
    r = _patch(client, n["headers"], done["ref"], {"title": "x"})
    assert r.status_code == 200, r.text
    t2 = assert_ticket(r.json())
    assert t2["status"] == "done"
    assert t2["title"] == "x"

    for field, value in (("status", "open"), ("number", 1),
                         ("project_id", "0" * 26),
                         ("blocked_reason", "a reason")):
        r = _patch(client, n["headers"], t["id"], {field: value})
        b = expect_error(r, 422, "validation_failed")
        assert any(x == field or x.startswith(field + ".")
                   for x in named_fields(b)), (field, named_fields(b))


def test_ac_26_patch_array_rules(client, new_user, new_project, new_agent):
    m, n, admin, proj, t = _patch_setup(client, new_user, new_project,
                                        new_agent)
    before = assert_get_ticket(client.get("/api/v1/tickets/{}".format(t["id"]),
                                          headers=n["headers"]).json())
    before_body = {k: before[k] for k in TICKET_KEYS}
    events_before = events_of(client, n["headers"], t["id"])

    r = _patch(client, n["headers"], t["id"], {"labels": ["Bad"]})
    b = expect_error(r, 422, "validation_failed")
    assert any(x == "labels" or x.startswith("labels.")
               for x in named_fields(b)), named_fields(b)

    r = _patch(client, n["headers"], t["id"],
               {"labels": ["ok"] + ["l{}".format(i) for i in range(20)]})
    b = expect_error(r, 422, "validation_failed")
    assert any(x == "labels" or x.startswith("labels.")
               for x in named_fields(b)), named_fields(b)

    r = _patch(client, n["headers"], t["id"],
               {"depends_on": ["0" * 26] * 51})
    b = expect_error(r, 422, "validation_failed")
    assert any(x == "depends_on" or x.startswith("depends_on.")
               for x in named_fields(b)), named_fields(b)

    after = assert_get_ticket(client.get("/api/v1/tickets/{}".format(t["id"]),
                                         headers=n["headers"]).json())
    for key in TICKET_KEYS:
        assert after[key] == before_body[key], key
    assert len(events_of(client, n["headers"], t["id"])) == len(events_before)

    # control: a valid label is 200
    r = _patch(client, n["headers"], t["id"], {"labels": ["ok"]})
    assert r.status_code == 200, r.text
    assert assert_ticket(r.json())["labels"] == ["ok"]


def test_ac_26_labels_only_moves_updated(client, new_user, new_project, new_agent):
    clock.set_for_tests(FIXED)
    m, n, admin, proj, t = _patch_setup(client, new_user, new_project,
                                        new_agent)
    new_time = FIXED + timedelta(hours=1)
    clock.set_for_tests(new_time)

    r = _patch(client, n["headers"], t["id"], {"labels": ["x"]})
    assert r.status_code == 200, r.text
    t2 = assert_ticket(r.json())
    assert t2["labels"] == ["x"]
    assert t2["updated_by"] == n["ref"]
    assert t2["updated_at"] == ts(new_time)

    other = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    clock.set_for_tests(new_time + timedelta(hours=1))
    r = _patch(client, n["headers"], t["id"], {"depends_on": [other["id"]]})
    assert r.status_code == 200, r.text
    t3 = assert_ticket(r.json())
    assert t3["depends_on"] == [other["id"]]
    assert t3["updated_by"] == n["ref"]
    assert t3["updated_at"] == ts(new_time + timedelta(hours=1))


# --- AC-27: no agent may PATCH (D13) -----------------------------------------


def test_ac_27_no_agent_may_patch(client, new_user, new_project, new_agent):
    m = new_user(role="member")
    admin = new_user(role="admin")
    proj = new_project(key="AGT", grants={m["id"]: "member"})
    worker = make_agent_token(client, admin["headers"], "worker")
    r = create_ticket(client, worker["headers"], proj["id"])
    assert r.status_code == 201, r.text
    t = assert_ticket(r.json())

    # control: a member's patch of another field is 200
    r = _patch(client, m["headers"], t["id"], {"title": "By member"})
    assert r.status_code == 200, r.text

    verifier = make_agent_token(client, admin["headers"], "verifier")
    runner = make_agent_token(client, admin["headers"], "runner")
    for agent in (worker, verifier, runner):
        r = _patch(client, agent["headers"], t["id"], {"title": "x"})
        expect_error(r, 403, "forbidden")

    r = client.get("/api/v1/tickets/{}".format(t["id"]), headers=m["headers"])
    assert assert_get_ticket(r.json())["title"] == "By member"
    events = events_of(client, m["headers"], t["id"])
    assert len(events) == 2
    for e in events:
        assert e["created_by"] in (worker["ref"], m["ref"]), e["created_by"]
        if e["kind"] == "updated":
            assert e["created_by"] == m["ref"]


# --- AC-28: dependencies and parents -----------------------------------------


def _dep_setup(client, new_user, new_project):
    m = new_user(role="member")
    proj = new_project(key="DEP", grants={m["id"]: "member"})
    other = new_project(key="OTH", grants={m["id"]: "member"})
    t1 = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    t2 = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    t3 = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    t4 = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    t5 = assert_ticket(create_ticket(client, m["headers"], other["id"]).json())
    return m, proj, other, t1, t2, t3, t4, t5


def test_ac_28_other_project_is_422(client, new_user, new_project):
    m, proj, other, t1, t2, t3, t4, t5 = _dep_setup(client, new_user,
                                                    new_project)
    r = client.post("/api/v1/projects/{}/tickets".format(proj["id"]),
                    headers=m["headers"],
                    json={"title": "t", "acceptance_criteria": "c",
                          "depends_on": [t5["id"]]})
    b = expect_error(r, 422, "validation_failed")
    assert any(x == "depends_on" or x.startswith("depends_on.")
               for x in named_fields(b))

    r = client.post("/api/v1/projects/{}/tickets".format(proj["id"]),
                    headers=m["headers"],
                    json={"title": "t", "acceptance_criteria": "c",
                          "parent_id": t5["ref"]})
    b = expect_error(r, 422, "validation_failed")
    assert any(x == "parent_id" or x.startswith("parent_id.")
               for x in named_fields(b))

    # control: a dependency in the same project is accepted
    r = client.post("/api/v1/projects/{}/tickets".format(proj["id"]),
                    headers=m["headers"],
                    json={"title": "ok", "acceptance_criteria": "c",
                          "depends_on": [t1["ref"]]})
    assert r.status_code == 201, r.text


def test_ac_28_cycle_depends_on(client, new_user, new_project):
    m, proj, other, t1, t2, t3, t4, t5 = _dep_setup(client, new_user,
                                                    new_project)
    # t2 depends on t1; a PATCH that makes t1 depend on t2 closes the cycle
    r = _patch(client, m["headers"], t2["id"], {"depends_on": [t1["id"]]})
    assert r.status_code == 200, r.text

    r = _patch(client, m["headers"], t1["id"], {"depends_on": [t2["id"]]})
    expect_error(r, 409, "dependency_cycle")

    # control: a dependency that does not close a cycle is accepted
    r = _patch(client, m["headers"], t3["id"], {"depends_on": [t1["id"]]})
    assert r.status_code == 200, r.text

    # the 409 changed nothing
    r = client.get("/api/v1/tickets/{}".format(t1["id"]), headers=m["headers"])
    assert assert_get_ticket(r.json())["depends_on"] == []


def test_ac_28_cycle_parent(client, new_user, new_project):
    m, proj, other, t1, t2, t3, t4, t5 = _dep_setup(client, new_user,
                                                    new_project)
    # t2 is a child of t1; a PATCH that makes t1 a child of t2 closes the cycle
    r = _patch(client, m["headers"], t2["id"], {"parent_id": t1["id"]})
    assert r.status_code == 200, r.text

    r = _patch(client, m["headers"], t1["id"], {"parent_id": t2["id"]})
    expect_error(r, 409, "dependency_cycle")

    # control: a parent that does not close a cycle is accepted
    r = _patch(client, m["headers"], t4["id"], {"parent_id": t1["id"]})
    assert r.status_code == 200, r.text

    # the 409 changed nothing
    r = client.get("/api/v1/tickets/{}".format(t1["id"]), headers=m["headers"])
    assert assert_get_ticket(r.json())["parent_id"] is None


def test_ac_28_cycle_at_create(client, new_user, new_project):
    m, proj, other, t1, t2, t3, t4, t5 = _dep_setup(client, new_user,
                                                    new_project)
    # t3 depends on t2, which depends on t1: t1 depending on t3 would close it
    r = _patch(client, m["headers"], t2["id"], {"depends_on": [t1["id"]]})
    assert r.status_code == 200, r.text
    r = _patch(client, m["headers"], t3["id"], {"depends_on": [t2["id"]]})
    assert r.status_code == 200, r.text

    r = client.post("/api/v1/projects/{}/tickets".format(proj["id"]),
                    headers=m["headers"],
                    json={"title": "t", "acceptance_criteria": "c",
                          "depends_on": [t3["ref"]]})
    assert r.status_code == 201, r.text
    t6 = assert_ticket(r.json())
    r = _patch(client, m["headers"], t1["id"], {"depends_on": [t6["id"]]})
    expect_error(r, 409, "dependency_cycle")


def test_ac_28_cycle_with_ref_names(client, new_user, new_project):
    m, proj, other, t1, t2, t3, t4, t5 = _dep_setup(client, new_user,
                                                    new_project)
    r = _patch(client, m["headers"], t2["id"],
               {"depends_on": [t1["ref"]]})
    assert r.status_code == 200, r.text
    r = _patch(client, m["headers"], t1["id"],
               {"depends_on": [t2["ref"]]})
    expect_error(r, 409, "dependency_cycle")


def test_ac_28_self_and_unknown(client, new_user, new_project):
    m, proj, other, t1, t2, t3, t4, t5 = _dep_setup(client, new_user,
                                                    new_project)
    a = t1
    # a ticket depending on itself: 409, details null
    b = expect_error(_patch(client, m["headers"], a["id"],
                            {"depends_on": [a["id"]]}),
                     409, "dependency_cycle")
    assert b["error"]["details"] is None
    # a ticket that is its own parent: 409
    expect_error(_patch(client, m["headers"], a["id"],
                        {"parent_id": a["id"]}),
                 409, "dependency_cycle")
    # unknown references: 422 naming depends_on
    for bad in ("DEP-99", "0" * 26, t5["id"]):
        b = expect_error(_patch(client, m["headers"], a["id"],
                                {"depends_on": [bad]}),
                         422, "validation_failed")
        assert any(x == "depends_on" or x.startswith("depends_on.")
                   for x in named_fields(b))
    # an other-project parent: 422 naming parent_id
    b = expect_error(_patch(client, m["headers"], a["id"],
                            {"parent_id": t5["ref"]}),
                     422, "validation_failed")
    assert any(x == "parent_id" or x.startswith("parent_id.")
               for x in named_fields(b))

    # nothing stuck: depends_on [], parent_id null, exactly one event
    r = client.get("/api/v1/tickets/{}".format(a["id"]),
                   headers=m["headers"])
    t = assert_get_ticket(r.json())
    assert t["depends_on"] == []
    assert t["parent_id"] is None
    r = client.get("/api/v1/tickets/{}/events".format(a["id"]),
                   headers=m["headers"])
    assert r.status_code == 200, r.text
    assert [e["kind"] for e in r.json()["items"]] == ["created"]


# --- AC-29: list filters and paging -------------------------------------------


def _list_setup(client, new_user, new_project):
    m = new_user(role="member")
    proj = new_project(key="LST", grants={m["id"]: "member"})
    t1 = assert_ticket(create_ticket(client, m["headers"], proj["id"],
                                     title="a1", priority="urgent").json())
    t2 = assert_ticket(create_ticket(client, m["headers"], proj["id"],
                                     title="a2", priority="high",
                                     labels=["x"]).json())
    t3 = assert_ticket(create_ticket(client, m["headers"], proj["id"],
                                     title="a3", type="bug",
                                     labels=["y"]).json())
    t4 = assert_ticket(create_ticket(client, m["headers"], proj["id"],
                                     title="a4", priority="low").json())
    t5 = assert_ticket(create_ticket(client, m["headers"], proj["id"],
                                     title="a5").json())
    return m, proj, t1, t2, t3, t4, t5


def _list(client, headers, params):
    r = client.get("/api/v1/tickets?{}".format(params), headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _ids(items):
    return [i["id"] for i in items]


def test_ac_29_no_filter_sees_both_projects(client, new_user, new_project):
    m, proj, t1, t2, t3, t4, t5 = _list_setup(client, new_user, new_project)
    other = new_project(key="OTH", grants={m["id"]: "member"})
    t6 = assert_ticket(create_ticket(client, m["headers"], other["id"],
                                     title="b1").json())

    items = _list(client, m["headers"], "limit=200")["items"]
    assert sorted(_ids(items)) == sorted([t1["id"], t2["id"], t3["id"],
                                          t4["id"], t5["id"], t6["id"]])


def test_ac_29_project_id(client, new_user, new_project):
    m, proj, t1, t2, t3, t4, t5 = _list_setup(client, new_user, new_project)
    other = new_project(key="OTH", grants={m["id"]: "member"})
    t6 = assert_ticket(create_ticket(client, m["headers"], other["id"],
                                     title="b1").json())

    by_id = _list(client, m["headers"],
                  "project_id={}&limit=200".format(proj["id"]))["items"]
    assert sorted(_ids(by_id)) == sorted([t1["id"], t2["id"], t3["id"],
                                          t4["id"], t5["id"]])

    by_key = _list(client, m["headers"],
                   "project_id=LST&limit=200")["items"]
    assert sorted(_ids(by_key)) == sorted(_ids(by_id))

    # an agent sees both projects
    admin = new_user(role="admin")
    worker = make_agent_token(client, admin["headers"], "worker")
    items = _list(client, worker["headers"], "limit=200")["items"]
    assert sorted(_ids(items)) == sorted([t1["id"], t2["id"], t3["id"],
                                          t4["id"], t5["id"], t6["id"]])


def test_ac_29_status_one_and_several(client, new_user, new_project,
                                      new_ticket):
    m, proj, t1, t2, t3, t4, t5 = _list_setup(client, new_user, new_project)
    done = new_ticket(proj, status="done")

    items = _list(client, m["headers"], "status=done&limit=200")["items"]
    assert _ids(items) == [done["id"]]

    items = _list(client, m["headers"],
                  "status=open,done&limit=200")["items"]
    assert sorted(_ids(items)) == sorted([t1["id"], t2["id"], t3["id"],
                                          t4["id"], t5["id"], done["id"]])


def test_ac_29_priority(client, new_user, new_project):
    m, proj, t1, t2, t3, t4, t5 = _list_setup(client, new_user, new_project)
    items = _list(client, m["headers"], "priority=urgent&limit=200")["items"]
    assert _ids(items) == [t1["id"]]

    items = _list(client, m["headers"], "priority=low&limit=200")["items"]
    assert _ids(items) == [t4["id"]]


def test_ac_29_type(client, new_user, new_project):
    m, proj, t1, t2, t3, t4, t5 = _list_setup(client, new_user, new_project)
    items = _list(client, m["headers"], "type=bug&limit=200")["items"]
    assert _ids(items) == [t3["id"]]


def test_ac_29_label(client, new_user, new_project):
    m, proj, t1, t2, t3, t4, t5 = _list_setup(client, new_user, new_project)
    items = _list(client, m["headers"], "label=x&limit=200")["items"]
    assert _ids(items) == [t2["id"]]

    items = _list(client, m["headers"], "label=y&limit=200")["items"]
    assert _ids(items) == [t3["id"]]


def test_ac_29_parent_id(client, new_user, new_project):
    m, proj, t1, t2, t3, t4, t5 = _list_setup(client, new_user, new_project)
    r = _patch(client, m["headers"], t2["id"], {"parent_id": t1["id"]})
    assert r.status_code == 200, r.text
    r = _patch(client, m["headers"], t3["id"], {"parent_id": t1["ref"]})
    assert r.status_code == 200, r.text

    by_id = _list(client, m["headers"],
                  "parent_id={}&limit=200".format(t1["id"]))["items"]
    assert sorted(_ids(by_id)) == sorted([t2["id"], t3["id"]])

    by_ref = _list(client, m["headers"],
                   "parent_id=LST-001&limit=200")["items"]
    assert sorted(_ids(by_ref)) == sorted([t2["id"], t3["id"]])


def test_ac_29_ready(client, new_user, new_project, new_ticket):
    m, proj, t1, t2, t3, t4, t5 = _list_setup(client, new_user, new_project)
    r = _patch(client, m["headers"], t2["id"], {"depends_on": [t1["id"]]})
    assert r.status_code == 200, r.text

    # a done ticket is not ready (status is not open); a ticket that depends
    # only on it IS ready: open, and every dependency is done
    done = new_ticket(proj, status="done")
    dep = assert_ticket(create_ticket(client, m["headers"], proj["id"],
                                      title="depends on done",
                                      depends_on=[done["id"]]).json())

    items = _list(client, m["headers"], "ready=true&limit=200")["items"]
    assert sorted(_ids(items)) == sorted([t1["id"], t3["id"], t4["id"],
                                          t5["id"], dep["id"]])
    assert all(i["ready"] for i in items)
    assert done["id"] not in _ids(items)

    items = _list(client, m["headers"], "ready=false&limit=200")["items"]
    assert sorted(_ids(items)) == sorted([t2["id"], done["id"]])
    assert all(not i["ready"] for i in items)
    assert dep["id"] not in _ids(items)


def test_ac_29_visibility(client, new_user, new_project):
    m = new_user(role="member")
    none_user = new_user(role="none")
    proj = new_project(key="VIS", grants={m["id"]: "member",
                                          none_user["id"]: "none"})
    t1 = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    other = new_project(key="OTH", grants={m["id"]: "member"})
    t2 = assert_ticket(create_ticket(client, m["headers"], other["id"]).json())

    items = _list(client, none_user["headers"], "limit=200")["items"]
    assert items == []

    items = _list(client, m["headers"], "limit=200")["items"]
    assert sorted(_ids(items)) == sorted([t1["id"], t2["id"]])


def test_ac_29_filters_combine(client, new_user, new_project):
    m, proj, t1, t2, t3, t4, t5 = _list_setup(client, new_user, new_project)
    r = _patch(client, m["headers"], t3["id"], {"parent_id": t1["id"]})
    assert r.status_code == 200, r.text

    items = _list(client, m["headers"],
                  "project_id=LST&type=bug&parent_id=LST-001&limit=200"
                  )["items"]
    assert _ids(items) == [t3["id"]]

    # AND: no ticket matches type=bug and priority=urgent
    items = _list(client, m["headers"],
                  "type=bug&priority=urgent&limit=200")["items"]
    assert items == []


def test_ac_29_paging_limit_2(client, new_user, new_project):
    m, proj, t1, t2, t3, t4, t5 = _list_setup(client, new_user, new_project)
    seen = []
    cursor = None
    while True:
        params = "limit=2"
        if cursor is not None:
            params += "&cursor={}".format(cursor)
        page = _list(client, m["headers"], params)
        ids = [i["id"] for i in page["items"]]
        assert ids == sorted(ids, reverse=True)
        if page["next_cursor"] is not None:
            assert page["next_cursor"] == ids[-1]
        seen += ids
        if page["next_cursor"] is None:
            break
        cursor = page["next_cursor"]

    assert sorted(seen) == sorted([t1["id"], t2["id"], t3["id"], t4["id"],
                                   t5["id"]])


def test_ac_29_filter_and_who(client, new_user, new_project):
    m, proj, t1, t2, t3, t4, t5 = _list_setup(client, new_user, new_project)

    for params in ("status=open,bogus", "priority=asap", "ready=maybe",
                   "limit=0", "limit=201"):
        r = client.get("/api/v1/tickets?{}".format(params),
                       headers=m["headers"])
        expect_error(r, 422, "validation_failed")

    r = client.get("/api/v1/tickets", headers={})
    expect_error(r, 401, "unauthenticated")

    # control: the unfiltered list is 200
    r = client.get("/api/v1/tickets?limit=200", headers=m["headers"])
    assert r.status_code == 200, r.text


def test_ac_29_project_route_only_its_project(client, new_user, new_project):
    m = new_user(role="member")
    prj = new_project(key="PRJ", grants={m["id"]: "member"})
    oth = new_project(key="OTH", grants={m["id"]: "none"})
    owner = new_user(role="owner")
    prj_ids = [assert_ticket(create_ticket(client, m["headers"], prj["id"],
                                           title="p{}".format(i)).json())["id"]
               for i in range(3)]
    oth_ids = [assert_ticket(create_ticket(client, owner["headers"], oth["id"],
                                           title="o{}".format(i)).json())["id"]
               for i in range(3)]

    r = client.get("/api/v1/projects/{}/tickets?limit=200".format(prj["id"]),
                   headers=m["headers"])
    assert r.status_code == 200, r.text
    assert sorted(_ids(r.json()["items"])) == sorted(prj_ids)

    r = client.get("/api/v1/projects/PRJ/tickets?limit=200",
                   headers=m["headers"])
    assert r.status_code == 200, r.text
    assert sorted(_ids(r.json()["items"])) == sorted(prj_ids)

    r = client.get("/api/v1/projects/{}/tickets?limit=200".format(prj["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert sorted(_ids(r.json()["items"])) == sorted(prj_ids)

    # control: the owner sees the other project's tickets
    r = client.get("/api/v1/projects/{}/tickets?limit=200".format(oth["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert sorted(_ids(r.json()["items"])) == sorted(oth_ids)

    r = client.get("/api/v1/projects/{}/tickets?limit=200".format(oth["id"]),
                   headers=m["headers"])
    expect_error(r, 404, "not_found")

    r = client.get("/api/v1/projects/{}/tickets?status=open&limit=200".format(prj["id"]),
                   headers=m["headers"])
    assert r.status_code == 200, r.text
    assert sorted(_ids(r.json()["items"])) == sorted(prj_ids)

    r = client.get("/api/v1/projects/{}/tickets?ready=true&limit=200".format(prj["id"]),
                   headers=m["headers"])
    assert r.status_code == 200, r.text
    assert sorted(_ids(r.json()["items"])) == sorted(prj_ids)


def test_ac_29_assignee(client, new_user, new_project, new_agent):
    m, proj, t1, t2, t3, t4, t5 = _list_setup(client, new_user, new_project)
    worker = new_agent()
    r = _patch(client, m["headers"], t3["id"],
               {"assignee_agent_id": worker["id"]})
    assert r.status_code == 200, r.text

    items = _list(client, m["headers"],
                  "assignee_agent_id={}&limit=200".format(worker["id"]))["items"]
    assert [i["id"] for i in items] == [t3["id"]]
    assert all(i["assignee_agent_id"] == worker["id"] for i in items)
    # control: the other four tickets have no assignee
    assert sorted(_ids(items)) != sorted(_ids(
        _list(client, m["headers"], "limit=200")["items"]))


# --- AC-30: comments -----------------------------------------------------------

COMMENT_KEYS = ["id", "ticket_id", "body", "created_by", "created_at",
                "updated_by", "updated_at"]


def _comment(client, headers, ticket, body):
    return client.post("/api/v1/tickets/{}/comments".format(ticket["id"]),
                       headers=headers, json={"body": body})


def _comments_of(client, headers, ticket):
    r = client.get("/api/v1/tickets/{}/comments".format(ticket["id"]),
                   headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_ac_30_member_comment(client, new_user, new_project):
    clock.set_for_tests(FIXED)
    m = new_user(role="member")
    proj = new_project(key="PRJ", grants={m["id"]: "member"})
    t = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    updated_at = t["updated_at"]

    clock.set_for_tests(FIXED + timedelta(hours=1))
    r = _comment(client, m["headers"], t, "  hello  ")
    assert r.status_code == 201, r.text
    c = r.json()
    assert list(c.keys()) == COMMENT_KEYS
    assert c["body"] == "hello"
    assert c["ticket_id"] == t["id"]
    assert c["created_by"] == m["ref"]
    assert c["created_at"] == ts(FIXED + timedelta(hours=1))

    events = events_of(client, m["headers"], t["id"])
    assert len(events) == 2
    e = assert_event(events[1])
    assert e["kind"] == "commented"
    assert e["run_id"] is None
    assert e["detail"] == {"comment_id": c["id"]}
    assert e["created_by"] == m["ref"]

    r = client.get("/api/v1/tickets/{}".format(t["id"]), headers=m["headers"])
    assert assert_get_ticket(r.json())["updated_at"] == updated_at


def test_ac_30_agents_comment(client, new_user, new_project, new_agent):
    m = new_user(role="member")
    admin = new_user(role="admin")
    proj = new_project(key="PRJ", grants={m["id"]: "member"})
    t = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    worker = make_agent_token(client, admin["headers"], "worker")
    verifier = make_agent_token(client, admin["headers"], "verifier")

    for agent, text in ((worker, "w"), (verifier, "v")):
        r = _comment(client, agent["headers"], t, text)
        assert r.status_code == 201, r.text
        assert r.json()["created_by"] == agent["ref"]


def test_ac_30_viewer_and_none(client, new_user, new_project):
    m = new_user(role="member")
    viewer = new_user(role="viewer")
    none_user = new_user(role="none")
    proj = new_project(key="PRJ", grants={m["id"]: "member",
                                          viewer["id"]: "viewer",
                                          none_user["id"]: "none"})
    t = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    r = _comment(client, m["headers"], t, "first")
    assert r.status_code == 201, r.text
    before = _comments_of(client, viewer["headers"], t)["items"]

    r = _comment(client, viewer["headers"], t, "second")
    expect_error(r, 403, "forbidden")

    after = _comments_of(client, viewer["headers"], t)
    assert after["items"] == before

    # a none grant: GET and POST are both 404, against a truly missing ticket
    r = client.get("/api/v1/tickets/{}/comments".format(t["id"]),
                   headers=none_user["headers"])
    expect_error(r, 404, "not_found")
    r = _comment(client, none_user["headers"], t, "x")
    r404 = r
    expect_error(r404, 404, "not_found")
    missing = new_project(key="ZZZ")
    r_missing = client.post("/api/v1/tickets/{}/comments".format(missing["id"]),
                            headers=m["headers"], json={"body": "x"})
    expect_error(r_missing, 404, "not_found")
    assert r404.json() == r_missing.json()

    r = _comment(client, {}, t, "x")
    expect_error(r, 401, "unauthenticated")

    # control: the member comment is 201
    r = _comment(client, m["headers"], t, "third")
    assert r.status_code == 201, r.text


def test_ac_30_validation(client, new_user, new_project):
    m = new_user(role="member")
    proj = new_project(key="PRJ", grants={m["id"]: "member"})
    t = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())

    def invalid(body, fields):
        r = _comment(client, m["headers"], t, body) if isinstance(body, str) \
            else client.post("/api/v1/tickets/{}/comments".format(t["id"]),
                             headers=m["headers"], json=body)
        b = expect_error(r, 422, "validation_failed")
        for f in fields:
            assert any(x == f or x.startswith(f + ".")
                       for x in named_fields(b)), (f, named_fields(b))

    invalid("", ["body"])
    invalid("   ", ["body"])
    invalid("x" * 20001, ["body"])
    invalid({}, ["body"])
    invalid({"body": "ok", "author": "me"}, ["author"])

    # afterwards the ticket has no comment; control: the list answers 200
    assert _comments_of(client, m["headers"], t)["items"] == []


def test_ac_30_listing(client, new_user, new_project):
    m = new_user(role="member")
    proj = new_project(key="PRJ", grants={m["id"]: "member"})
    t = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())
    t2 = assert_ticket(create_ticket(client, m["headers"], proj["id"]).json())

    ids = []
    for i in range(3):
        r = _comment(client, m["headers"], t, "c{}".format(i))
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    r = _comment(client, m["headers"], t2, "other")
    assert r.status_code == 201, r.text

    page = _comments_of(client, m["headers"], t)
    got = [c["id"] for c in page["items"]]
    assert got == sorted(ids, reverse=True)
    assert len(page["items"]) == 3
    assert page["next_cursor"] is None

    page = client.get("/api/v1/tickets/{}/comments?limit=2".format(t["id"]),
                      headers=m["headers"])
    assert page.status_code == 200, page.text
    p1 = page.json()
    assert len(p1["items"]) == 2
    assert p1["next_cursor"] == p1["items"][-1]["id"]
    p2 = client.get("/api/v1/tickets/{}/comments?limit=2&cursor={}"
                    .format(t["id"], p1["next_cursor"]),
                    headers=m["headers"])
    p2 = p2.json()
    assert len(p2["items"]) == 1
    assert p2["next_cursor"] is None
    assert [c["id"] for c in p1["items"]] + [c["id"] for c in p2["items"]] \
        == sorted(ids, reverse=True)


def test_ac_30_project_status(client, new_user, new_project, new_ticket):
    m = new_user(role="member")
    archived = new_project(key="ARC", status="archived",
                           grants={m["id"]: "member"})
    # a ticket the store made before the project was archived
    ta = new_ticket(archived, status="open")
    r = create_ticket(client, m["headers"], archived["id"])
    body = expect_error(r, 409, "project_not_active")
    assert body["error"]["details"] == {"status": "archived"}

    # patch: 409; comment: 409
    r = _patch(client, m["headers"], ta["id"], {"title": "x"})
    body = expect_error(r, 409, "project_not_active")
    assert body["error"]["details"] == {"status": "archived"}
    r = _comment(client, m["headers"], ta, "x")
    body = expect_error(r, 409, "project_not_active")
    assert body["error"]["details"] == {"status": "archived"}

    # paused: patch and comment both allowed (4.7)
    paused = new_project(key="PSD", status="paused",
                         grants={m["id"]: "member"})
    tp = assert_ticket(create_ticket(client, m["headers"], paused["id"]).json())
    r = _patch(client, m["headers"], tp["id"], {"title": "Paused ok"})
    assert r.status_code == 200, r.text
    r = _comment(client, m["headers"], tp, "x")
    assert r.status_code == 201, r.text
