"""WP-06: AC-31. The event feed and ticket events (14.6)."""

from datetime import datetime, timezone

from clockwork import clock

FIXED_DT = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)
FIXED = "2026-11-30T12:00:00.000Z"

EVENT_KEYS = ["seq", "project_id", "ticket_id", "run_id", "kind", "detail",
              "created_by", "created_at", "updated_by", "updated_at",
              "ticket_ref"]


def expect_error(response, status, code):
    assert response.status_code == status
    body = response.json()
    assert body["error"]["code"] == code
    return body


def assert_event(obj):
    assert list(obj.keys()) == EVENT_KEYS
    return obj


def create_ticket(client, headers, project_id):
    return client.post("/api/v1/projects/{}/tickets".format(project_id),
                       headers=headers,
                       json={"title": "Do the thing",
                             "acceptance_criteria": "it works"})


def patch_ticket(client, headers, ticket_id, body):
    return client.patch("/api/v1/tickets/{}".format(ticket_id),
                        headers=headers, json=body)


def comment(client, headers, ticket_id, body):
    return client.post("/api/v1/tickets/{}/comments".format(ticket_id),
                       headers=headers, json={"body": body})


def feed(client, headers, params=""):
    r = client.get("/api/v1/events" + ("?" + params if params else ""),
                   headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def ticket_events(client, headers, ticket_id, params=""):
    r = client.get("/api/v1/tickets/{}/events"
                   .format(ticket_id) + ("?" + params if params else ""),
                   headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_ac_31_feed_ascending(client, new_user, new_project):
    o = new_user(role="owner")
    proj = new_project(key="EV1")
    for i in range(3):
        r = create_ticket(client, o["headers"], proj["id"], title="t{}".format(i))
        assert r.status_code == 201, r.text

    page = feed(client, o["headers"])
    assert len(page["items"]) == 3
    for e in page["items"]:
        assert_event(e)
    seqs = [e["seq"] for e in page["items"]]
    assert seqs == sorted(seqs)
    assert len(set(seqs)) == 3
    assert all(e["kind"] == "created" for e in page["items"])
    assert isinstance(page["next_after"], int)
    assert page["next_after"] == seqs[-1]

    page = feed(client, o["headers"], "after={}".format(seqs[0]))
    assert [e["seq"] for e in page["items"]] == seqs[1:]

    page = feed(client, o["headers"], "after={}".format(seqs[-1]))
    assert page["items"] == []
    assert page["next_after"] == seqs[-1]


def test_ac_31_feed_limit_1_walks_every_event_once(client, new_user,
                                                   new_project):
    o = new_user(role="owner")
    proj = new_project(key="EV2")
    for i in range(4):
        r = create_ticket(client, o["headers"], proj["id"], title="t{}".format(i))
        assert r.status_code == 201, r.text

    seen = []
    after = 0
    for _ in range(10):
        page = feed(client, o["headers"], "after={}&limit=1".format(after))
        assert len(page["items"]) <= 1
        if not page["items"]:
            assert page["next_after"] == after
            break
        e = assert_event(page["items"][0])
        assert page["next_after"] == e["seq"]
        seen.append(e["seq"])
        after = e["seq"]
    assert len(seen) == 4
    assert seen == sorted(seen)
    assert len(set(seen)) == 4


def test_ac_31_feed_after_latest(client, new_user, new_project):
    o = new_user(role="owner")
    proj = new_project(key="EV3")
    for i in range(3):
        r = create_ticket(client, o["headers"], proj["id"], title="t{}".format(i))
        assert r.status_code == 201, r.text

    page = feed(client, o["headers"], "after=latest")
    assert page["items"] == []
    all_seqs = [e["seq"] for e in feed(client, o["headers"])["items"]]
    assert page["next_after"] == all_seqs[-1]

    r = create_ticket(client, o["headers"], proj["id"], title="t4")
    assert r.status_code == 201, r.text
    page = feed(client, o["headers"], "after={}".format(page["next_after"]))
    assert len(page["items"]) == 1
    e = assert_event(page["items"][0])
    assert e["kind"] == "created"
    assert e["project_id"] == proj["id"]


def test_ac_31_every_action_leaves_exactly_one_event(client, new_user,
                                                     new_project):
    clock.set_for_tests(FIXED_DT)
    o = new_user(role="owner")
    proj = new_project(key="EV4")
    r = create_ticket(client, o["headers"], proj["id"])
    assert r.status_code == 201, r.text
    t = r.json()

    r = patch_ticket(client, o["headers"], t["id"], {"title": "Changed"})
    assert r.status_code == 200, r.text
    r = comment(client, o["headers"], t["id"], "a note")
    assert r.status_code == 201, r.text
    # the same title again changes nothing: no new event
    r = patch_ticket(client, o["headers"], t["id"], {"title": "Changed"})
    assert r.status_code == 200, r.text

    page = feed(client, o["headers"], "project_id={}".format(proj["id"]))
    items = page["items"]
    assert [e["kind"] for e in items] == ["created", "updated", "commented"]
    for e in items:
        e = assert_event(e)
        assert e["run_id"] is None
        assert e["ticket_ref"] == t["ref"]
        assert e["project_id"] == proj["id"]
        assert e["ticket_id"] == t["id"]
        assert e["created_by"] == o["ref"]
        assert e["created_at"] == FIXED


def test_ac_31_hidden_project(client, new_user, new_project):
    o = new_user(role="owner")
    u = new_user(role="viewer")
    hid = new_project(key="HID", grants={u["id"]: "none"})
    vis = new_project(key="VIS", grants={u["id"]: "viewer"})
    th = create_ticket(client, o["headers"], hid["id"])
    assert th.status_code == 201, th.text
    tv = create_ticket(client, o["headers"], vis["id"])
    assert tv.status_code == 201, tv.text
    assert comment(client, o["headers"], th["id"], "in hid").status_code == 201
    assert comment(client, o["headers"], tv["id"], "in vis").status_code == 201

    # control: O's feed holds events of both projects
    items = feed(client, o["headers"])["items"]
    assert {e["project_id"] for e in items} == {hid["id"], vis["id"]}
    assert len(items) == 4

    items = feed(client, u["headers"])["items"]
    assert len(items) >= 1
    for e in items:
        assert e["project_id"] == vis["id"]
        assert e["ticket_id"] != th["id"]

    page = feed(client, u["headers"], "project_id={}".format(hid["id"]))
    assert page["items"] == []
