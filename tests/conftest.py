import os

import pytest

from fastapi.testclient import TestClient


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("CLOCKWORK_DATABASE_URL",
                       os.environ.get("CLOCKWORK_TEST_DATABASE_URL",
                                      "postgresql://test:test@127.0.0.1:5432/clockwork_test"))
    monkeypatch.setenv("CLOCKWORK_JOBS_ENABLED", "false")
    from clockwork import clock, runtime
    from clockwork.config import Settings
    from clockwork.main import create_app

    settings = Settings.from_env()
    runtime.configure(None, None, settings)
    c = TestClient(create_app())
    yield c
    clock.set_for_tests(None)
