"""Protocol-typed sibling service mocks conforming strictly to SIC-v1."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import uuid4

from .models import (
    BookingRecord,
    BookingStatus,
    StationRecord,
    VaultDetokenizeResponse,
    VaultTokenizeResponse,
    mask_name,
    mask_phone,
)


class VaultClientProtocol(Protocol):
    def tokenize(self, pii_type: str, value: str) -> VaultTokenizeResponse: ...
    def detokenize(self, token: str, reason: str, actor_id: str) -> VaultDetokenizeResponse: ...


class StationBookingProtocol(Protocol):
    def recommend_stations(self, city: str, area_text: str) -> list[dict[str, Any]]: ...
    def book_slot(self, candidate_id: str, station_id: str, slot_start: str) -> dict[str, Any]: ...


class AgentNotifyProtocol(Protocol):
    def notify_config_published(self, version: str, config_payload: dict[str, Any]) -> dict[str, Any]: ...


@dataclass
class MockVaultClient:
    """In-memory deterministic Vault mock for sibling tasks (Tasks 1, 2, 3, 4)."""

    _store: dict[str, tuple[str, str]] = field(default_factory=dict)
    audit_log: list[dict[str, Any]] = field(default_factory=list)

    def tokenize(self, pii_type: str, value: str) -> VaultTokenizeResponse:
        digest = hashlib.sha256(f"{pii_type}:{value}".encode()).hexdigest()[:12]
        token = f"tok_{pii_type}_{digest}"
        self._store[token] = (pii_type, value)
        masked = mask_phone(value) if pii_type == "phone" else (mask_name(value) if pii_type == "name" else "***")
        return VaultTokenizeResponse(token=token, masked=masked, key_version="mock-v1")

    def detokenize(self, token: str, reason: str, actor_id: str) -> VaultDetokenizeResponse:
        if not reason or len(reason.strip()) < 2:
            self.audit_log.append({"action": "detokenize_denied", "token": token, "actor_id": actor_id, "reason": ""})
            raise ValueError("查看完整个人信息必须填写理由")
        if token not in self._store:
            raise KeyError(f"unknown vault token: {token}")
        pii_type, val = self._store[token]
        aid = f"aud_{uuid4().hex[:10]}"
        self.audit_log.append(
            {"audit_id": aid, "action": "detokenize", "token": token, "actor_id": actor_id, "reason": reason}
        )
        masked = mask_phone(val) if pii_type == "phone" else (mask_name(val) if pii_type == "name" else "***")
        return VaultDetokenizeResponse(token=token, value=val, type=pii_type, masked=masked, audit_id=aid)


class MockStationBookingClient:
    """Deterministic station recommender & slot booking mock for Task 1 / Task 2."""

    def __init__(self) -> None:
        self.stations: list[StationRecord] = [
            StationRecord(
                id="st_sh_pudong_01", name="浦东张江配送站", city="shanghai", lat=31.2047, lng=121.5986, open_quota=12
            ),
            StationRecord(
                id="st_sh_xuhui_02", name="徐汇漕河泾配送站", city="shanghai", lat=31.1704, lng=121.4041, open_quota=8
            ),
            StationRecord(
                id="st_sh_minhang_03", name="闵行莘庄配送站", city="shanghai", lat=31.1112, lng=121.3852, open_quota=5
            ),
            StationRecord(
                id="st_hz_binjiang_01", name="滨江星光大道站", city="hangzhou", lat=30.2084, lng=120.2120, open_quota=10
            ),
        ]
        self.bookings: list[BookingRecord] = []

    def recommend_stations(self, city: str, area_text: str) -> list[dict[str, Any]]:
        c_low = (city or "shanghai").lower()
        matched = [s for s in self.stations if s.city == c_low and s.open_quota > 0] or self.stations
        ranked = sorted(
            matched,
            key=lambda s: (0 if any(tok in s.name for tok in (area_text or "").split()) else 1, -s.open_quota),
        )
        return [
            {
                "id": s.id,
                "name": s.name,
                "city": s.city,
                "distance_km": round(1.2 + idx * 1.4, 1),
                "open_quota": s.open_quota,
                "available_slots": ["明日 10:00", "明日 14:30", "后日 10:00"],
                "virtual_phone": "400-800-010" + str(idx + 1),
            }
            for idx, s in enumerate(ranked[:3])
        ]

    def book_slot(self, candidate_id: str, station_id: str, slot_start: str) -> dict[str, Any]:
        for s in self.stations:
            if s.id == station_id:
                if s.open_quota <= 0:
                    raise ValueError("站点可约名额已满")
                s.open_quota -= 1
                return {
                    "booking_id": str(uuid4()),
                    "candidate_id": candidate_id,
                    "station_id": s.id,
                    "station_name": s.name,
                    "slot_start": slot_start,
                    "status": BookingStatus.BOOKED.value,
                    "remaining_quota": s.open_quota,
                }
        raise KeyError(f"station not found: {station_id}")


@dataclass
class MockAgentConfigClient:
    """Mock receiver for Task 4 -> Task 1 config publish notifications."""

    received_versions: list[dict[str, Any]] = field(default_factory=list)

    def notify_config_published(self, version: str, config_payload: dict[str, Any]) -> dict[str, Any]:
        entry = {"version": version, "payload": config_payload}
        self.received_versions.append(entry)
        return {"accepted": True, "version": version}
