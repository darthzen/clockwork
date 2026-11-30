from datetime import datetime, timezone

_override: datetime | None = None


def now() -> datetime:
    return _override if _override is not None else datetime.now(timezone.utc)


def set_for_tests(value: datetime | None) -> None:
    global _override
    _override = value
