"""Contract test 11 of 10.5: visible_project_ids and grant overrides."""

from .conftest import make_project, make_user


def _three(tx):
    a = make_project(tx, key="ALP")
    b = make_project(tx, key="BRA")
    c = make_project(tx, key="CHI")
    return a, b, c


def _grant(tx, project, user, role):
    tx.insert("project_permissions", {
        "project_id": project["id"], "user_id": user["id"], "role": role})


def test_contract_11_member_none_admin_no_grant(store):
    with store.transaction("system") as tx:
        a, b, c = _three(tx)
        user = make_user(tx, email="member1@example.com", role="member")
        _grant(tx, a, user, "none")
        _grant(tx, b, user, "admin")
    with store.transaction("system") as tx:
        assert tx.visible_project_ids(user) == sorted([b["id"], c["id"]])


def test_contract_11_global_none_no_grant(store):
    with store.transaction("system") as tx:
        a, b, c = _three(tx)
        user = make_user(tx, email="nobody@example.com", role="none")
    with store.transaction("system") as tx:
        assert tx.visible_project_ids(user) == []
        _grant(tx, a, user, "viewer")
    with store.transaction("system") as tx:
        assert tx.visible_project_ids(user) == [a["id"]]


def test_contract_11_global_admin_viewer_grant_kept(store):
    with store.transaction("system") as tx:
        a, b, c = _three(tx)
        user = make_user(tx, email="admin@example.com", role="admin")
        _grant(tx, a, user, "viewer")
    with store.transaction("system") as tx:
        assert tx.visible_project_ids(user) == sorted([a["id"], b["id"], c["id"]])


def test_contract_11_global_owner_none_grant_kept(store):
    with store.transaction("system") as tx:
        a, b, c = _three(tx)
        user = make_user(tx, email="owner@example.com", role="owner")
        _grant(tx, a, user, "none")
    with store.transaction("system") as tx:
        assert tx.visible_project_ids(user) == sorted([a["id"], b["id"], c["id"]])


def test_contract_11_grants_do_not_leak_between_users(store):
    with store.transaction("system") as tx:
        a, b, c = _three(tx)
        first = make_user(tx, email="first@example.com", role="member")
        _grant(tx, a, first, "none")
        _grant(tx, b, first, "none")
        second = make_user(tx, email="second@example.com", role="member")
    with store.transaction("system") as tx:
        assert tx.visible_project_ids(second) == sorted([a["id"], b["id"], c["id"]])
        assert tx.visible_project_ids(first) == [c["id"]]
