"""WP-01 scaffold: error format, health probes, test harness (14.2)."""

import re
from datetime import datetime, timezone

import pytest
from pydantic import BaseModel

from clockwork import clock, ids


class _Probe(BaseModel):
    model_config = {"extra": "forbid"}
    probe: str


def test_ac_01_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_ac_03_readyz_not_ready(client):
    r = client.get("/readyz")
    assert r.status_code == 503
    assert r.json() == {"error": {"code": "not_ready", "message": "Not ready.", "details": None}}


def test_ac_02_unknown_path_is_404(client):
    r = client.get("/api/v1/nope")
    assert r.status_code == 404
    assert r.json() == {"error": {"code": "not_found", "message": "No such resource.", "details": None}}


def test_ac_02_wrong_method_is_404(client):
    r = client.post("/healthz")
    assert r.status_code == 404
    assert r.json() == {"error": {"code": "not_found", "message": "No such resource.", "details": None}}


def test_ac_02_unknown_field_is_422(client):
    from fastapi import APIRouter
    from fastapi.responses import JSONResponse

    app = client.app

    class _Model(BaseModel):
        model_config = {"extra": "forbid"}
        probe: str

    router = APIRouter()

    @router.post("/test-probe")
    def probe(body: _Model) -> dict:
        return {"probe": body.probe}

    app.include_router(router)
    r = client.post("/test-probe", json={"other": 1})
    assert r.status_code == 422
    body = r.json()
    assert body["error"]["code"] == "validation_failed"
    assert body["error"]["details"]["fields"] == [{"field": "probe", "message": "Field required"},
                                            {"field": "other", "message": "Extra inputs are not permitted"}]


def test_ac_02_invalid_json_is_400(client):
    from fastapi import APIRouter

    app = client.app

    class _Model(BaseModel):
        model_config = {"extra": "forbid"}
        probe: str

    router = APIRouter()

    @router.post("/test-probe")
    def probe(body: _Model) -> dict:
        return {"probe": body.probe}

    app.include_router(router)
    r = client.post("/test-probe", content=b"{not json", headers={"content-type": "application/json"})
    assert r.status_code == 400
    assert r.json() == {"error": {"code": "invalid_json", "message": "The request body is not valid JSON.", "details": None}}


def test_ts_format_and_none():
    from clockwork.present import ts

    value = datetime(2026, 11, 30, 17, 4, 5, 123000, tzinfo=timezone.utc)
    assert ts(value) == "2026-11-30T17:04:05.123Z"
    assert ts(None) is None
    pattern = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
    assert pattern.match(ts(datetime.now(timezone.utc)))


def test_clock_now_and_override():
    fixed = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)
    clock.set_for_tests(fixed)
    assert clock.now() is fixed
    clock.set_for_tests(None)
    now = clock.now()
    assert now.tzinfo is not None


def test_new_id_length_and_distinct():
    a = ids.new_id()
    b = ids.new_id()
    assert len(a) == 26
    assert a != b


def test_settings_defaults():
    import os

    from clockwork.config import Settings

    env = {k: v for k, v in os.environ.items() if k.startswith("CLOCKWORK_")}
    for k in env:
        os.environ.pop(k)
    try:
        os.environ["CLOCKWORK_DATABASE_URL"] = "postgresql://u:p@h:1/db"
        s = Settings.from_env()
        assert s.db_pool_min == 2
        assert s.db_pool_max == 10
        assert s.bootstrap_email is None
        assert s.bootstrap_password is None
        assert s.session_ttl_hours == 168
        assert s.cookie_secure is False
        assert s.heartbeat_timeout_seconds == 120
        assert s.sweep_interval_seconds == 15
        assert s.verify_interval_seconds == 5
        assert s.jobs_enabled is True
        assert s.openrouter_base_url == "https://openrouter.ai/api/v1"
        assert s.log_level == "info"
    finally:
        for k in env:
            os.environ.pop(k, None)


def test_settings_boolean_any_case():
    import os

    from clockwork.config import Settings

    env = {k: v for k, v in os.environ.items() if k.startswith("CLOCKWORK_")}
    for k in env:
        os.environ.pop(k)
    try:
        os.environ["CLOCKWORK_DATABASE_URL"] = "postgresql://u:p@h:1/db"
        os.environ["CLOCKWORK_JOBS_ENABLED"] = "FALSE"
        assert Settings.from_env().jobs_enabled is False
        os.environ["CLOCKWORK_JOBS_ENABLED"] = "TrUe"
        assert Settings.from_env().jobs_enabled is True
        os.environ["CLOCKWORK_COOKIE_SECURE"] = "FALSE"
        assert Settings.from_env().cookie_secure is False
    finally:
        for k in env:
            os.environ.pop(k, None)


def test_settings_missing_database_url_names_variable():
    import os

    from clockwork.config import Settings

    env = {k: v for k, v in os.environ.items() if k.startswith("CLOCKWORK_")}
    for k in env:
        os.environ.pop(k)
    try:
        with pytest.raises(Exception, match="CLOCKWORK_DATABASE_URL"):
            Settings.from_env()
    finally:
        for k in env:
            os.environ.pop(k, None)


def test_settings_bad_number_names_variable():
    import os

    from clockwork.config import Settings

    env = {k: v for k, v in os.environ.items() if k.startswith("CLOCKWORK_")}
    for k in env:
        os.environ.pop(k)
    try:
        os.environ["CLOCKWORK_DATABASE_URL"] = "postgresql://u:p@h:1/db"
        os.environ["CLOCKWORK_SWEEP_INTERVAL_SECONDS"] = "soon"
        with pytest.raises(Exception, match="CLOCKWORK_SWEEP_INTERVAL_SECONDS"):
            Settings.from_env()
    finally:
        for k in env:
            os.environ.pop(k, None)
