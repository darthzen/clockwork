"""Request bodies of 5.10 (WP-03). Rules of 2.10 as Field constraints."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator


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
