"""WP-03: AC-07 to AC-13. Users, login and tokens (14.4)."""

import os
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from clockwork import clock
from clockwork.present import ts

FIXED = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)

USER_KEYS = ["id", "email", "display_name", "role", "is_active",
             "created_by", "created_at", "updated_by", "updated_at"]
TOKEN_KEYS = ["id", "kind", "principal", "name", "expires_at", "last_used_at",
              "revoked_at", "created_by", "created_at", "updated_by", "updated_at"]
TOKEN_PATTERN = re.compile(r"^cwk_[A-Za-z0-9_-]{43}$")


def no_secrets(response):
    """AC-10: no response carries a hash column name."""
    assert "token_hash" not in response.text
    assert "password_hash" not in response.text


def expect_error(response, status, code):
    assert response.status_code == status
    body = response.json()
    no_secrets(response)
    assert body["error"]["code"] == code
    return body


def login(client, email, password):
    return client.post("/api/v1/auth/login",
                       json={"email": email, "password": password})


def _bootstrap_env(monkeypatch, database_url, email, password):
    monkeypatch.setenv("CLOCKWORK_DATABASE_URL", database_url)
    monkeypatch.setenv("CLOCKWORK_JOBS_ENABLED", "false")
    monkeypatch.setenv("CLOCKWORK_BOOTSTRAP_EMAIL", email)
    monkeypatch.setenv("CLOCKWORK_BOOTSTRAP_PASSWORD", password)


def _count_users(store):
    with store.transaction("system") as tx:
        return tx.find("users")


# --- AC-07: bootstrap -------------------------------------------------------


def test_ac_07_bootstrap_creates_one_owner(store, monkeypatch):
    from clockwork import runtime
    from clockwork.main import create_app

    email = "First.Owner@Example.com"
    password = "bootstrap-password-1"
    _bootstrap_env(monkeypatch, os.environ["CLOCKWORK_TEST_DATABASE_URL"], email, password)
    try:
        with TestClient(create_app()) as c:
            r = login(c, email, password)
            assert r.status_code == 200
            no_secrets(r)
        rows = _count_users(store)
        assert len(rows) == 1
        row = rows[0]
        assert row["email"] == email.lower()
        assert row["display_name"] == "Owner"
        assert row["role"] == "owner"
        assert row["is_active"] is True
        assert row["created_by"] == "system"
        assert row["password_hash"].startswith("$argon2id$")
    finally:
        runtime.configure(None, None, None)


def test_ac_07_second_startup_with_other_email_leaves_one_row(store, monkeypatch):
    from clockwork import runtime
    from clockwork.main import create_app

    _bootstrap_env(monkeypatch, os.environ["CLOCKWORK_TEST_DATABASE_URL"],
                   "First.Owner@Example.com", "bootstrap-password-1")
    try:
        with TestClient(create_app()) as c:
            pass
        first = _count_users(store)
        assert len(first) == 1
        _bootstrap_env(monkeypatch, os.environ["CLOCKWORK_TEST_DATABASE_URL"],
                       "Second.Owner@Example.com", "bootstrap-password-2")
        with TestClient(create_app()) as c:
            pass
        rows = _count_users(store)
        assert len(rows) == 1
        assert rows[0]["id"] == first[0]["id"]
    finally:
        runtime.configure(None, None, None)


def test_ac_07_only_one_bootstrap_variable_creates_nothing(store, monkeypatch):
    from clockwork import runtime
    from clockwork.main import create_app

    monkeypatch.setenv("CLOCKWORK_DATABASE_URL", os.environ["CLOCKWORK_TEST_DATABASE_URL"])
    monkeypatch.setenv("CLOCKWORK_JOBS_ENABLED", "false")
    monkeypatch.setenv("CLOCKWORK_BOOTSTRAP_EMAIL", "Owner@Example.com")
    monkeypatch.delenv("CLOCKWORK_BOOTSTRAP_PASSWORD", raising=False)
    try:
        with TestClient(create_app()) as c:
            assert c.get("/healthz").status_code == 200
            assert c.get("/readyz").status_code == 200
        assert _count_users(store) == []
    finally:
        runtime.configure(None, None, None)


