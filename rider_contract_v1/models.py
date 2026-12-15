"""Canonical Pydantic v2 models and masking helpers for Rider Recruitment Shared Interface Contract v1."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class JobType(StrEnum):
    FULLTIME = "fulltime"
    PARTTIME = "parttime"
    UNDECIDED = "undecided"


class HealthCertStatus(StrEnum):
    NONE = "none"
    HOLDING = "holding"
    PROCESSING = "processing"
    UNKNOWN = "unknown"


class CandidateStatus(StrEnum):
    NEW = "new"
    COLLECTING = "collecting"
    COMPLETE = "complete"
    BOOKED = "booked"
    INTERVIEWED = "interviewed"
    HIRED = "hired"
    REJECTED = "rejected"
    HANDOFF = "handoff"


class BookingStatus(StrEnum):
    BOOKED = "booked"
    CANCELLED = "cancelled"
    DONE = "done"
    NO_SHOW = "no_show"


class AgentAction(StrEnum):
    SHOW_STATIONS = "show_stations"
    BOOKING_CONFIRMED = "booking_confirmed"
    HANDOFF = "handoff"
    END_MINOR = "end_minor"


class OutboxEventType(StrEnum):
    CANDIDATE_CREATED = "candidate.created"
    CANDIDATE_UPDATED = "candidate.updated"
    CANDIDATE_COMPLETED = "candidate.completed"
    BOOKING_CREATED = "booking.created"
    BOOKING_CANCELLED = "booking.cancelled"
    HANDOFF_REQUESTED = "handoff.requested"


class StaffRole(StrEnum):
    RECRUITER = "recruiter"
    STATION_MANAGER = "station_manager"
    OPERATOR = "operator"
    ADMIN = "admin"
    AUDITOR = "auditor"


class ErrorEnvelope(StrictModel):
    code: str = Field(..., min_length=2, max_length=64)
    message: str = Field(..., min_length=1, max_length=512)
    request_id: str | None = Field(default=None, max_length=64)


class CandidateRecord(StrictModel):
    id: UUID = Field(default_factory=uuid4)
    name_token: str = Field(..., min_length=1, max_length=128)
    phone_token: str = Field(..., min_length=1, max_length=128)
    birth_ym: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    area_text: str | None = Field(default=None, max_length=128)
    job_type: JobType = Field(default=JobType.UNDECIDED)
    has_ebike: bool | None = None
    start_text: str | None = Field(default=None, max_length=64)
    experience_text: str | None = Field(default=None, max_length=128)
    health_cert: HealthCertStatus = Field(default=HealthCertStatus.UNKNOWN)
    source_channel: str = Field(default="direct", min_length=1, max_length=64)
    station_id: str | None = Field(default=None, max_length=64)
    status: CandidateStatus = Field(default=CandidateStatus.NEW)
    consent_version: str | None = Field(default=None, max_length=32)
    consent_at: datetime | None = None
    retention_until: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class StationRecord(StrictModel):
    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
    city: str = Field(default="shanghai", min_length=1, max_length=64)
    lat: float = Field(..., ge=-90.0, le=90.0)
    lng: float = Field(..., ge=-180.0, le=180.0)
    open_quota: int = Field(..., ge=0)


class BookingRecord(StrictModel):
    id: UUID = Field(default_factory=uuid4)
    candidate_id: UUID
    station_id: str = Field(..., min_length=1, max_length=64)
    slot_start: datetime
    status: BookingStatus = Field(default=BookingStatus.BOOKED)


class OutboxEventRecord(StrictModel):
    event_id: UUID = Field(default_factory=uuid4)
    event_type: OutboxEventType
    aggregate_id: str = Field(..., min_length=1, max_length=64)
    payload: dict[str, object]
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class AgentSessionCreateRequest(StrictModel):
    source_channel: str = Field(default="poster_qr", min_length=1, max_length=64)
    city: str = Field(default="shanghai", min_length=1, max_length=64)
    consent_version: str | None = Field(default=None, max_length=32)
    consent_at: datetime | None = None


class AgentSessionCreateResponse(StrictModel):
    session_id: str
    candidate_token: str | None = None


class AgentMessageRequest(StrictModel):
    text: str = Field(..., min_length=1, max_length=2000)


class AgentProgressField(StrictModel):
    key: str
    label: str
    collected: bool
    value: object | None = None


class AgentProgress(StrictModel):
    done: int = Field(..., ge=0, le=7)
    total: int = Field(default=7, ge=1, le=7)
    fields: list[AgentProgressField] = Field(default_factory=list)


class AgentMessageResponse(StrictModel):
    reply: str
    quick_replies: list[str] = Field(default_factory=list)
    progress: AgentProgress
    actions: list[AgentAction] = Field(default_factory=list)
    citations: list[dict[str, str]] = Field(default_factory=list)
    fallback_mode: str = Field(default="llm")


class VaultTokenizeRequest(StrictModel):
    type: str = Field(..., pattern=r"^(phone|name|id_card|bank_card|address)$")
    value: str = Field(..., min_length=1, max_length=256)


class VaultTokenizeResponse(StrictModel):
    token: str
    masked: str
    key_version: str = Field(default="v1")


class VaultDetokenizeRequest(StrictModel):
    token: str = Field(..., min_length=4, max_length=128)
    reason: str = Field(..., min_length=2, max_length=256)
    approval_id: str | None = Field(default=None, max_length=64)

    @field_validator("reason")
    @classmethod
    def _non_blank_reason(cls, v: str) -> str:
        if len(v.strip()) < 2:
            raise ValueError("查看明文必须填写有效理由")
        return v.strip()


class VaultDetokenizeResponse(StrictModel):
    token: str
    value: str
    type: str
    masked: str
    audit_id: str


def mask_phone(raw_phone: str) -> str:
    """Mask mobile number per SIC-v1: 138****8000."""
    digits = re.sub(r"\D+", "", raw_phone or "")
    if len(digits) == 11:
        return f"{digits[:3]}****{digits[-4:]}"
    if len(digits) >= 7:
        return f"{digits[:3]}****{digits[-2:]}"
    return "****"


def mask_name(raw_name: str) -> str:
    """Mask personal name per SIC-v1: 王** (keep first char)."""
    cleaned = (raw_name or "").strip()
    if not cleaned:
        return "**"
    if len(cleaned) == 1:
        return f"{cleaned}*"
    if len(cleaned) == 2:
        return f"{cleaned[0]}*"
    return f"{cleaned[0]}{'*' * (len(cleaned) - 1)}"
