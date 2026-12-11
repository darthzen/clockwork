"""WP-04: AC-14 to AC-18. Projects, grants and hidden projects (14.5)."""

from datetime import datetime, timezone

from clockwork import clock
from clockwork.present import ts

FIXED = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)

PROJECT_KEYS = ["id", "key", "name", "description", "status",
                "next_ticket_number", "default_requires_verdict",
                "default_min_tier", "default_max_attempts",
                "created_by", "created_at", "updated_by", "updated_at","record_only_types", "ai_review"]
PERMISSION_KEYS = ["project_id", "user_id", "role", "created_by",
                   "created_at", "updated_by", "updated_at"]


def expect_error(response, status, code):
    assert response.status_code == status
    body = response.json()
    assert body["error"]["code"] == code
    return body


def named_fields(body):
    return [f["field"] for f in body["error"]["details"]["fields"]]


def assert_project(obj):
    assert list(obj.keys()) == PROJECT_KEYS
    return obj


def assert_permission(obj):
    assert list(obj.keys()) == PERMISSION_KEYS
    return obj


def list_projects(client, headers, **params):
    return client.get("/api/v1/projects", headers=headers, params=params)


def grant(client, headers, project_id, user_id, role):
    return client.put("/api/v1/projects/{}/permissions/{}".format(project_id, user_id),
                      headers=headers, json={"role": role})


# --- AC-14: create -----------------------------------------------------------


def test_ac_14_create_defaults_and_owner_grant(client, new_user, new_project):
    clock.set_for_tests(FIXED)
    admin = new_user(role="admin")
    r = client.post("/api/v1/projects", headers=admin["headers"],
                    json={"key": "ALP", "name": "Alpha"})
    assert r.status_code == 201
    p = assert_project(r.json())
    assert p["key"] == "ALP"
    assert p["name"] == "Alpha"
    assert p["description"] == ""
    assert p["status"] == "active"
    assert p["next_ticket_number"] == 1
    assert p["default_requires_verdict"] is True
    assert p["default_min_tier"] == 2
    assert p["default_max_attempts"] == 5
    assert p["created_by"] == admin["ref"]
    assert p["created_at"] == ts(FIXED)
    assert p["updated_by"] == admin["ref"]
    assert p["updated_at"] == ts(FIXED)

    r = client.get("/api/v1/projects/{}/permissions".format(p["id"]), headers=admin["headers"])
    assert r.status_code == 200
    body = r.json()
    assert list(body.keys()) == ["items"]
    assert len(body["items"]) == 1
    perm = assert_permission(body["items"][0])
    assert perm["project_id"] == p["id"]
    assert perm["user_id"] == admin["id"]
    assert perm["role"] == "owner"
    assert perm["created_by"] == admin["ref"]

    other = new_user(role="member")
    r = grant(client, admin["headers"], p["id"], other["id"], "owner")
    assert r.status_code == 200
    assert assert_permission(r.json())["role"] == "owner"


def test_ac_14_create_optional_fields(client, new_user):
    admin = new_user(role="admin")
    body = {"key": "BRA", "name": "Bravo", "description": "Second project",
            "default_requires_verdict": False, "default_min_tier": 3,
            "default_max_attempts": 7}
    r = client.post("/api/v1/projects", headers=admin["headers"], json=body)
    assert r.status_code == 201
    p = assert_project(r.json())
    assert p["description"] == "Second project"
    assert p["default_requires_verdict"] is False
    assert p["default_min_tier"] == 3
    assert p["default_max_attempts"] == 7
    r = client.get("/api/v1/projects/{}".format(p["id"]), headers=admin["headers"])
    assert r.status_code == 200
    p = assert_project(r.json())
    assert p["description"] == "Second project"
    assert p["default_requires_verdict"] is False
    assert p["default_min_tier"] == 3
    assert p["default_max_attempts"] == 7


def test_ac_14_create_key_taken(client, new_user):
    first = new_user(role="admin")
    r = client.post("/api/v1/projects", headers=first["headers"],
                    json={"key": "CHI", "name": "Charlie"})
    assert r.status_code == 201
    p = assert_project(r.json())

    second = new_user(role="admin")
    body = expect_error(client.post("/api/v1/projects", headers=second["headers"],
                                    json={"key": "CHI", "name": "Other"}),
                        409, "key_taken")
    assert body["error"]["details"] is None

    owner = new_user(role="owner")
    r = list_projects(client, owner["headers"])
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["key"] == "CHI"
    assert items[0]["name"] == "Charlie"


