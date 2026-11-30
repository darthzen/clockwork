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


def _bootstrap_env(monkeypatch, email, password):
    monkeypatch.setenv("CLOCKWORK_DATABASE_URL",
                       os.environ["CLOCKWORK_TEST_DATABASE_URL"])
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
    _bootstrap_env(monkeypatch, email, password)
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

    _bootstrap_env(monkeypatch, "First.Owner@Example.com", "bootstrap-password-1")
    try:
        with TestClient(create_app()) as c:
            pass
        first = _count_users(store)
        assert len(first) == 1
        _bootstrap_env(monkeypatch, "Second.Owner@Example.com", "bootstrap-password-2")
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

    monkeypatch.setenv("CLOCKWORK_DATABASE_URL",
                       os.environ["CLOCKWORK_TEST_DATABASE_URL"])
    monkeypatch.setenv("CLOCKWORK_JOBS_ENABLED", "false")
    monkeypatch.setenv("CLOCKWORK_BOOTSTRAP_EMAIL", "Owner@Example.com")
    monkeypatch.delenv("CLOCKWORK_BOOTSTRAP_PASSWORD", raising=False)
    try:
        with TestClient(create_app()) as c:
            pass
        assert _count_users(store) == []
    finally:
        runtime.configure(None, None, None)


def test_ac_07_short_password_exits_with_config_error(store, monkeypatch):
    from clockwork import runtime
    from clockwork.main import create_app

    _bootstrap_env(monkeypatch, "Owner@Example.com", "short")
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