def test_ac_07_short_password_exits_with_config_error(store, monkeypatch):
    from clockwork import runtime
    from clockwork.main import create_app

    _bootstrap_env(monkeypatch, os.environ["CLOCKWORK_TEST_DATABASE_URL"],
                   "Owner@Example.com", "short")
    try:
        with pytest.raises(Exception, match="ConfigError|CLOCKWORK_BOOTSTRAP_PASSWORD"):
            with TestClient(create_app()) as c:
                pass
        assert _count_users(store) == []
    finally:
        runtime.configure(None, None, None)


# --- AC-08: login -----------------------------------------------------------


def test_ac_08_login_right_password(client, new_user):
    user = new_user()
    clock.set_for_tests(FIXED)
    r = login(client, user["email"], user["password"])
    assert r.status_code == 200
    no_secrets(r)
    body = r.json()
    assert list(body.keys()) == ["token", "expires_at", "user"]
    assert TOKEN_PATTERN.match(body["token"])
    assert body["expires_at"] == ts(FIXED + timedelta(hours=168))
    assert body["user"]["id"] == user["id"]
    assert client.get("/api/v1/auth/me",
                      headers={"Authorization": "Bearer " + body["token"]}).status_code == 200
    r2 = login(client, user["email"].upper(), user["password"])
    assert r2.status_code == 200
    no_secrets(r2)


def test_ac_08_wrong_password_unknown_email_inactive_user(client, new_user):
    good = new_user()
    inactive = new_user(is_active=False)
    clock.set_for_tests(FIXED)
    bodies = []
    for email, password in [
        (good["email"], "wrong-password-1234"),
        ("nobody@example.com", "some-password-1234"),
        (inactive["email"], inactive["password"]),
    ]:
        r = login(client, email, password)
        expect_error(r, 401, "invalid_credentials")
        assert r.json()["error"]["details"] is None
        bodies.append(r.text)
    assert bodies[0] == bodies[1] == bodies[2]


def test_ac_08_session_expiry_does_not_slide(client, new_user):
    user = new_user()
    clock.set_for_tests(FIXED)
    token = login(client, user["email"], user["password"]).json()["token"]
    clock.set_for_tests(FIXED + timedelta(hours=167, minutes=59))
    r = client.get("/api/v1/auth/me",
                   headers={"Authorization": "Bearer " + token})
    assert r.status_code == 200
    no_secrets(r)
    clock.set_for_tests(FIXED + timedelta(hours=168))
    expect_error(client.get("/api/v1/auth/me",
                            headers={"Authorization": "Bearer " + token}),
                 401, "unauthenticated")



# --- AC-09: me, logout, expiry ---------------------------------------------


def test_ac_09_me_user_and_agent(client, new_user, new_agent):
    user = new_user()
    r = client.get("/api/v1/auth/me", headers=user["headers"])
    assert r.status_code == 200
    no_secrets(r)
    body = r.json()
    assert list(body["user"].keys()) == USER_KEYS
    assert body["principal"] == user["ref"]
    assert body["user"]["id"] == user["id"]
    assert body["agent"] is None

    agent = new_agent()
    r = client.get("/api/v1/auth/me", headers=agent["headers"])
    assert r.status_code == 200
    no_secrets(r)
    body = r.json()
    assert body["principal"] == agent["ref"]
    assert body["user"] is None


def test_ac_09_bad_credentials_headers(client, new_user):
    user = new_user()
    expect_error(client.get("/api/v1/auth/me"), 401, "unauthenticated")
    expect_error(client.get("/api/v1/auth/me",
                            headers={"Authorization": "Bearer garbage"}),
                 401, "unauthenticated")
    expect_error(client.get("/api/v1/auth/me",
                            headers={"Authorization": "Basic abc"}),
                 401, "unauthenticated")


def test_ac_09_logout_revokes_only_that_token(client, new_user):
    user = new_user()
    clock.set_for_tests(FIXED)
    t1 = login(client, user["email"], user["password"]).json()["token"]
    t2 = login(client, user["email"], user["password"]).json()["token"]
    r = client.post("/api/v1/auth/logout", json={},
                    headers={"Authorization": "Bearer " + t1})
    assert r.status_code == 200
    no_secrets(r)
    assert r.json() == {"ok": True}
    expect_error(client.get("/api/v1/auth/me",
                            headers={"Authorization": "Bearer " + t1}),
                 401, "unauthenticated")
    r = client.get("/api/v1/auth/me",
                   headers={"Authorization": "Bearer " + t2})
    assert r.status_code == 200
    no_secrets(r)