def test_ac_14_create_who(client, new_user, new_project, new_agent):
    proj = new_project(key="DEL")
    member = new_user(role="member")
    body = expect_error(client.post("/api/v1/projects", headers=member["headers"],
                                    json={"key": "DEL2", "name": "Delta"}),
                        403, "forbidden")
    assert body["error"]["details"] is None
    viewer = new_user(role="viewer")
    expect_error(client.post("/api/v1/projects", headers=viewer["headers"],
                             json={"key": "DEL3", "name": "Delta"}),
                 403, "forbidden")
    agent = new_agent()
    expect_error(client.post("/api/v1/projects", headers=agent["headers"],
                             json={"key": "DEL4", "name": "Delta"}),
                 403, "forbidden")
    expect_error(client.post("/api/v1/projects",
                             json={"key": "DEL5", "name": "Delta"}),
                 401, "unauthenticated")


def test_ac_14_create_validation(client, new_user):
    admin = new_user(role="admin")

    def invalid(payload, fields):
        body = expect_error(client.post("/api/v1/projects", headers=admin["headers"],
                                        json=payload), 422, "validation_failed")
        assert set(named_fields(body)) == set(fields)

    invalid({"key": "alp", "name": "x"}, ["key"])
    invalid({"key": "A", "name": "x"}, ["key"])
    invalid({"key": "1AB", "name": "x"}, ["key"])
    invalid({"key": "ABCDEFGHIJK", "name": "x"}, ["key"])
    invalid({"key": "OK1"}, ["name"])
    invalid({"key": "OK2", "name": ""}, ["name"])
    invalid({"key": "OK3", "name": "x", "status": "active"}, ["status"])
    invalid({"key": "OK4", "name": "x", "default_min_tier": 0}, ["default_min_tier"])
    invalid({"key": "OK5", "name": "x", "default_min_tier": 5}, ["default_min_tier"])
    invalid({"key": "OK6", "name": "x", "default_max_attempts": 0}, ["default_max_attempts"])
    invalid({"key": "OK7", "name": "x", "default_max_attempts": 21}, ["default_max_attempts"])


# --- AC-15: a grant replaces the global role ---------------------------------


def test_ac_15_grant_upwards_allows(client, new_user, new_project):
    proj = new_project(key="ALP", grants={})
    viewer = new_user(role="viewer")
    owner = new_user(role="owner")
    grant(client, owner["headers"], proj["id"], viewer["id"], "admin")

    r = client.patch("/api/v1/projects/{}".format(proj["id"]), headers=viewer["headers"],
                     json={"name": "Renamed"})
    assert r.status_code == 200
    p = assert_project(r.json())
    assert p["name"] == "Renamed"
    assert p["updated_by"] == viewer["ref"]
    assert p["key"] == "ALP"
    r = client.get("/api/v1/projects/{}".format(proj["id"]), headers=owner["headers"])
    assert r.status_code == 200
    assert r.json()["name"] == "Renamed"
    r = client.get("/api/v1/projects/{}/permissions".format(proj["id"]), headers=viewer["headers"])
    assert r.status_code == 200


def test_ac_15_grant_downwards_forbids(client, new_user, new_project):
    proj = new_project(key="BRA")
    admin = new_user(role="admin")
    owner = new_user(role="owner")
    grant(client, owner["headers"], proj["id"], admin["id"], "viewer")

    r = client.get("/api/v1/projects/{}".format(proj["id"]), headers=admin["headers"])
    assert r.status_code == 200
    for method, url in [("PATCH", "/api/v1/projects/{}".format(proj["id"])),
                        ("DELETE", "/api/v1/projects/{}".format(proj["id"])),
                        ("GET", "/api/v1/projects/{}/permissions".format(proj["id"])),
                        ("PUT", "/api/v1/projects/{}/permissions/{}".format(proj["id"], admin["id"]))]:
        json = {"name": "X"} if method == "PATCH" else {"role": "viewer"} if method == "PUT" else None
        expect_error(client.request(method, url, headers=admin["headers"], json=json),
                     403, "forbidden")
    r = client.get("/api/v1/projects/{}".format(proj["id"]), headers=owner["headers"])
    assert r.status_code == 200
    assert r.json()["name"] == "BRA"
    assert r.json()["status"] == "active"


