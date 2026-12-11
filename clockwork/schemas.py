"""Request bodies of 5.10 (WP-03). Rules of 2.10 as Field constraints."""

from datetime import datetime
from typing import Annotated

from pydantic import (BaseModel, BeforeValidator, ConfigDict, Field, StrictBool,
                      StrictInt, field_validator)

import json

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


class AiReviewRule(_Base):
    """D29: the verifier agent that reviews a ticket type, and the grade (the
    run's confidence) at or below which the run goes to a person."""
    reviewer: str = Field(min_length=1, max_length=100, pattern="^[a-z0-9][a-z0-9_-]*$")
    human_at_or_below: float = Field(ge=0, le=100)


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
    record_only_types: Annotated[
        list[Annotated[str, Field(pattern="^[a-z][a-z0-9_-]{0,31}$")]] | None,
        BeforeValidator(_no_null), Field(max_length=20)] = None
    # D29: ticket type -> {reviewer: verifier agent name, human_at_or_below: 0-100}
    ai_review: Annotated[
        dict[Annotated[str, Field(pattern="^[a-z][a-z0-9_-]{0,31}$")], AiReviewRule] | None,
        BeforeValidator(_no_null), Field(max_length=20)] = None


class HandoffBody(_Base):
    """D29: an AI reviewer hands a run to a person, saying why."""
    reason: str = Field(min_length=1, max_length=2000)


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


TYPE_PATTERN = "^[a-z][a-z0-9_-]{0,31}$"
# A ticket id-or-ref: a ULID, or a project key and a number (2.2). TYPE_PATTERN on the field itself would reject both.
LABEL_PATTERN = "^[a-z0-9][a-z0-9_-]{0,31}$"
PRIORITY_PATTERN = "^(urgent|high|medium|low)$"


def _metadata_ok(v: dict) -> dict:
    if len(json.dumps(v, separators=(",", ":")).encode("utf-8")) > 16384:
        raise ValueError("metadata is too large")
    return v


