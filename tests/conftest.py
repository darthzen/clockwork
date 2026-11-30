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