def test_ac_15_no_grant_global_role_applies(client, new_user, new_project):
    proj = new_project(key="CHI")
    member = new_user(role="member")
    r = client.get("/api/v1/projects/{}".format(proj["id"]), headers=member["headers"])
    assert r.status_code == 200
    expect_error(client.patch("/api/v1/projects/{}".format(proj["id"]),
                              headers=member["headers"], json={"name": "X"}),
                 403, "forbidden")
    admin = new_user(role="admin")
    r = client.patch("/api/v1/projects/{}".format(proj["id"]), headers=admin["headers"],
                     json={"name": "Changed"})
    assert r.status_code == 200
    assert r.json()["name"] == "Changed"


def test_ac_15_patch_body_rules(client, new_user, new_project):
    proj = new_project(key="DEL", grants={})
    owner = new_user(role="owner")
    body = {"name": "All six", "description": "d", "status": "paused",
            "default_requires_verdict": False, "default_min_tier": 4,
            "default_max_attempts": 3}
    r = client.patch("/api/v1/projects/{}".format(proj["id"]), headers=owner["headers"],
                     json=body)
    assert r.status_code == 200
    p = assert_project(r.json())
    assert p["name"] == "All six"
    assert p["description"] == "d"
    assert p["status"] == "paused"
    assert p["default_requires_verdict"] is False
    assert p["default_min_tier"] == 4
    assert p["default_max_attempts"] == 3

    body = expect_error(client.patch("/api/v1/projects/{}".format(proj["id"]),
                                     headers=owner["headers"], json={"key": "NEW"}),
                        422, "validation_failed")
    assert "key" in named_fields(body)
    for field in ["name", "description", "status", "default_requires_verdict",
                  "default_min_tier", "default_max_attempts"]:
        body = expect_error(client.patch("/api/v1/projects/{}".format(proj["id"]),
                                         headers=owner["headers"], json={field: None}),
                            422, "validation_failed")
        assert field in named_fields(body)
    body = expect_error(client.patch("/api/v1/projects/{}".format(proj["id"]),
                                     headers=owner["headers"], json={"status": "deleted"}),
                        422, "validation_failed")
    assert "status" in named_fields(body)
    expect_error(client.patch("/api/v1/projects/01H00000000000000000000000",
                              headers=owner["headers"], json={"name": "X"}),
                 404, "not_found")


def test_ac_15_agents_read_everything_write_nothing(client, new_user, new_agent, new_project):
    plain = new_project(key="ALP")
    with_grant = new_project(key="BRA", grants={})
    owner = new_user(role="owner")
    agent = new_agent()

    for pid in [plain["id"], with_grant["id"]]:
        r = client.get("/api/v1/projects/{}".format(pid), headers=agent["headers"])
        assert r.status_code == 200
        assert_project(r.json())
    r = list_projects(client, agent["headers"])
    assert r.status_code == 200
    keys = [p["key"] for p in r.json()["items"]]
    assert "ALP" in keys and "BRA" in keys
    for method, url in [("PATCH", "/api/v1/projects/{}".format(plain["id"])),
                        ("DELETE", "/api/v1/projects/{}".format(plain["id"])),
                        ("GET", "/api/v1/projects/{}/permissions".format(plain["id"])),
                        ("PUT", "/api/v1/projects/{}/permissions/{}".format(
                            plain["id"], owner["id"]))]:
        json = {"name": "X"} if method == "PATCH" else {"role": "owner"} if method == "PUT" else None
        expect_error(client.request(method, url, headers=agent["headers"], json=json),
                     403, "forbidden")


# --- AC-16: hidden projects ---------------------------------------------------


