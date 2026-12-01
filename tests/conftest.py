import os

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="session")
def store():
    url = os.environ.get("CLOCKWORK_TEST_DATABASE_URL")
    if url is None:
        pytest.fail("CLOCKWORK_TEST_DATABASE_URL is not set")
    from clockwork.store.postgres import PostgresStore

    s = PostgresStore(url)
    s.migrate()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def _truncate(store):
    from clockwork.store.postgres import TABLES

    with store.pool.connection() as conn:
        conn.execute("TRUNCATE {} RESTART IDENTITY CASCADE".format(
            ", ".join('"{}"'.format(t) for t in sorted(TABLES))))
    yield


@pytest.fixture
def client(store, monkeypatch):
    monkeypatch.setenv("CLOCKWORK_DATABASE_URL",
                       os.environ.get("CLOCKWORK_TEST_DATABASE_URL",
                                      "postgresql://test:test@127.0.0.1:5432/clockwork_test"))
    monkeypatch.setenv("CLOCKWORK_JOBS_ENABLED", "false")
    from clockwork import clock, runtime
    from clockwork.config import Settings
    from clockwork.main import create_app

    settings = Settings.from_env()
    runtime.configure(store, None, settings)
    c = TestClient(create_app())
    yield c
    clock.set_for_tests(None)


@pytest.fixture
def new_user(store):
    """Factory: a user with one working api token, built through the store.

    Returns a dict with id, email, password, ref, token and headers.
    """
    from clockwork import auth, ids
    from tests.store.conftest import make_user

    counter = 0

    def _make(role="member", is_active=True):
        nonlocal counter
        counter += 1
        email = "user{}-{}@example.com".format(counter, ids.new_id()[:8].lower())
        password = "correct-horse-battery-{}".format(counter)
        token = auth.new_token()
        with store.transaction("system") as tx:
            user = make_user(tx, email=email, role=role)
            tx.update("users", {"id": user["id"]},
                      {"password_hash": auth.hash_password(password),
                       "is_active": is_active})
            tx.insert("api_tokens", {
                "id": ids.new_id(),
                "token_hash": auth.hash_token(token),
                "kind": "api",
                "principal": "user:{}".format(user["id"]),
                "name": "fixture",
            })
        return {
            "id": user["id"],
            "email": email,
            "password": password,
            "ref": "user:{}".format(user["id"]),
            "token": token,
            "headers": {"Authorization": "Bearer {}".format(token)},
        }

    return _make


@pytest.fixture
def new_agent(store):
    """Factory: an agent with one working api token, built through the store.

    Returns a dict with id, ref, token and headers.
    """
    from clockwork import auth, ids
    from tests.store.conftest import make_agent, make_endpoint

    counter = 0

    def _make():
        nonlocal counter
        counter += 1
        name = "fixture-agent-{}".format(counter)
        token = auth.new_token()
        with store.transaction("system") as tx:
            endpoint = make_endpoint(tx, name="fixture-endpoint-{}".format(counter))
            agent = make_agent(tx, endpoint, name=name)
            tx.insert("api_tokens", {
                "id": ids.new_id(),
                "token_hash": auth.hash_token(token),
                "kind": "api",
                "principal": "agent:{}".format(agent["id"]),
                "name": "fixture",
            })
        return {
            "id": agent["id"],
            "ref": "agent:{}".format(agent["id"]),
            "token": token,
            "headers": {"Authorization": "Bearer {}".format(token)},
        }

    return _make


@pytest.fixture
def new_project(store):
    """Factory: a project with optional grants, built through the store.

    Call as new_project(key=None, status="active", grants=None).
    Returns a dict with id and key.
    """
    from clockwork import ids
    from tests.store.conftest import make_project

    counter = 0

    def _make(key=None, status="active", grants=None):
        nonlocal counter
        counter += 1
        key = key or "PRJ{}".format(counter)
        with store.transaction("system") as tx:
            project = make_project(tx, key=key)
            if status != "active":
                project = tx.update("projects", {"id": project["id"]},
                                    {"status": status})
            for user_id, role in (grants or {}).items():
                tx.insert("project_permissions", {
                    "project_id": project["id"],
                    "user_id": user_id,
                    "role": role,
                })
        return {"id": project["id"], "key": project["key"]}

    return _make


@pytest.fixture
def new_ticket(store):
    """Factory: a ticket built through the store, for statuses no endpoint can make yet.

    Call as new_ticket(project, status="open", **columns); project is the dict
    new_project returns. Returns a dict with id, number, project_id and ref.
    Appends the created event, as ticket creation does (03-data-model 3.12).
    """
    from tests.store.conftest import make_ticket

    def _make(project, status="open", **columns):
        with store.transaction("system") as tx:
            row = tx.get("projects", {"id": project["id"]}, for_update=True)
            number = row["next_ticket_number"]
            tx.update("projects", {"id": project["id"]},
                      {"next_ticket_number": number + 1})
            ticket = make_ticket(tx, row, number=number)
            updates = {"status": status}
            updates.update(columns)
            ticket = tx.update("tickets", {"id": ticket["id"]}, updates)
            tx.append_event(ticket, "created", detail={"status_to": status})
        return {
            "id": ticket["id"],
            "number": number,
            "project_id": project["id"],
            "ref": "{}-{:03d}".format(project["key"], number),
        }

    return _make
