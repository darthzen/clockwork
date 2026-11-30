"""Request bodies of 5.10 (WP-03). Rules of 2.10 as Field constraints."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

from clockwork import canonical


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LoginBody(_Base):
    # No length rules: a short wrong password is a 401, not a 422.
    email: str
    password: str


class LogoutBody(_Base):
    pass


class TokenCreateBody(_Base):
    principal: str | None = None
    name: str = Field(min_length=1, max_length=100)
    expires_at: datetime | None = None

    @field_validator("expires_at")
    @classmethod
    def _tz_aware(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("expires_at must be timezone-aware")
        return v


class UserCreateBody(_Base):
    email: str = Field(max_length=254)
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=12, max_length=200)
    role: str = Field(pattern="^(none|viewer|member|admin|owner)$")

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        if v.count("@") != 1:
            raise ValueError("email must contain exactly one @")
        return v.lower()


def _no_null(v):
    if v is None:
        raise ValueError("must not be null")
    return v


class UserPatchBody(_Base):
    display_name: Annotated[str | None, BeforeValidator(_no_null)] = Field(
        default=None, min_length=1, max_length=100)
    password: Annotated[str | None, BeforeValidator(_no_null)] = Field(
        default=None, min_length=12, max_length=200)
    current_password: Annotated[str | None, BeforeValidator(_no_null)] = None
    role: Annotated[str | None, BeforeValidator(_no_null)] = Field(
        default=None, pattern="^(none|viewer|member|admin|owner)$")
    is_active: Annotated[bool | None, BeforeValidator(_no_null)] = None


class ProjectCreateBody(_Base):
    key: str = Field(pattern="^[A-Z][A-Z0-9]{1,9}$")
    name: str = Field(min_length=1, max_length=100)
    description: str = ""
    default_requires_verdict: bool = True
    default_min_tier: int = Field(default=2, ge=1, le=4)
    default_max_attempts: int = Field(default=5, ge=1, le=20)


class ProjectPatchBody(_Base):
    name: Annotated[str | None, BeforeValidator(_no_null)] = Field(
        default=None, min_length=1, max_length=100)
    description: Annotated[str | None, BeforeValidator(_no_null)] = None
    status: Annotated[str | None, BeforeValidator(_no_null)] = Field(
        default=None, pattern="^(active|paused|archived)$")
    default_requires_verdict: Annotated[bool | None, BeforeValidator(_no_null)] = None
    default_min_tier: Annotated[int | None, BeforeValidator(_no_null)] = Field(
        default=None, ge=1, le=4)
    default_max_attempts: Annotated[int | None, BeforeValidator(_no_null)] = Field(
        default=None, ge=1, le=20)


class PermissionBody(_Base):
    role: str = Field(pattern="^(none|viewer|member|admin|owner)$")


NAME_PATTERN = "^[a-z0-9][a-z0-9_-]*$"


def _params_ok(v: dict) -> dict:
    if len(canonical.canonical_parameters(v)) > 16384:
        raise ValueError("parameters is too large")
    return v


class AgentCreateBody(_Base):
    name: str = Field(min_length=1, max_length=100, pattern=NAME_PATTERN)
    role: str = Field(default="worker", pattern="^(worker|verifier|runner)$")
    endpoint_id: str | None = None
    model: str | None = Field(default=None, min_length=1)
    parameters: dict = Field(default_factory=dict)
    tools: list[str] = Field(default_factory=list, max_length=100)
    tier: int = Field(default=2, ge=1, le=4)
    is_active: bool = True

    @field_validator("parameters")
    @classmethod
    def _parameters(cls, v: dict) -> dict:
        return _params_ok(v)


class AgentPatchBody(_Base):
    endpoint_id: str | None = None
    model: str | None = Field(default=None, min_length=1)
    parameters: Annotated[dict | None, BeforeValidator(_no_null)] = None
    tools: Annotated[list[str] | None, BeforeValidator(_no_null)] = Field(
        default=None, max_length=100)
    tier: Annotated[int | None, BeforeValidator(_no_null)] = Field(
        default=None, ge=1, le=4)
    is_active: Annotated[bool | None, BeforeValidator(_no_null)] = None

    @field_validator("parameters")
    @classmethod
    def _parameters(cls, v: dict | None) -> dict | None:
        return v if v is None else _params_ok(v)


class EndpointCreateBody(_Base):
    name: str = Field(min_length=1, max_length=100, pattern=NAME_PATTERN)
    kind: str = Field(pattern="^(cloud|local)$")
    base_url: str | None = None
    provider_api: str = Field(default="none", pattern="^(none|openrouter)$")
    per_gpu_hour_usd: float | None = Field(default=None, ge=0)
    gpu_count: int = Field(default=1, ge=1)
    is_active: bool = True


class EndpointPatchBody(_Base):
    base_url: str | None = None
    provider_api: Annotated[str | None, BeforeValidator(_no_null)] = Field(
        default=None, pattern="^(none|openrouter)$")
    per_gpu_hour_usd: float | None = Field(default=None, ge=0)
    gpu_count: Annotated[int | None, BeforeValidator(_no_null)] = Field(
        default=None, ge=1)
    is_active: Annotated[bool | None, BeforeValidator(_no_null)] = None


class PriceBody(_Base):
    model: str = Field(min_length=1)
    input_per_mtok: float = Field(ge=0)
    output_per_mtok: float = Field(ge=0)
    cache_read_per_mtok: float = Field(default=0, ge=0)
