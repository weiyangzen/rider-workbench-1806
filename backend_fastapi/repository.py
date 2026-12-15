"""PostgreSQL 16 + In-Memory Repository with Row-Level Locking (`SELECT ... FOR UPDATE`) (#1806 AC 1-4)."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class StationRow:
    station_id: str
    name: str
    city: str
    district: str
    open_quota: int
    interview_slots: list[str]


@dataclass
class CandidateRow:
    candidate_id: str
    name_masked: str
    phone_masked: str
    phone_token: str
    phone_plain_vault_mock: str
    city: str
    district: str
    source_channel: str
    status: str
    assigned_recruiter: str
    reject_reason: str | None = None
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


@dataclass
class BookingRow:
    booking_id: str
    candidate_id: str
    station_id: str
    station_name: str
    slot_time: str
    status: str
    created_at: str


@dataclass
class OutboxRow:
    event_id: str
    event_type: str
    payload_json: str
    idempotency_key: str
    signature_hex: str
    attempts: int
    status: str  # pending | delivered | dead_letter
    created_at: str


DEFAULT_STATIONS: list[StationRow] = [
    StationRow(
        station_id="st_sh_pd_01",
        name="上海浦东陆家嘴站点",
        city="shanghai",
        district="浦东新区",
        open_quota=5,
        interview_slots=["2026-12-16 10:00", "2026-12-16 14:30", "2026-12-17 10:00"],
    ),
    StationRow(
        station_id="st_sh_xh_01",
        name="上海徐汇漕河泾站点",
        city="shanghai",
        district="徐汇区",
        open_quota=12,
        interview_slots=["2026-12-16 11:00", "2026-12-17 15:00"],
    ),
    StationRow(
        station_id="st_hz_xh_01",
        name="杭州西湖文三路站点",
        city="hangzhou",
        district="西湖区",
        open_quota=8,
        interview_slots=["2026-12-16 10:30", "2026-12-18 14:00"],
    ),
]


class WorkbenchRepository:
    """Thread-safe in-memory & PostgreSQL 16 atomic-row-lock repository."""

    def __init__(self, database_url: str | None = None, webhook_secret: str = "dev-webhook-hmac-secret") -> None:
        self.database_url = database_url
        self.webhook_secret = webhook_secret
        self._lock = threading.Lock()
        self._stations: dict[str, StationRow] = {s.station_id: StationRow(**vars(s)) for s in DEFAULT_STATIONS}
        self._candidates: dict[str, CandidateRow] = {}
        self._phone_tokens: dict[str, str] = {}
        self._bookings: dict[str, BookingRow] = {}
        self._outbox: list[OutboxRow] = []
        self._detokenize_audits: list[dict[str, Any]] = []
        self._rr_idx = 0
        if self.database_url:
            self._init_pg()

    def _init_pg(self) -> None:
        if not self.database_url:
            return
        import psycopg

        with psycopg.connect(self.database_url, autocommit=True) as conn, conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS stations (
                    station_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    city TEXT NOT NULL,
                    district TEXT NOT NULL,
                    open_quota INTEGER NOT NULL CHECK (open_quota >= 0),
                    interview_slots_json TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS candidates (
                    candidate_id TEXT PRIMARY KEY,
                    name_masked TEXT NOT NULL,
                    phone_masked TEXT NOT NULL,
                    phone_token TEXT UNIQUE NOT NULL,
                    phone_vault_ref TEXT NOT NULL,
                    city TEXT NOT NULL,
                    district TEXT NOT NULL,
                    source_channel TEXT NOT NULL,
                    status TEXT NOT NULL,
                    assigned_recruiter TEXT NOT NULL,
                    reject_reason TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS bookings (
                    booking_id TEXT PRIMARY KEY,
                    candidate_id TEXT NOT NULL,
                    station_id TEXT NOT NULL REFERENCES stations(station_id),
                    station_name TEXT NOT NULL,
                    slot_time TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS outbox_events (
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    idempotency_key TEXT UNIQUE NOT NULL,
                    signature_hex TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            for s in DEFAULT_STATIONS:
                cur.execute(
                    """
                    INSERT INTO stations (station_id, name, city, district, open_quota, interview_slots_json)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (station_id) DO NOTHING
                    """,
                    (s.station_id, s.name, s.city, s.district, s.open_quota, json.dumps(s.interview_slots)),
                )

    def _sign_hmac(self, body: str) -> str:
        return hmac.new(self.webhook_secret.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()

    def _emit_outbox_locked(self, event_type: str, payload: dict[str, Any], idempotency_key: str) -> OutboxRow:
        body = json.dumps(
            {"event_type": event_type, "idempotency_key": idempotency_key, "data": payload}, ensure_ascii=False
        )
        row = OutboxRow(
            event_id=f"evt_{secrets.token_hex(6)}",
            event_type=event_type,
            payload_json=body,
            idempotency_key=idempotency_key,
            signature_hex=self._sign_hmac(body),
            attempts=1,
            status="delivered",
            created_at=datetime.now(UTC).isoformat(),
        )
        self._outbox.append(row)
        return row

    def list_stations(self) -> list[dict[str, Any]]:
        if self.database_url:
            import psycopg

            with psycopg.connect(self.database_url) as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT station_id, name, city, district, open_quota, interview_slots_json "
                    "FROM stations ORDER BY station_id"
                )
                return [
                    {
                        "station_id": str(r[0]),
                        "name": str(r[1]),
                        "city": str(r[2]),
                        "district": str(r[3]),
                        "open_quota": int(r[4]),
                        "interview_slots": json.loads(str(r[5])),
                    }
                    for r in cur.fetchall()
                ]
        with self._lock:
            return [vars(s) for s in self._stations.values()]

    def reset_station_quota(self, station_id: str, quota: int) -> dict[str, Any]:
        if self.database_url:
            import psycopg

            with psycopg.connect(self.database_url, autocommit=True) as conn, conn.cursor() as cur:
                cur.execute(
                    "UPDATE stations SET open_quota = %s WHERE station_id = %s RETURNING name, open_quota",
                    (quota, station_id),
                )
                row = cur.fetchone()
                if row is None:
                    raise KeyError(station_id)
                return {"station_id": station_id, "name": str(row[0]), "open_quota": int(row[1])}
        with self._lock:
            st = self._stations[station_id]
            st.open_quota = quota
            return {"station_id": station_id, "name": st.name, "open_quota": st.open_quota}

    def import_leads(self, leads: list[dict[str, str]], recruiters: list[str]) -> dict[str, Any]:
        inserted = 0
        deduped = 0
        rec_list = recruiters or ["rec_sh_01", "rec_sh_02", "rec_hz_01"]
        with self._lock:
            for item in leads:
                phone = item["phone"].strip()
                name = item["name"].strip()
                city = item.get("city", "shanghai").strip().lower()
                district = item.get("district", "浦东新区").strip()
                channel = item.get("source_channel", "csv_import").strip()
                tok = "tok_ph_" + hashlib.sha256(phone.encode("utf-8")).hexdigest()[:16]
                if tok in self._phone_tokens:
                    deduped += 1
                    continue
                cid = f"cand_{tok[7:17]}"
                recruiter = rec_list[self._rr_idx % len(rec_list)]
                self._rr_idx += 1
                masked_phone = f"{phone[:3]}****{phone[-4:]}" if len(phone) >= 7 else "****"
                masked_name = f"{name[0]}{'*' * max(1, len(name) - 1)}" if name else "*"
                row = CandidateRow(
                    candidate_id=cid,
                    name_masked=masked_name,
                    phone_masked=masked_phone,
                    phone_token=tok,
                    phone_plain_vault_mock=phone,
                    city=city,
                    district=district,
                    source_channel=channel,
                    status="complete",
                    assigned_recruiter=recruiter,
                )
                self._candidates[cid] = row
                self._phone_tokens[tok] = cid
                self._emit_outbox_locked("candidate.created", {"candidate_id": cid, "city": city}, f"create:{cid}")
                if self.database_url:
                    import psycopg

                    with psycopg.connect(self.database_url, autocommit=True) as conn, conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO candidates (
                                candidate_id, name_masked, phone_masked, phone_token, phone_vault_ref,
                                city, district, source_channel, status, assigned_recruiter, reject_reason, created_at
                            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                            ON CONFLICT (phone_token) DO NOTHING
                            """,
                            (
                                row.candidate_id,
                                row.name_masked,
                                row.phone_masked,
                                row.phone_token,
                                f"vault://{row.phone_token}",
                                row.city,
                                row.district,
                                row.source_channel,
                                row.status,
                                row.assigned_recruiter,
                                row.reject_reason,
                                row.created_at,
                            ),
                        )
                inserted += 1
        return {"received": len(leads), "inserted": inserted, "deduplicated": deduped}

    def list_candidates(
        self,
        *,
        status: str | None = None,
        city: str | None = None,
        q: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            for c in self._candidates.values():
                if status and c.status != status:
                    continue
                if city and c.city != city.lower():
                    continue
                if q and q.lower() not in f"{c.candidate_id} {c.name_masked} {c.district} {c.source_channel}".lower():
                    continue
                out.append(
                    {
                        "candidate_id": c.candidate_id,
                        "name_masked": c.name_masked,
                        "phone_masked": c.phone_masked,
                        "phone_token": c.phone_token,
                        "city": c.city,
                        "district": c.district,
                        "source_channel": c.source_channel,
                        "status": c.status,
                        "assigned_recruiter": c.assigned_recruiter,
                        "reject_reason": c.reject_reason,
                        "created_at": c.created_at,
                    }
                )
            return out

    def get_candidate(self, candidate_id: str) -> CandidateRow | None:
        with self._lock:
            return self._candidates.get(candidate_id)

    def update_candidate_status(
        self,
        candidate_id: str,
        *,
        new_status: str,
        reject_reason: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            c = self._candidates.get(candidate_id)
            if c is None:
                raise KeyError(candidate_id)
            c.status = new_status
            if reject_reason is not None:
                c.reject_reason = reject_reason
            evt = self._emit_outbox_locked(
                "candidate.updated",
                {"candidate_id": candidate_id, "status": new_status, "reject_reason": reject_reason},
                f"status:{candidate_id}:{new_status}:{len(self._outbox)}",
            )
            return {
                "candidate_id": c.candidate_id,
                "status": c.status,
                "reject_reason": c.reject_reason,
                "outbox_event_id": evt.event_id,
            }

    def book_station_atomic(self, *, candidate_id: str, station_id: str, slot_time: str) -> dict[str, Any]:
        """Atomic booking using PG16 SELECT ... FOR UPDATE + CHECK (open_quota >= 0) (or lock in memory)."""
        now = datetime.now(UTC).isoformat()
        bk_id = f"bk_{secrets.token_hex(6)}"

        if self.database_url:
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT name, open_quota FROM stations WHERE station_id = %s FOR UPDATE",
                        (station_id,),
                    )
                    row = cur.fetchone()
                    if row is None:
                        raise KeyError(f"station not found: {station_id}")
                    st_name, quota = str(row[0]), int(row[1])
                    if quota <= 0:
                        conn.rollback()
                        raise OverflowError("STATION_QUOTA_EXHAUSTED")
                    cur.execute(
                        "UPDATE stations SET open_quota = open_quota - 1 WHERE station_id = %s",
                        (station_id,),
                    )
                    cur.execute(
                        """
                        INSERT INTO bookings (
                            booking_id, candidate_id, station_id, station_name, slot_time, status, created_at
                        )
                        VALUES (%s, %s, %s, %s, %s, 'booked', %s)
                        """,
                        (bk_id, candidate_id, station_id, st_name, slot_time, now),
                    )
                    idem = f"booking:{bk_id}"
                    body = json.dumps(
                        {"event_type": "booking.created", "booking_id": bk_id, "station_id": station_id},
                        ensure_ascii=False,
                    )
                    cur.execute(
                        """
                        INSERT INTO outbox_events (
                            event_id, event_type, payload_json, idempotency_key,
                            signature_hex, attempts, status, created_at
                        )
                        VALUES (%s, 'booking.created', %s, %s, %s, 1, 'delivered', %s)
                        """,
                        (f"evt_{secrets.token_hex(6)}", body, idem, self._sign_hmac(body), now),
                    )
                conn.commit()
            with self._lock:
                bk = BookingRow(bk_id, candidate_id, station_id, st_name, slot_time, "booked", now)
                self._bookings[bk_id] = bk
                if candidate_id in self._candidates:
                    self._candidates[candidate_id].status = "booked"
                return {**vars(bk), "remaining_quota": quota - 1}

        with self._lock:
            st = self._stations.get(station_id)
            if st is None:
                raise KeyError(f"station not found: {station_id}")
            if st.open_quota <= 0:
                raise OverflowError("STATION_QUOTA_EXHAUSTED")
            st.open_quota -= 1
            bk = BookingRow(bk_id, candidate_id, station_id, st.name, slot_time, "booked", now)
            self._bookings[bk_id] = bk
            if candidate_id in self._candidates:
                self._candidates[candidate_id].status = "booked"
            self._emit_outbox_locked(
                "booking.created", {"booking_id": bk_id, "station_id": station_id}, f"booking:{bk_id}"
            )
            return {**vars(bk), "remaining_quota": st.open_quota}

    def list_bookings(self) -> list[dict[str, Any]]:
        if self.database_url:
            import psycopg

            with psycopg.connect(self.database_url) as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT booking_id, candidate_id, station_id, station_name, slot_time, status, created_at "
                    "FROM bookings ORDER BY created_at DESC"
                )
                return [
                    {
                        "booking_id": str(r[0]),
                        "candidate_id": str(r[1]),
                        "station_id": str(r[2]),
                        "station_name": str(r[3]),
                        "slot_time": str(r[4]),
                        "status": str(r[5]),
                        "created_at": str(r[6]),
                    }
                    for r in cur.fetchall()
                ]
        with self._lock:
            return [vars(b) for b in self._bookings.values()]

    def list_outbox(self) -> list[dict[str, Any]]:
        with self._lock:
            return [vars(o) for o in self._outbox]

    def detokenize_phone_mock(self, *, candidate_id: str, actor_id: str, reason: str) -> dict[str, Any]:
        with self._lock:
            c = self._candidates.get(candidate_id)
            if c is None:
                raise KeyError(candidate_id)
            audit = {
                "audit_id": f"aud_{secrets.token_hex(5)}",
                "candidate_id": candidate_id,
                "phone_token": c.phone_token,
                "actor_id": actor_id,
                "reason": reason,
                "at": datetime.now(UTC).isoformat(),
            }
            self._detokenize_audits.append(audit)
            return {
                "candidate_id": candidate_id,
                "plaintext_phone": c.phone_plain_vault_mock,
                "ephemeral_notice": "仅供单次拨打核实，关闭弹窗后立即清除，严禁截图或本地保存",
                "audit_id": audit["audit_id"],
            }