def test_ac_16_none_grant_hides_project(client, new_user, new_project):
    a = new_project(key="ALP", grants={})
    b = new_project(key="BRA")
    owner = new_user(role="owner")
    grant(client, owner["headers"], a["id"], owner["id"], "none")
    member = new_user(role="member")
    grant(client, owner["headers"], a["id"], member["id"], "none")

    r = client.get("/api/v1/projects/{}".format(a["id"]), headers=owner["headers"])
    assert r.status_code == 200
    control = r.json()

    body = expect_error(client.get("/api/v1/projects/{}".format(a["id"]),
                                   headers=member["headers"]), 404, "not_found")
    assert body == client.get("/api/v1/projects/01H00000000000000000000000",
                              headers=member["headers"]).json()
    for method, url in [("PATCH", "/api/v1/projects/{}".format(a["id"])),
                        ("DELETE", "/api/v1/projects/{}".format(a["id"])),
                        ("GET", "/api/v1/projects/{}/permissions".format(a["id"])),
                        ("PUT", "/api/v1/projects/{}/permissions/{}".format(
                            a["id"], member["id"]))]:
        json = {"name": "X"} if method == "PATCH" else {"role": "none"} if method == "PUT" else None
        expect_error(client.request(method, url, headers=member["headers"], json=json),
                     404, "not_found")
    r = list_projects(client, member["headers"])
    assert r.status_code == 200
    keys = [p["key"] for p in r.json()["items"]]
    assert "BRA" in keys and "ALP" not in keys


def test_ac_16_global_owner_never_hidden(client, new_user, new_project):
    a = new_project(key="ALP", grants={})
    owner = new_user(role="owner")
    grant(client, owner["headers"], a["id"], owner["id"], "none")

    r = client.get("/api/v1/projects/{}".format(a["id"]), headers=owner["headers"])
    assert r.status_code == 200
    assert_project(r.json())
    r = list_projects(client, owner["headers"])
    assert r.status_code == 200
    keys = [p["key"] for p in r.json()["items"]]
    assert "ALP" in keys
    r = client.patch("/api/v1/projects/{}".format(a["id"]), headers=owner["headers"],
                     json={"name": "Still here"})
    assert r.status_code == 200
    assert r.json()["name"] == "Still here"


def test_ac_16_global_none_role(client, new_user, new_project):
    a = new_project(key="BRA", grants={})
    owner = new_user(role="owner")
    nobody = new_user(role="none")

    r = client.get("/api/v1/projects/{}".format(a["id"]), headers=owner["headers"])
    assert r.status_code == 200
    expect_error(client.get("/api/v1/projects/{}".format(a["id"]),
                            headers=nobody["headers"]), 404, "not_found")
    r = list_projects(client, nobody["headers"])
    assert r.status_code == 200
    assert r.json() == {"items": [], "next_cursor": None}
    r = list_projects(client, owner["headers"])
    assert [p["key"] for p in r.json()["items"]] == ["BRA"]

    grant(client, owner["headers"], a["id"], nobody["id"], "viewer")
    r = client.get("/api/v1/projects/{}".format(a["id"]), headers=nobody["headers"])
    assert r.status_code == 200
    r = list_projects(client, nobody["headers"])
    assert [p["key"] for p in r.json()["items"]] == ["BRA"]


def test_ac_16_paging_with_hidden_project(client, new_user, new_project):
    a = new_project(key="ALP", grants={})
    b = new_project(key="BRA")
    c = new_project(key="CHI")
    d = new_project(key="DEL")
    owner = new_user(role="owner")
    grant(client, owner["headers"], a["id"], owner["id"], "none")
    member = new_user(role="member")
    grant(client, owner["headers"], a["id"], member["id"], "none")

    r = list_projects(client, member["headers"], limit=2)
    assert r.status_code == 200
    page1 = r.json()
    assert len(page1["items"]) == 2
    ids1 = [p["id"] for p in page1["items"]]
    assert ids1 == sorted(ids1, reverse=True)
    assert page1["next_cursor"] == ids1[-1]

    r = list_projects(client, member["headers"], limit=2, cursor=page1["next_cursor"])
    assert r.status_code == 200
    page2 = r.json()
    assert len(page2["items"]) == 1
    assert page2["next_cursor"] is None
    all_ids = ids1 + [p["id"] for p in page2["items"]]
    assert a["id"] not in all_ids
    assert len(all_ids) == len(set(all_ids))
    assert set(all_ids) == {b["id"], c["id"], d["id"]}

    r = list_projects(client, owner["headers"])
    assert r.status_code == 200
    assert len(r.json()["items"]) == 4


