"""Outbox + HMAC-SHA256 Webhook Signer/Verifier with Anti-Replay & Idempotent Retries."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol
from uuid import uuid4

from .models import OutboxEventRecord


class ReplayStoreProtocol(Protocol):
    def seen_or_mark(self, key: str, ttl_seconds: int = 600) -> bool:
        """Return True if key was already processed; otherwise mark and return False."""
        ...


class MemoryReplayStore:
    def __init__(self) -> None:
        self._seen: dict[str, float] = {}

    def seen_or_mark(self, key: str, ttl_seconds: int = 600) -> bool:
        now = time.time()
        expired = [k for k, exp in self._seen.items() if exp <= now]
        for k in expired:
            del self._seen[k]
        if key in self._seen:
            return True
        self._seen[key] = now + ttl_seconds
        return False


class HmacWebhookSigner:
    """Constant-time HMAC-SHA256 webhook signer & anti-replay verifier (SEC-03, SEC-04)."""

    def __init__(self, secret: str, max_skew_seconds: int = 300) -> None:
        self._secret = secret.encode("utf-8")
        self.max_skew_seconds = max_skew_seconds

    def sign(self, body_bytes: bytes, *, timestamp: int | None = None, nonce: str | None = None) -> dict[str, str]:
        ts = int(timestamp if timestamp is not None else time.time())
        nc = nonce or uuid4().hex
        msg = f"{ts}.{nc}.".encode() + body_bytes
        digest = hmac.new(self._secret, msg, hashlib.sha256).hexdigest()
        return {
            "X-Webhook-Timestamp": str(ts),
            "X-Webhook-Nonce": nc,
            "X-Webhook-Signature": f"sha256={digest}",
        }

    def verify(
        self,
        body_bytes: bytes,
        *,
        timestamp_header: str,
        nonce_header: str,
        signature_header: str,
        replay_store: ReplayStoreProtocol | None = None,
        now_ts: int | None = None,
    ) -> tuple[bool, str]:
        try:
            ts = int(timestamp_header)
        except ValueError:
            return False, "invalid timestamp header"
        cur = int(now_ts if now_ts is not None else time.time())
        if abs(cur - ts) > self.max_skew_seconds:
            return False, f"timestamp skew exceeded ({abs(cur - ts)}s > {self.max_skew_seconds}s)"
        if not nonce_header.strip():
            return False, "missing nonce header"
        expected = self.sign(body_bytes, timestamp=ts, nonce=nonce_header)["X-Webhook-Signature"]
        if not hmac.compare_digest(expected, signature_header.strip()):
            return False, "signature mismatch"
        if replay_store is not None and replay_store.seen_or_mark(f"{ts}:{nonce_header}", ttl_seconds=600):
            return False, "duplicate replay nonce"
        return True, "ok"


@dataclass
class WebhookDeliveryResult:
    event_id: str
    delivered: bool
    attempts: int
    idempotent_skip: bool = False
    last_error: str | None = None
    headers: dict[str, str] = field(default_factory=dict)


class OutboxDispatcher:
    """Reliable idempotent Outbox dispatcher with bounded retries and HMAC signing."""

    def __init__(
        self,
        signer: HmacWebhookSigner,
        *,
        max_retries: int = 3,
    ) -> None:
        self.signer = signer
        self.max_retries = max_retries
        self._delivered_ids: set[str] = set()

    def dispatch(
        self,
        event: OutboxEventRecord,
        transport: Callable[[bytes, dict[str, str]], bool],
    ) -> WebhookDeliveryResult:
        eid = str(event.event_id)
        if eid in self._delivered_ids:
            return WebhookDeliveryResult(event_id=eid, delivered=True, attempts=0, idempotent_skip=True)
        body = json.dumps(event.model_dump(mode="json"), sort_keys=True, ensure_ascii=False).encode("utf-8")
        last_err: str | None = None
        for attempt in range(1, self.max_retries + 1):
            headers = self.signer.sign(body)
            headers["X-Idempotency-Key"] = eid
            headers["X-Event-Type"] = event.event_type.value
            try:
                if transport(body, headers):
                    self._delivered_ids.add(eid)
                    return WebhookDeliveryResult(event_id=eid, delivered=True, attempts=attempt, headers=headers)
                last_err = f"attempt {attempt} returned False"
            except Exception as exc:  # noqa: BLE001
                last_err = f"attempt {attempt} raised {exc}"
        return WebhookDeliveryResult(event_id=eid, delivered=False, attempts=self.max_retries, last_error=last_err)