def test_ac_09_api_token_expires(client, new_user):
    user = new_user()
    clock.set_for_tests(FIXED)
    r = client.post("/api/v1/auth/tokens", json={"name": "short",
                                                 "expires_at": ts(FIXED + timedelta(hours=1))},
                    headers=user["headers"])
    assert r.status_code == 201
    no_secrets(r)
    token = r.json()["token"]
    clock.set_for_tests(FIXED + timedelta(hours=1, seconds=-1))
    r = client.get("/api/v1/auth/me",
                   headers={"Authorization": "Bearer " + token})
    assert r.status_code == 200
    no_secrets(r)
    clock.set_for_tests(FIXED + timedelta(hours=1))
    expect_error(client.get("/api/v1/auth/me",
                            headers={"Authorization": "Bearer " + token}),
                 401, "unauthenticated")


def test_ac_09_cookie_auth(client, new_user):
    user = new_user()
    clock.set_for_tests(FIXED)
    token = login(client, user["email"], user["password"]).json()["token"]
    client.cookies.set("cwk_session", token)
    r = client.get("/api/v1/auth/me")
    assert r.status_code == 200
    no_secrets(r)
    assert r.json()["principal"] == user["ref"]
    client.cookies.clear()


# --- AC-10: own API tokens and lists ---------------------------------------


def test_ac_10_create_own_token(client, new_user):
    user = new_user()
    clock.set_for_tests(FIXED)
    r = client.post("/api/v1/auth/tokens", json={"name": "ci"},
                    headers=user["headers"])
    assert r.status_code == 201
    no_secrets(r)
    body = r.json()
    assert list(body.keys()) == ["token", "record"]
    record = body["record"]
    assert list(record.keys()) == TOKEN_KEYS
    assert record["kind"] == "api"
    assert record["principal"] == user["ref"]
    assert record["name"] == "ci"
    assert record["expires_at"] is None
    assert record["revoked_at"] is None
    r = client.get("/api/v1/auth/me",
                   headers={"Authorization": "Bearer " + body["token"]})
    assert r.status_code == 200
    no_secrets(r)

    r = client.get("/api/v1/auth/tokens", headers=user["headers"])
    assert r.status_code == 200
    no_secrets(r)
    page = r.json()
    assert any(item["id"] == record["id"] for item in page["items"])
    for item in page["items"]:
        assert "token" not in item
    assert body["token"] not in r.text

    r = client.post("/api/v1/auth/tokens", json={}, headers=user["headers"])
    body = expect_error(r, 422, "validation_failed")
    assert any(f["field"] == "name" for f in body["error"]["details"]["fields"])


def test_ac_10_token_pagination(client, new_user):
    user = new_user()
    clock.set_for_tests(FIXED)
    for name in ("second", "third"):
        r = client.post("/api/v1/auth/tokens", json={"name": name},
                        headers=user["headers"])
        assert r.status_code == 201
        no_secrets(r)

    r = client.get("/api/v1/auth/tokens?limit=2", headers=user["headers"])
    assert r.status_code == 200
    no_secrets(r)
    page = r.json()
    assert len(page["items"]) == 2
    ids_ = [item["id"] for item in page["items"]]
    assert ids_ == sorted(ids_, reverse=True)
    assert page["next_cursor"] == ids_[-1]

    r = client.get("/api/v1/auth/tokens?limit=2&cursor=" + page["next_cursor"],
                   headers=user["headers"])
    assert r.status_code == 200
    no_secrets(r)
    page2 = r.json()
    assert len(page2["items"]) == 1
    assert page2["next_cursor"] is None
    assert page2["items"][0]["id"] not in ids_

    expect_error(client.get("/api/v1/auth/tokens?limit=0", headers=user["headers"]),
                 422, "validation_failed")
    expect_error(client.get("/api/v1/auth/tokens?limit=201", headers=user["headers"]),
                 422, "validation_failed")


