import os
import re
from dataclasses import dataclass


class ConfigError(Exception):
    pass


def _bool(name: str, value: str) -> bool:
    if value.lower() == "true":
        return True
    if value.lower() == "false":
        return False
    raise ConfigError(f"{name}: expected true or false, got {value!r}")


def _int(name: str, value: str) -> int:
    try:
        return int(value)
    except ValueError:
        raise ConfigError(f"{name}: expected an integer, got {value!r}")


@dataclass
class Settings:
    database_url: str
    db_pool_min: int = 2
    db_pool_max: int = 10
    bootstrap_email: str | None = None
    bootstrap_password: str | None = None
    session_ttl_hours: int = 168
    cookie_secure: bool = False
    heartbeat_timeout_seconds: int = 120
    sweep_interval_seconds: int = 15
    verify_interval_seconds: int = 5
    jobs_enabled: bool = True
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    log_level: str = "info"

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ
        database_url = env.get("CLOCKWORK_DATABASE_URL")
        if database_url is None:
            raise ConfigError("CLOCKWORK_DATABASE_URL is required but not set")
        return cls(
            database_url=database_url,
            db_pool_min=_int("CLOCKWORK_DB_POOL_MIN", env.get("CLOCKWORK_DB_POOL_MIN", "2")),
            db_pool_max=_int("CLOCKWORK_DB_POOL_MAX", env.get("CLOCKWORK_DB_POOL_MAX", "10")),
            bootstrap_email=env.get("CLOCKWORK_BOOTSTRAP_EMAIL"),
            bootstrap_password=env.get("CLOCKWORK_BOOTSTRAP_PASSWORD"),
            session_ttl_hours=_int("CLOCKWORK_SESSION_TTL_HOURS",
                                   env.get("CLOCKWORK_SESSION_TTL_HOURS", "168")),
            cookie_secure=_bool("CLOCKWORK_COOKIE_SECURE",
                                env.get("CLOCKWORK_COOKIE_SECURE", "false")),
            heartbeat_timeout_seconds=_int("CLOCKWORK_HEARTBEAT_TIMEOUT_SECONDS",
                                           env.get("CLOCKWORK_HEARTBEAT_TIMEOUT_SECONDS", "120")),
            sweep_interval_seconds=_int("CLOCKWORK_SWEEP_INTERVAL_SECONDS",
                                        env.get("CLOCKWORK_SWEEP_INTERVAL_SECONDS", "15")),
            verify_interval_seconds=_int("CLOCKWORK_VERIFY_INTERVAL_SECONDS",
                                         env.get("CLOCKWORK_VERIFY_INTERVAL_SECONDS", "5")),
            jobs_enabled=_bool("CLOCKWORK_JOBS_ENABLED",
                               env.get("CLOCKWORK_JOBS_ENABLED", "true")),
            openrouter_base_url=env.get("CLOCKWORK_OPENROUTER_BASE_URL",
                                        "https://openrouter.ai/api/v1"),
            log_level=env.get("CLOCKWORK_LOG_LEVEL", "info"),
        )


def provider_key(name: str) -> str | None:
    variable = "CLOCKWORK_PROVIDER_KEY_" + re.sub(r"[^A-Za-z0-9]", "_", name.upper())
    return os.environ.get(variable)