def test_ac_16_status_filter_and_bad_params(client, new_user, new_project):
    archived = new_project(key="ALP", status="archived", grants={})
    p1 = new_project(key="BRA")
    p2 = new_project(key="CHI")
    owner = new_user(role="owner")
    member = new_user(role="member")
    grant(client, owner["headers"], archived["id"], member["id"], "none")

    r = list_projects(client, owner["headers"], status="archived")
    assert r.status_code == 200
    # A global owner sees every project, grants do not lower one (11.3):
    # the owner's archived list contains ALP, unlike the member's below.
    assert [p["key"] for p in r.json()["items"]] == ["ALP"]
    r = list_projects(client, owner["headers"], status="active")
    assert r.status_code == 200
    assert {p["key"] for p in r.json()["items"]} == {"BRA", "CHI"}
    r = list_projects(client, owner["headers"])
    assert r.status_code == 200
    assert {p["key"] for p in r.json()["items"]} == {"ALP", "BRA", "CHI"}

    r = list_projects(client, member["headers"], status="archived")
    assert r.status_code == 200
    assert [p["key"] for p in r.json()["items"]] == []
    r = list_projects(client, member["headers"], status="active")
    assert r.status_code == 200
    assert {p["key"] for p in r.json()["items"]} == {"BRA", "CHI"}
    r = list_projects(client, member["headers"])
    assert r.status_code == 200
    assert {p["key"] for p in r.json()["items"]} == {"BRA", "CHI"}

    for params in [{"status": "bogus"}, {"limit": 0}, {"limit": 201}]:
        r = list_projects(client, owner["headers"], **params)
        assert r.status_code == 422, params
        assert r.json()["error"]["code"] == "validation_failed"


# --- AC-17: grant limits ------------------------------------------------------


def _perms(client, headers, project_id):
    r = client.get("/api/v1/projects/{}/permissions".format(project_id), headers=headers)
    assert r.status_code == 200
    return r.json()["items"]


def test_ac_17_admin_grant_limits(client, new_user, new_project):
    proj = new_project(key="ALP", grants={})
    o = new_user(role="member")
    a = new_user(role="member")
    t = new_user(role="member")
    owner = new_user(role="owner")
    for uid, role in [(o["id"], "owner"), (a["id"], "admin")]:
        grant(client, owner["headers"], proj["id"], uid, role)

    body = expect_error(grant(client, a["headers"], proj["id"], t["id"], "owner"),
                        403, "forbidden")
    assert [p["user_id"] for p in _perms(client, o["headers"], proj["id"])] == \
        [o["id"], a["id"]]
    r = grant(client, a["headers"], proj["id"], t["id"], "admin")
    assert r.status_code == 200
    perm = assert_permission(r.json())
    assert perm["role"] == "admin"
    assert perm["created_by"] == a["ref"]
    r = grant(client, a["headers"], proj["id"], t["id"], "member")
    assert r.status_code == 200
    rows = [p for p in _perms(client, o["headers"], proj["id"]) if p["user_id"] == t["id"]]
    assert len(rows) == 1
    assert rows[0]["role"] == "member"


def test_ac_17_admin_cannot_touch_higher_grant(client, new_user, new_project):
    proj = new_project(key="BRA", grants={})
    o = new_user(role="member")
    a = new_user(role="member")
    owner = new_user(role="owner")
    for uid, role in [(o["id"], "owner"), (a["id"], "admin")]:
        grant(client, owner["headers"], proj["id"], uid, role)

    expect_error(grant(client, a["headers"], proj["id"], o["id"], "member"),
                 403, "forbidden")
    expect_error(client.delete("/api/v1/projects/{}/permissions/{}".format(
        proj["id"], o["id"]), headers=a["headers"]), 403, "forbidden")
    rows = [p for p in _perms(client, o["headers"], proj["id"]) if p["user_id"] == o["id"]]
    assert len(rows) == 1
    assert rows[0]["role"] == "owner"


def test_ac_17_effective_role_bounded_by_grant(client, new_user, new_project):
    proj = new_project(key="CHI", grants={})
    o = new_user(role="member")
    owner = new_user(role="owner")
    grant(client, owner["headers"], proj["id"], o["id"], "owner")
    gadmin = new_user(role="admin")

    expect_error(grant(client, gadmin["headers"], proj["id"], o["id"], "owner"),
                 403, "forbidden")
    expect_error(grant(client, gadmin["headers"], proj["id"], o["id"], "member"),
                 403, "forbidden")
    t = new_user(role="member")
    r = grant(client, o["headers"], proj["id"], t["id"], "owner")
    assert r.status_code == 200
    assert assert_permission(r.json())["role"] == "owner"