def test_ac_10_revoke_own_token(client, new_user):
    user = new_user()
    clock.set_for_tests(FIXED)
    r = client.post("/api/v1/auth/tokens", json={"name": "doomed"},
                    headers=user["headers"])
    record = r.json()["record"]
    token = r.json()["token"]

    r = client.delete("/api/v1/auth/tokens/" + record["id"], headers=user["headers"])
    assert r.status_code == 200
    no_secrets(r)
    assert r.json() == {"revoked": True}
    expect_error(client.get("/api/v1/auth/me",
                            headers={"Authorization": "Bearer " + token}),
                 401, "unauthenticated")
    r = client.get("/api/v1/auth/tokens", headers=user["headers"])
    no_secrets(r)
    listed = [item for item in r.json()["items"] if item["id"] == record["id"]]
    assert len(listed) == 1
    assert listed[0]["revoked_at"] is not None

    expect_error(client.delete("/api/v1/auth/tokens/does-not-exist",
                               headers=user["headers"]),
                 404, "not_found")


def test_ac_10_who_may_list_and_revoke(client, new_user, new_agent):
    other = new_user(role="member")
    owner = new_user(role="owner")
    admin = new_user(role="admin")
    agent = new_agent()
    clock.set_for_tests(FIXED)

    # The other user's fixture token, for the owner to revoke.
    r = client.post("/api/v1/auth/tokens", json={"name": "victim"},
                    headers=other["headers"])
    record = r.json()["record"]

    member = new_user(role="member")
    # member: 403 on listing another user and on revoking another user's token
    expect_error(client.get("/api/v1/auth/tokens?principal=" + other["ref"],
                            headers=member["headers"]),
                 403, "forbidden")
    expect_error(client.delete("/api/v1/auth/tokens/" + record["id"],
                               headers=member["headers"]),
                 403, "forbidden")
    # admin: 403 on listing another user's tokens and revoking one
    expect_error(client.get("/api/v1/auth/tokens?principal=" + other["ref"],
                            headers=admin["headers"]),
                 403, "forbidden")
    expect_error(client.delete("/api/v1/auth/tokens/" + record["id"],
                               headers=admin["headers"]),
                 403, "forbidden")
    # owner: 200 on listing another user and revoking
    r = client.get("/api/v1/auth/tokens?principal=" + other["ref"],
                   headers=owner["headers"])
    assert r.status_code == 200
    no_secrets(r)
    r = client.delete("/api/v1/auth/tokens/" + record["id"], headers=owner["headers"])
    assert r.status_code == 200
    no_secrets(r)
    assert r.json() == {"revoked": True}
    # agent principal: member 403, admin 200
    expect_error(client.get("/api/v1/auth/tokens?principal=" + agent["ref"],
                            headers=member["headers"]),
                 403, "forbidden")
    r = client.get("/api/v1/auth/tokens?principal=" + agent["ref"],
                   headers=admin["headers"])
    assert r.status_code == 200
    no_secrets(r)


def test_ac_10_users_list_and_get(client, new_user):
    owner = new_user(role="owner")
    member = new_user(role="member")
    clock.set_for_tests(FIXED)

    r = client.get("/api/v1/users", headers=owner["headers"])
    assert r.status_code == 200
    no_secrets(r)
    page = r.json()
    assert set(page.keys()) == {"items", "next_cursor"}
    assert all(list(item.keys()) == USER_KEYS for item in page["items"])

    expect_error(client.get("/api/v1/users", headers=member["headers"]),
                 403, "forbidden")

    r = client.get("/api/v1/users/" + owner["id"], headers=owner["headers"])
    assert r.status_code == 200
    no_secrets(r)
    assert r.json()["id"] == owner["id"]
    expect_error(client.get("/api/v1/users/" + owner["id"], headers=member["headers"]),
                 403, "forbidden")
    expect_error(client.get("/api/v1/users/does-not-exist", headers=owner["headers"]),
                 404, "not_found")


# --- AC-11: tokens for others ----------------------------------------------


def test_ac_11_noone_creates_a_token_for_another_user(client, new_user):
    other = new_user(role="member")
    owner = new_user(role="owner")
    admin = new_user(role="admin")
    member = new_user(role="member")
    clock.set_for_tests(FIXED)

    for headers in (owner["headers"], admin["headers"], member["headers"]):
        r = client.post("/api/v1/auth/tokens",
                        json={"name": "stolen", "principal": other["ref"]},
                        headers=headers)
        expect_error(r, 403, "forbidden")

    r = client.get("/api/v1/auth/tokens?principal=" + other["ref"],
                   headers=owner["headers"])
    assert r.status_code == 200
    no_secrets(r)
    assert len(r.json()["items"]) == 1   # only the fixture token


