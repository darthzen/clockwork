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


def create_ticket(client, headers, project_id, **fields):
    body = {"title": "Do the thing", "acceptance_criteria": "it works"}
    body.update(fields)
    return client.post("/api/v1/projects/{}/tickets".format(project_id),
                       headers=headers, json=body)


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
    th = th.json()
    assert comment(client, o["headers"], th["id"], "in hid").status_code == 201
    tv = tv.json()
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


def test_ac_31_feed_project_filter(client, new_user, new_project, new_agent):
    o = new_user(role="owner")
    p1 = new_project(key="F1")
    p2 = new_project(key="F2")
    for i in range(2):
        r = create_ticket(client, o["headers"], p1["id"], title="t{}".format(i))
        assert r.status_code == 201, r.text
    r = create_ticket(client, o["headers"], p2["id"], title="other")
    assert r.status_code == 201, r.text

    by_id = feed(client, o["headers"], "project_id={}".format(p1["id"]))["items"]
    assert len(by_id) == 2
    assert all(e["project_id"] == p1["id"] for e in by_id)

    by_key = feed(client, o["headers"], "project_id=F1")["items"]
    assert [e["seq"] for e in by_key] == [e["seq"] for e in by_id]

    # an agent sees both projects
    worker = new_agent()
    items = feed(client, worker["headers"])["items"]
    assert {e["project_id"] for e in items} == {p1["id"], p2["id"]}
    assert len(items) == 3

    # control: O sees both projects
    assert len(feed(client, o["headers"])["items"]) == 3


def test_ac_31_global_none_sees_nothing(client, new_user, new_project):
    o = new_user(role="owner")
    none_user = new_user(role="none")
    proj = new_project(key="G1")
    r = create_ticket(client, o["headers"], proj["id"])
    assert r.status_code == 201, r.text

    # control: O sees the event
    assert len(feed(client, o["headers"])["items"]) == 1

    page = feed(client, none_user["headers"])
    assert page["items"] == []


def test_ac_31_feed_validation(client, new_user, new_project):
    o = new_user(role="owner")
    proj = new_project(key="V1")

    for params in ("after=abc", "after=-1", "limit=0", "limit=201"):
        r = client.get("/api/v1/events?{}".format(params), headers=o["headers"])
        expect_error(r, 422, "validation_failed")

    r = client.get("/api/v1/events", headers={})
    expect_error(r, 401, "unauthenticated")


def test_ac_31_ticket_events(client, new_user, new_project):
    o = new_user(role="owner")
    viewer = new_user(role="viewer")
    none_user = new_user(role="none")
    proj = new_project(key="T1", grants={viewer["id"]: "viewer",
                                         none_user["id"]: "none"})
    r = create_ticket(client, o["headers"], proj["id"])
    assert r.status_code == 201, r.text
    t = r.json()
    r = patch_ticket(client, o["headers"], t["id"], {"title": "Changed"})
    assert r.status_code == 200, r.text
    r = comment(client, o["headers"], t["id"], "a note")
    assert r.status_code == 201, r.text

    other = create_ticket(client, o["headers"], proj["id"], title="other")
    assert other.status_code == 201, other.text

    page = ticket_events(client, o["headers"], t["id"], "limit=2")
    assert len(page["items"]) == 2
    seqs = [e["seq"] for e in page["items"]]
    assert seqs == sorted(seqs, reverse=True)
    assert page["next_cursor"] == str(seqs[-1])
    assert all(e["ticket_id"] == t["id"] for e in page["items"])

    page2 = ticket_events(client, o["headers"], t["id"],
                          "limit=2&cursor={}".format(page["next_cursor"]))
    assert len(page2["items"]) == 1
    assert page2["items"][0]["seq"] < seqs[-1]
    assert page2["next_cursor"] is None
    all_seq = [e["seq"] for e in ticket_events(client, o["headers"], t["id"],
                                               "limit=200")["items"]]
    assert len(all_seq) == 3
    assert [e["kind"] for e in ticket_events(client, o["headers"], t["id"],
                                             "limit=200")["items"]] \
        == ["commented", "updated", "created"]

    # a project viewer may read
    page = ticket_events(client, viewer["headers"], t["id"])
    assert len(page["items"]) == 3

    # a none grant: 404, compared with a truly missing ticket
    other2 = new_project(key="T2")
    to_r = create_ticket(client, o["headers"], other2["id"])
    assert to_r.status_code == 201, to_r.text
    to = to_r.json()
    r = client.get("/api/v1/tickets/{}/events".format(t["id"]),
                   headers=none_user["headers"])
    r404 = expect_error(r, 404, "not_found")
    r_missing = client.get("/api/v1/tickets/{}/events".format(to["id"]),
                           headers=none_user["headers"])
    expect_error(r_missing, 404, "not_found")
    assert r404 == r_missing.json()