def test_ac_17_unknown_user_and_bad_role(client, new_user, new_project):
    proj = new_project(key="DEL", grants={})
    o = new_user(role="member")
    owner = new_user(role="owner")
    grant(client, owner["headers"], proj["id"], o["id"], "owner")
    t = new_user(role="member")

    expect_error(grant(client, o["headers"], proj["id"], "01H00000000000000000000000", "member"),
                 404, "not_found")
    body = expect_error(grant(client, o["headers"], proj["id"], t["id"], "boss"),
                        422, "validation_failed")
    assert "role" in named_fields(body)
    body = expect_error(client.put("/api/v1/projects/{}/permissions/{}".format(
        proj["id"], t["id"]), headers=o["headers"], json={}), 422, "validation_failed")
    assert "role" in named_fields(body)


def test_ac_17_delete_grant(client, new_user, new_project):
    proj = new_project(key="ALP", grants={})
    o = new_user(role="member")
    owner = new_user(role="owner")
    grant(client, owner["headers"], proj["id"], o["id"], "owner")
    v = new_user(role="viewer")
    grant(client, o["headers"], proj["id"], v["id"], "admin")

    r = client.patch("/api/v1/projects/{}".format(proj["id"]), headers=v["headers"],
                     json={"name": "By V"})
    assert r.status_code == 200

    r = client.delete("/api/v1/projects/{}/permissions/{}".format(proj["id"], v["id"]),
                      headers=o["headers"])
    assert r.status_code == 200
    assert r.json() == {"deleted": True}
    rows = [p for p in _perms(client, o["headers"], proj["id"]) if p["user_id"] == v["id"]]
    assert rows == []
    expect_error(client.patch("/api/v1/projects/{}".format(proj["id"]),
                              headers=v["headers"], json={"name": "Nope"}),
                 403, "forbidden")
    r = client.get("/api/v1/projects/{}".format(proj["id"]), headers=v["headers"])
    assert r.status_code == 200
    expect_error(client.delete("/api/v1/projects/{}/permissions/{}".format(
        proj["id"], v["id"]), headers=o["headers"]), 404, "not_found")


def test_ac_17_list_order_and_none_takes_effect(client, new_user, new_project):
    proj = new_project(key="BRA", grants={})
    owner = new_user(role="owner")
    users = [new_user(role="member") for _ in range(3)]
    for u in users:
        grant(client, owner["headers"], proj["id"], u["id"], "member")

    rows = _perms(client, owner["headers"], proj["id"])
    ids = [p["user_id"] for p in rows]
    assert ids == sorted(ids)
    assert len(rows) == 3

    t = users[0]
    r = client.get("/api/v1/projects/{}".format(proj["id"]), headers=t["headers"])
    assert r.status_code == 200
    grant(client, owner["headers"], proj["id"], t["id"], "none")
    expect_error(client.get("/api/v1/projects/{}".format(proj["id"]),
                            headers=t["headers"]), 404, "not_found")


# --- AC-18: archive and restore -----------------------------------------------


def test_ac_18_delete_archives_keeps_row(client, new_user, new_project):
    proj = new_project(key="ALP", grants={})
    owner = new_user(role="owner")
    admin = new_user(role="member")
    grant(client, owner["headers"], proj["id"], admin["id"], "admin")

    r = client.delete("/api/v1/projects/{}".format(proj["id"]), headers=admin["headers"])
    assert r.status_code == 200
    p = assert_project(r.json())
    assert p["status"] == "archived"
    assert p["id"] == proj["id"]

    r = client.get("/api/v1/projects/{}".format(proj["id"]), headers=owner["headers"])
    assert r.status_code == 200
    assert assert_project(r.json())["status"] == "archived"
    r = list_projects(client, owner["headers"], status="archived")
    assert [p["key"] for p in r.json()["items"]] == ["ALP"]
    r = list_projects(client, owner["headers"], status="active")
    assert [p["key"] for p in r.json()["items"]] == []
    r = client.get("/api/v1/projects/{}/permissions".format(proj["id"]),
                   headers=owner["headers"])
    assert r.status_code == 200
    assert len(r.json()["items"]) >= 1
    r = client.delete("/api/v1/projects/{}".format(proj["id"]), headers=admin["headers"])
    assert r.status_code == 200
    assert assert_project(r.json())["status"] == "archived"