def test_ac_11_admin_creates_agent_token_member_cannot(client, new_user, new_agent):
    admin = new_user(role="admin")
    member = new_user(role="member")
    agent = new_agent()
    clock.set_for_tests(FIXED)

    r = client.post("/api/v1/auth/tokens",
                    json={"name": "agent-ci", "principal": agent["ref"]},
                    headers=admin["headers"])
    assert r.status_code == 201
    no_secrets(r)
    body = r.json()
    assert body["record"]["principal"] == agent["ref"]
    assert body["record"]["kind"] == "api"
    r = client.get("/api/v1/auth/me",
                   headers={"Authorization": "Bearer " + body["token"]})
    assert r.status_code == 200
    no_secrets(r)
    assert r.json()["principal"] == agent["ref"]

    expect_error(client.post("/api/v1/auth/tokens",
                             json={"name": "agent-ci", "principal": agent["ref"]},
                             headers=member["headers"]),
                 403, "forbidden")


def test_ac_11_agent_cannot_touch_tokens(client, new_user, new_agent):
    user = new_user()
    agent = new_agent()
    clock.set_for_tests(FIXED)

    expect_error(client.post("/api/v1/auth/tokens", json={"name": "x"},
                             headers=agent["headers"]),
                 403, "forbidden")
    expect_error(client.get("/api/v1/auth/tokens", headers=agent["headers"]),
                 403, "forbidden")
    r = client.post("/api/v1/auth/tokens", json={"name": "mine"},
                    headers=user["headers"])
    record = r.json()["record"]
    expect_error(client.delete("/api/v1/auth/tokens/" + record["id"],
                               headers=agent["headers"]),
                 403, "forbidden")


# --- AC-12: user rules ------------------------------------------------------


def test_ac_12_admin_creates_member_and_validation(client, new_user):
    admin = new_user(role="admin")
    clock.set_for_tests(FIXED)
    email = "New.Member@Example.com"

    r = client.post("/api/v1/users",
                    json={"email": email, "display_name": "New Member",
                          "password": "new-member-password", "role": "member"},
                    headers=admin["headers"])
    assert r.status_code == 201
    no_secrets(r)
    user = r.json()
    assert list(user.keys()) == USER_KEYS
    assert user["role"] == "member"
    assert user["created_by"] == admin["ref"]
    assert user["email"] == email.lower()
    assert login(client, user["email"], "new-member-password").status_code == 200

    r = client.post("/api/v1/users",
                    json={"email": email.upper(), "display_name": "New Member",
                          "password": "new-member-password", "role": "member"},
                    headers=admin["headers"])
    expect_error(r, 409, "email_taken")

    base = {"display_name": "Bad", "password": "bad-password-12345", "role": "member"}
    r = client.post("/api/v1/users",
                    json={**base, "email": "x@y.com", "password": "a" * 11},
                    headers=admin["headers"])
    expect_error(r, 422, "validation_failed")
    r = client.post("/api/v1/users",
                    json={**base, "email": "no-at-sign"},
                    headers=admin["headers"])
    expect_error(r, 422, "validation_failed")
    r = client.post("/api/v1/users",
                    json={**base, "email": "x@y.com", "role": "boss"},
                    headers=admin["headers"])
    expect_error(r, 422, "validation_failed")


def test_ac_12_admin_role_limits(client, new_user):
    admin = new_user(role="admin")
    owner = new_user(role="owner")
    clock.set_for_tests(FIXED)

    for role in ("admin", "owner"):
        r = client.post("/api/v1/users",
                        json={"email": "high-" + role + "@example.com",
                              "display_name": "High", "password": "high-role-password",
                              "role": role},
                        headers=admin["headers"])
        expect_error(r, 403, "forbidden")

    r = client.post("/api/v1/users",
                    json={"email": "made-admin@example.com", "display_name": "Made Admin",
                          "password": "made-admin-password", "role": "admin"},
                    headers=owner["headers"])
    assert r.status_code == 201
    no_secrets(r)
    assert r.json()["role"] == "admin"