class TicketCreateBody(_Base):
    title: str = Field(min_length=1, max_length=200)
    acceptance_criteria: str = Field(min_length=1, max_length=20000)
    description: str = Field(default="", max_length=20000)
    type: str = Field(default="task", pattern=TYPE_PATTERN)
    priority: str = Field(default="medium", pattern=PRIORITY_PATTERN)
    parent_id: str | None = None
    due_at: datetime | None = None
    estimate: float | None = Field(default=None, ge=0)
    labels: Annotated[list[Annotated[str, Field(pattern=LABEL_PATTERN)]],
                      Field(max_length=20)] = []
    depends_on: Annotated[list[Annotated[str, Field(min_length=1)]],
                          Field(max_length=50)] = []
    assignee_agent_id: str | None = None
    machine_check_command: str | None = Field(default=None, min_length=1,
                                              max_length=4000)
    requires_verdict: bool | None = None
    min_tier: int | None = Field(default=None, ge=1, le=4)
    max_attempts: int | None = Field(default=None, ge=1, le=20)
    metadata: dict = Field(default_factory=dict)

    @field_validator("due_at")
    @classmethod
    def _tz_aware(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("due_at must be timezone-aware")
        return v

    @field_validator("metadata")
    @classmethod
    def _metadata(cls, v: dict) -> dict:
        return _metadata_ok(v)


class TicketPatchBody(_Base):
    title: Annotated[str | None, BeforeValidator(_no_null)] = Field(
        default=None, min_length=1, max_length=200)
    acceptance_criteria: Annotated[str | None, BeforeValidator(_no_null)] = Field(
        default=None, min_length=1, max_length=20000)
    description: Annotated[str | None, BeforeValidator(_no_null)] = Field(
        default=None, max_length=20000)
    type: Annotated[str | None, BeforeValidator(_no_null)] = Field(
        default=None, pattern=TYPE_PATTERN)
    priority: Annotated[str | None, BeforeValidator(_no_null)] = Field(
        default=None, pattern=PRIORITY_PATTERN)
    parent_id: str | None = None
    due_at: datetime | None = None
    estimate: float | None = Field(default=None, ge=0)
    labels: Annotated[
        list[Annotated[str, Field(pattern=LABEL_PATTERN)]] | None,
        BeforeValidator(_no_null)] = Field(default=None, max_length=20)
    depends_on: Annotated[
        list[Annotated[str, Field(min_length=1)]] | None,
        BeforeValidator(_no_null)] = Field(default=None, max_length=50)
    assignee_agent_id: str | None = None
    machine_check_command: str | None = Field(default=None, min_length=1,
                                              max_length=4000)
    requires_verdict: Annotated[bool | None, BeforeValidator(_no_null)] = None
    min_tier: Annotated[int | None, BeforeValidator(_no_null)] = Field(
        default=None, ge=1, le=4)
    max_attempts: Annotated[int | None, BeforeValidator(_no_null)] = Field(
        default=None, ge=1, le=20)
    metadata: Annotated[dict | None, BeforeValidator(_no_null)] = Field(
        default=None)

    @field_validator("due_at")
    @classmethod
    def _tz_aware(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("due_at must be timezone-aware")
        return v

    @field_validator("metadata")
    @classmethod
    def _metadata(cls, v: dict | None) -> dict | None:
        return v if v is None else _metadata_ok(v)


class CommentBody(_Base):
    body: str = Field(min_length=1, max_length=20000)

class EmptyBody(_Base):
    """5.5: claim, unblock, cancel and reopen send {}."""
    pass


class ClaimNextBody(_Base):
    """5.5: every field optional; {} is valid."""
    project_id: str | None = None
    type: str | None = Field(default=None, pattern=TYPE_PATTERN)
    min_tier_at_least: int | None = Field(default=None, ge=1, le=4)


class UsageTokens(_Base):
    """8.1: each member 0 or more, or absent."""
    input: int | None = Field(default=None, ge=0)
    output: int | None = Field(default=None, ge=0)
    cache_read: int | None = Field(default=None, ge=0)


class UsageBody(_Base):
    """8.1: every field optional; None means absent, not zero."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True,
                              protected_namespaces=())
    model_requested: str | None = Field(default=None, min_length=1)
    model_used: str | None = Field(default=None, min_length=1)
    parameters: dict | None = None
    tokens: UsageTokens | None = None
    latency_ms: int | None = Field(default=None, ge=0)
    rounds: int | None = Field(default=None, ge=0)
    inference_time_s: float | None = Field(default=None, ge=0)
    cost_reported_usd: float | None = Field(default=None, ge=0)
    generation_ids: list[str] | None = Field(default=None, max_length=500)

    @field_validator("parameters")
    @classmethod
    def _parameters(cls, v: dict | None) -> dict | None:
        return v if v is None else _params_ok(v)

    @field_validator("generation_ids")
    @classmethod
    def _generation_ids(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return v
        for entry in v:
            if len(entry) < 1:
                raise ValueError("generation ids are strings of 1 or more")
        return v


class HeartbeatBody(_Base):
    usage: UsageBody | None = None


class RunUsageBody(_Base):
    usage: UsageBody


class ReleaseBody(_Base):
    reason: str | None = Field(default=None, max_length=4000)
    usage: UsageBody | None = None


class BlockBody(_Base):
    reason: str = Field(min_length=1, max_length=4000)
    usage: UsageBody | None = None


class ArtifactItem(_Base):
    """2.10 line 188: each member a string of 1 to 2000 characters."""
    label: str = Field(min_length=1, max_length=2000)
    url: str = Field(min_length=1, max_length=2000)


class CompleteBody(_Base):
    """5.5 line 157: result_summary required; artifacts and usage or null."""
    result_summary: str = Field(min_length=1, max_length=20000)
    artifacts: list[ArtifactItem] | None = Field(default=None, max_length=20)
    usage: UsageBody | None = None
    confidence: float | None = Field(default=None, ge=0, le=100)


class FailBody(_Base):
    """5.5 line 158: error required; result_summary and usage or null."""
    error: str = Field(min_length=1, max_length=4000)
    result_summary: str | None = Field(default=None, min_length=1, max_length=20000)
    usage: UsageBody | None = None


class CheckResultBody(_Base):
    """5.6 line 206: exit_code a strict integer; output_tail or null."""
    exit_code: StrictInt
    output_tail: str | None = None


class VerdictBody(_Base):
    """5.6 line 207: passed a strict boolean; score 0 to 100 or absent
    (absent takes the run's confidence, D26); notes or null."""
    passed: StrictBool
    score: float | None = Field(default=None, ge=0, le=100)
    notes: str | None = Field(default=None, max_length=4000)
