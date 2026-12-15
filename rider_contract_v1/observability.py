"""Structured JSON observability, recursive PII log scrubbing, and /healthz /readyz /metrics."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Response

PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)[\s\-]?(\d{4})[\s\-]?(\d{4})(?!\d)")
ID_CARD_RE = re.compile(r"(?<!\d)(\d{6})(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)")
BANK_RE = re.compile(r"(?<!\d)(\d{4})[\s\-]?\d{8,12}[\s\-]?(\d{4})(?!\d)")
SENSITIVE_KEYS = {"password", "secret", "token", "authorization", "api_key", "phone", "id_card", "bank_card"}


def scrub_text(text: str) -> str:
    out = PHONE_RE.sub(r"\1****\3", text)
    out = ID_CARD_RE.sub("[ID_REDACTED]", out)
    out = BANK_RE.sub(r"\1********\2", out)
    return out


def scrub_pii_recursive(obj: Any) -> Any:
    if isinstance(obj, str):
        return scrub_text(obj)
    if isinstance(obj, list):
        return [scrub_pii_recursive(item) for item in obj]
    if isinstance(obj, tuple):
        return [scrub_pii_recursive(item) for item in obj]
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(sk in kl for sk in SENSITIVE_KEYS) and not kl.endswith("_token"):
                cleaned[str(k)] = "[REDACTED]"
            else:
                cleaned[str(k)] = scrub_pii_recursive(v)
        return cleaned
    return obj


def emit_structured_log(
    *,
    service: str,
    level: str,
    event: str,
    request_id: str | None = None,
    actor_id: str | None = None,
    latency_ms: float | None = None,
    extra: dict[str, Any] | None = None,
) -> str:
    record: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "level": level.upper(),
        "service": service,
        "event": event,
        "request_id": request_id,
        "actor_id": actor_id,
        "latency_ms": latency_ms,
        "extra": scrub_pii_recursive(extra or {}),
    }
    return json.dumps(record, ensure_ascii=False, sort_keys=True)


def create_ops_router(
    service_name: str,
    *,
    readiness_check: Callable[[], tuple[bool, str]] | None = None,
) -> APIRouter:
    router = APIRouter(tags=["operations"])
    started_at = time.time()
    counters = {"health_checks": 0, "ready_checks": 0}

    @router.get("/healthz")
    def healthz() -> dict[str, object]:
        counters["health_checks"] += 1
        return {
            "status": "ok",
            "service": service_name,
            "uptime_seconds": round(time.time() - started_at, 2),
        }

    @router.get("/readyz")
    def readyz(response: Response) -> dict[str, object]:
        counters["ready_checks"] += 1
        if readiness_check is None:
            return {"status": "ready", "service": service_name, "detail": "ok"}
        ok, detail = readiness_check()
        if not ok:
            response.status_code = 503
            return {"status": "not_ready", "service": service_name, "detail": detail}
        return {"status": "ready", "service": service_name, "detail": detail}

    @router.get("/metrics")
    def metrics() -> Response:
        uptime = round(time.time() - started_at, 2)
        body = (
            f"# HELP service_uptime_seconds Service uptime in seconds\n"
            f"# TYPE service_uptime_seconds gauge\n"
            f'service_uptime_seconds{{service="{service_name}"}} {uptime}\n'
            f"# HELP service_health_checks_total Total healthz requests\n"
            f"# TYPE service_health_checks_total counter\n"
            f'service_health_checks_total{{service="{service_name}"}} {counters["health_checks"]}\n'
        )
        return Response(content=body, media_type="text/plain; version=0.0.4")

    return router