def test_ac_12_admin_cannot_change_owner(client, new_user):
    owner = new_user(role="owner")
    admin = new_user(role="admin")
    member = new_user(role="member")
    clock.set_for_tests(FIXED)

    for values in ({"role": "admin"}, {"is_active": False}, {"password": "owner-new-password"},
                   {"display_name": "Renamed"}):
        r = client.patch("/api/v1/users/" + owner["id"], json=values,
                         headers=admin["headers"])
        expect_error(r, 403, "forbidden")

    admin2 = new_user(role="admin")
    expect_error(client.patch("/api/v1/users/" + owner["id"], json={"display_name": "Renamed"},
                              headers=admin2["headers"]), 403, "forbidden")
    r = client.patch("/api/v1/users/" + admin2["id"], json={"display_name": "Renamed"},
                     headers=admin2["headers"])
    assert r.status_code == 200
    no_secrets(r)
    assert r.json()["display_name"] == "Renamed"
    member2 = new_user(role="member")
    expect_error(client.patch("/api/v1/users/" + admin2["id"], json={"display_name": "Renamed"},
                              headers=member2["headers"]), 403, "forbidden")
    r = client.patch("/api/v1/users/" + member["id"], json={"display_name": "Renamed"},
                     headers=admin["headers"])
    assert r.status_code == 200
    no_secrets(r)
    assert r.json()["display_name"] == "Renamed"
    assert login(client, owner["email"], owner["password"]).status_code == 200

    expect_error(client.patch("/api/v1/users/" + member["id"],
                              json={"role": "admin"}, headers=admin["headers"]),
                 403, "forbidden")
    r = client.patch("/api/v1/users/" + member["id"],
                     json={"role": "viewer"}, headers=admin["headers"])
    assert r.status_code == 200
    no_secrets(r)
    assert r.json()["role"] == "viewer"


def test_ac_12_admin_cannot_change_own_role_or_is_active(client, new_user):
    admin = new_user(role="admin")
    owner = new_user(role="owner")
    clock.set_for_tests(FIXED)

    expect_error(client.patch("/api/v1/users/" + admin["id"],
                              json={"role": "member"}, headers=admin["headers"]),
                 403, "forbidden")
    expect_error(client.patch("/api/v1/users/" + admin["id"],
                              json={"is_active": False}, headers=admin["headers"]),
                 403, "forbidden")
    r = client.get("/api/v1/users/" + admin["id"], headers=admin["headers"])
    assert r.status_code == 200
    no_secrets(r)
    assert r.json()["role"] == "admin"
    assert r.json()["is_active"] is True

    r = client.patch("/api/v1/users/" + admin["id"],
                     json={"display_name": "Self Renamed"}, headers=admin["headers"])
    assert r.status_code == 200
    no_secrets(r)
    assert r.json()["display_name"] == "Self Renamed"


def test_ac_12_last_active_owner(client, new_user):
    owner = new_user(role="owner")
    clock.set_for_tests(FIXED)

    expect_error(client.patch("/api/v1/users/" + owner["id"],
                              json={"role": "admin"}, headers=owner["headers"]),
                 409, "last_owner")
    expect_error(client.patch("/api/v1/users/" + owner["id"],
                              json={"is_active": False}, headers=owner["headers"]),
                 409, "last_owner")
    r = client.get("/api/v1/users/" + owner["id"], headers=owner["headers"])
    no_secrets(r)
    assert r.json()["role"] == "owner"
    assert r.json()["is_active"] is True

    # A second, INACTIVE owner does not count.
    r = client.post("/api/v1/users",
                    json={"email": "second-owner@example.com",
                          "display_name": "Second Owner",
                          "password": "second-owner-passw", "role": "owner"},
                    headers=owner["headers"])
    assert r.status_code == 201
    no_secrets(r)
    second = r.json()
    client.patch("/api/v1/users/" + second["id"], json={"is_active": False},
                 headers=owner["headers"])
    expect_error(client.patch("/api/v1/users/" + owner["id"],
                              json={"role": "admin"}, headers=owner["headers"]),
                 409, "last_owner")

    # Two ACTIVE owners: demoting one is fine, the last one is not.
    client.patch("/api/v1/users/" + second["id"], json={"is_active": True},
                 headers=owner["headers"])
    r = client.patch("/api/v1/users/" + second["id"],
                     json={"role": "admin"}, headers=owner["headers"])
    assert r.status_code == 200
    no_secrets(r)
    expect_error(client.patch("/api/v1/users/" + owner["id"],
                              json={"role": "admin"}, headers=owner["headers"]),
                 409, "last_owner")


