import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import clockwork  # noqa: F401, E402


@pytest.fixture
def client():
    os.environ.setdefault("CLOCKWORK_DATABASE_URL",
                          os.environ.get("CLOCKWORK_TEST_DATABASE_URL",
                                         "postgresql://test:test@127.0.0.1:5432/clockwork_test"))
    os.environ["CLOCKWORK_JOBS_ENABLED"] = "false"
    from clockwork import clock, runtime
    from clockwork.config import Settings
    from clockwork.main import create_app

    settings = Settings.from_env()
    runtime.configure(None, None, settings)
    c = TestClient(create_app())
    yield c
    clock.set_for_tests(None)