def test_ac_18_patch_restores(client, new_user, new_project):
    proj = new_project(key="BRA", grants={})
    owner = new_user(role="owner")
    r = client.delete("/api/v1/projects/{}".format(proj["id"]), headers=owner["headers"])
    assert r.status_code == 200
    p = assert_project(r.json())
    key, number = p["key"], p["next_ticket_number"]

    r = client.patch("/api/v1/projects/{}".format(proj["id"]), headers=owner["headers"],
                     json={"status": "active"})
    assert r.status_code == 200
    p = assert_project(r.json())
    assert p["status"] == "active"
    assert p["key"] == key
    assert p["next_ticket_number"] == number
    r = list_projects(client, owner["headers"], status="active")
    assert [p["key"] for p in r.json()["items"]] == ["BRA"]

    r = client.patch("/api/v1/projects/{}".format(proj["id"]), headers=owner["headers"],
                     json={"status": "paused"})
    assert r.status_code == 200
    p = assert_project(r.json())
    assert p["status"] == "paused"
    assert p["key"] == key
    assert p["next_ticket_number"] == number


# --- AC-15/16: the project path parameter accepts the project key --------------


def test_ac_15_project_key_in_path(client, new_user, new_project):
    proj = new_project(key="ALP", grants={})
    owner = new_user(role="owner")
    grant(client, owner["headers"], proj["id"], owner["id"], "member")
    m = new_user(role="member")

    r = client.get("/api/v1/projects/ALP", headers=owner["headers"])
    assert r.status_code == 200
    assert r.json()["id"] == proj["id"]
    r = client.patch("/api/v1/projects/ALP", headers=owner["headers"],
                     json={"name": "By key"})
    assert r.status_code == 200
    r = client.get("/api/v1/projects/{}".format(proj["id"]), headers=owner["headers"])
    assert r.status_code == 200
    assert r.json()["name"] == "By key"
    r = client.put("/api/v1/projects/ALP/permissions/{}".format(m["id"]),
                   headers=owner["headers"], json={"role": "member"})
    assert r.status_code == 200
    assert r.json()["project_id"] == proj["id"]
    r = client.get("/api/v1/projects/ALP/permissions", headers=owner["headers"])
    assert r.status_code == 200
    rows = [p for p in r.json()["items"] if p["user_id"] == m["id"]]
    assert len(rows) == 1
    assert rows[0]["role"] == "member"
    r = client.delete("/api/v1/projects/ALP/permissions/{}".format(m["id"]),
                      headers=owner["headers"])
    assert r.status_code == 200
    assert r.json() == {"deleted": True}
    r = client.delete("/api/v1/projects/ALP", headers=owner["headers"])
    assert r.status_code == 200
    assert r.json()["status"] == "archived"
    r = client.get("/api/v1/projects/{}".format(proj["id"]), headers=owner["headers"])
    assert r.status_code == 200
    assert r.json()["status"] == "archived"


def test_ac_16_project_key_hidden_equals_unknown(client, new_user, new_project):
    a = new_project(key="ALP", grants={})
    b = new_project(key="BRA")
    owner = new_user(role="owner")
    grant(client, owner["headers"], a["id"], owner["id"], "none")
    m = new_user(role="member")
    grant(client, owner["headers"], a["id"], m["id"], "none")

    r = client.get("/api/v1/projects/ALP", headers=owner["headers"])
    assert r.status_code == 200
    body = expect_error(client.get("/api/v1/projects/ALP", headers=m["headers"]),
                        404, "not_found")
    assert body == client.get("/api/v1/projects/ZZZ", headers=m["headers"]).json()
    assert body == client.get("/api/v1/projects/01H00000000000000000000000",
                              headers=m["headers"]).json()
    expect_error(client.patch("/api/v1/projects/ALP", headers=m["headers"],
                              json={"name": "X"}), 404, "not_found")
    r = client.get("/api/v1/projects/BRA", headers=m["headers"])
    assert r.status_code == 200
    expect_error(client.patch("/api/v1/projects/BRA", headers=m["headers"],
                              json={"name": "X"}), 403, "forbidden")