def test_ac_12_self_changes(client, new_user):
    member = new_user(role="member")
    clock.set_for_tests(FIXED)

    r = client.patch("/api/v1/users/" + member["id"],
                     json={"display_name": "Renamed"}, headers=member["headers"])
    assert r.status_code == 200
    no_secrets(r)
    assert r.json()["display_name"] == "Renamed"

    new_password = "member-new-password"
    r = client.patch("/api/v1/users/" + member["id"],
                     json={"password": new_password,
                           "current_password": member["password"]},
                     headers=member["headers"])
    assert r.status_code == 200
    no_secrets(r)
    assert login(client, member["email"], new_password).status_code == 200
    expect_error(login(client, member["email"], member["password"]),
                 401, "invalid_credentials")

    for values in ({"password": "another-new-password",
                    "current_password": "wrong-current-pass"},
                   {"password": "another-new-password"}):
        r = client.patch("/api/v1/users/" + member["id"], json=values,
                         headers=member["headers"])
        body = expect_error(r, 422, "validation_failed")
        assert any(f["field"] == "current_password" for f in body["error"]["details"]["fields"])

    expect_error(client.patch("/api/v1/users/" + member["id"],
                              json={"role": "admin"}, headers=member["headers"]),
                 403, "forbidden")


# --- AC-13: deactivation ----------------------------------------------------


def test_ac_13_deactivation_invalidates_tokens_and_login(client, new_user):
    owner = new_user(role="owner")
    victim = new_user(role="member")
    clock.set_for_tests(FIXED)
    session_token = login(client, victim["email"], victim["password"]).json()["token"]

    r = client.patch("/api/v1/users/" + victim["id"],
                     json={"is_active": False}, headers=owner["headers"])
    assert r.status_code == 200
    no_secrets(r)
    expect_error(client.get("/api/v1/auth/me", headers=victim["headers"]),
                 401, "unauthenticated")
    expect_error(client.get("/api/v1/auth/me",
                            headers={"Authorization": "Bearer " + session_token}),
                 401, "unauthenticated")
    expect_error(login(client, victim["email"], victim["password"]),
                 401, "invalid_credentials")

    r = client.patch("/api/v1/users/" + victim["id"],
                     json={"is_active": True}, headers=owner["headers"])
    assert r.status_code == 200
    no_secrets(r)
    assert client.get("/api/v1/auth/me", headers=victim["headers"]).status_code == 200
    assert client.get("/api/v1/auth/me",
                      headers={"Authorization": "Bearer " + session_token}).status_code == 200


def test_ac_12_only_admin_or_self_may_patch(client, new_user, new_agent):
    owner = new_user(role="owner")
    member = new_user(role="member")
    agent = new_agent()
    clock.set_for_tests(FIXED)

    before = client.get("/api/v1/users/" + owner["id"], headers=owner["headers"]).json()
    for values in ({}, {"current_password": "whatever-123"}, {"display_name": "Hacked"}):
        expect_error(client.patch("/api/v1/users/" + owner["id"], json=values,
                                  headers=member["headers"]), 403, "forbidden")
    expect_error(client.patch("/api/v1/users/" + owner["id"], json={},
                              headers=agent["headers"]), 403, "forbidden")
    after = client.get("/api/v1/users/" + owner["id"], headers=owner["headers"]).json()
    assert after["display_name"] == before["display_name"]
    assert after["updated_by"] == before["updated_by"]


def test_ac_12_patch_null_is_422(client, new_user):
    owner = new_user(role="owner")
    member = new_user(role="member")
    clock.set_for_tests(FIXED)

    for field in ("display_name", "password", "current_password", "role", "is_active"):
        r = client.patch("/api/v1/users/" + member["id"], json={field: None},
                         headers=owner["headers"])
        expect_error(r, 422, "validation_failed")
        body = r.json()
        assert field in [f["field"] for f in body["error"]["details"]["fields"]]
