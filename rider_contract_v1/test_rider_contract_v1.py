"""Comprehensive pytest suite for Shared Interface Contract v1 SDK (EXE-002)."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from exec_opt_core.craft_and_stack_gate import verify_state_machine_spec  # noqa: E402

from rider_contract_v1 import (  # noqa: E402
    ALL_STATE_MACHINES,
    CANDIDATE_STATE_MACHINE,
    AgentMessageRequest,
    CandidateRecord,
    FakeLLMProvider,
    HmacWebhookSigner,
    MemoryReplayStore,
    MockStationBookingClient,
    MockVaultClient,
    OutboxDispatcher,
    OutboxEventRecord,
    OutboxEventType,
    ResilientLLMRouter,
    StaffActor,
    StaffRole,
    VaultDetokenizeRequest,
    assert_valid_transition,
    create_candidate_token,
    create_ops_router,
    create_staff_jwt,
    decode_candidate_token,
    enforce_city_station_scope,
    mask_name,
    mask_phone,
    require_roles,
    scrub_pii_recursive,
)


def test_models_strict_extra_forbid_and_masks() -> None:
    cand = CandidateRecord(name_token="tok_name_abc", phone_token="tok_phone_xyz", birth_ym="1995-05")
    assert cand.status.value == "new"
    assert mask_phone("138-0013-8000") == "138****8000"
    assert mask_name("王伟明") == "王**"
    assert mask_name("李明") == "李*"

    with pytest.raises(ValidationError):
        AgentMessageRequest.model_validate({"text": "你好", "unexpected_field": 123})
    with pytest.raises(ValidationError):
        VaultDetokenizeRequest(token="tok_phone_1", reason=" ")


def test_jwt_rbac_and_abac_enforcement() -> None:
    app = FastAPI()
    app.include_router(create_ops_router("sdk-test"))

    @app.get("/api/v1/protected")
    def protected(
        city: str,
        station: str,
        actor: StaffActor = Depends(require_roles(StaffRole.RECRUITER, StaffRole.STATION_MANAGER, StaffRole.ADMIN)),
    ) -> dict[str, str]:
        enforce_city_station_scope(actor, target_city=city, target_station=station)
        return {"actor": actor.actor_id}

    client = TestClient(app)
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 200
    assert "service_uptime_seconds" in client.get("/metrics").text
    assert client.get("/api/v1/protected?city=shanghai&station=st1").status_code == 401

    sh_mgr = create_staff_jwt(
        actor_id="mgr1", role=StaffRole.STATION_MANAGER, city_scope=("shanghai",), station_scope=("st1",)
    )
    assert (
        client.get(
            "/api/v1/protected?city=shanghai&station=st1", headers={"Authorization": f"Bearer {sh_mgr}"}
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/v1/protected?city=beijing&station=st1", headers={"Authorization": f"Bearer {sh_mgr}"}
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/protected?city=shanghai&station=st2", headers={"Authorization": f"Bearer {sh_mgr}"}
        ).status_code
        == 403
    )

    auditor = create_staff_jwt(actor_id="aud1", role=StaffRole.AUDITOR, city_scope=("*",))
    assert (
        client.get(
            "/api/v1/protected?city=shanghai&station=st1", headers={"Authorization": f"Bearer {auditor}"}
        ).status_code
        == 403
    )

    ctok = create_candidate_token("sess_99")
    assert decode_candidate_token(ctok) == "sess_99"


def test_hmac_webhook_anti_replay_and_outbox_idempotency() -> None:
    signer = HmacWebhookSigner("super-secret-key")
    replay = MemoryReplayStore()
    dispatcher = OutboxDispatcher(signer, max_retries=3)
    ev = OutboxEventRecord(
        event_type=OutboxEventType.BOOKING_CREATED,
        aggregate_id="cand_1",
        payload={"station_id": "st_sh_pudong_01"},
    )
    attempts_seen = {"n": 0}

    def flaky_transport(body: bytes, headers: dict[str, str]) -> bool:
        attempts_seen["n"] += 1
        ok, msg = signer.verify(
            body,
            timestamp_header=headers["X-Webhook-Timestamp"],
            nonce_header=headers["X-Webhook-Nonce"],
            signature_header=headers["X-Webhook-Signature"],
            replay_store=replay,
        )
        assert ok, msg
        return attempts_seen["n"] >= 2

    res1 = dispatcher.dispatch(ev, flaky_transport)
    assert res1.delivered is True
    assert res1.attempts == 2

    # Idempotent replay on same event_id does zero extra deliveries
    res2 = dispatcher.dispatch(ev, flaky_transport)
    assert res2.delivered is True
    assert res2.idempotent_skip is True
    assert attempts_seen["n"] == 2

    # Tampered signature & expired timestamp fail closed
    body = b'{"x":1}'
    hdrs = signer.sign(body, timestamp=int(time.time()) - 600, nonce="n1")
    ok_old, _ = signer.verify(
        body,
        timestamp_header=hdrs["X-Webhook-Timestamp"],
        nonce_header=hdrs["X-Webhook-Nonce"],
        signature_header=hdrs["X-Webhook-Signature"],
    )
    assert ok_old is False


def test_llm_failover_mocks_pii_scrub_and_all_state_machines() -> None:
    router = ResilientLLMRouter(
        primary=FakeLLMProvider(fail_always=True, model="primary-v1"),
        backup=FakeLLMProvider(fail_always=False, model="backup-v1"),
    )
    reply, mode = router.chat([{"role": "user", "content": "您好"}], form_fallback=lambda: "表单模式")
    assert mode == "backup"
    assert "您好" in reply

    router_down = ResilientLLMRouter(
        primary=FakeLLMProvider(fail_always=True),
        backup=FakeLLMProvider(fail_always=True),
    )
    reply2, mode2 = router_down.chat([{"role": "user", "content": "hi"}], form_fallback=lambda: "表单模式降级")
    assert mode2 == "form_fallback"
    assert reply2 == "表单模式降级"

    vault = MockVaultClient()
    t = vault.tokenize("phone", "13800138000")
    assert t.masked == "138****8000"
    d = vault.detokenize(t.token, "面试电话确认", "rec_1")
    assert d.value == "13800138000"

    st_client = MockStationBookingClient()
    recs = st_client.recommend_stations("shanghai", "张江")
    assert len(recs) == 3

    scrubbed = scrub_pii_recursive({"note": "联系13800138000", "password": "abc", "nested": ["110101199001011234"]})
    raw_json = json.dumps(scrubbed, ensure_ascii=False)
    assert "13800138000" not in raw_json
    assert "110101199001011234" not in raw_json
    assert scrubbed["password"] == "[REDACTED]"

    for sm in ALL_STATE_MACHINES:
        audit = verify_state_machine_spec(sm)
        assert audit["passed"] is True, audit["errors"]
        assert audit["reachable_pct"] == 100.0

    assert_valid_transition(CANDIDATE_STATE_MACHINE, "new", "collecting")
    with pytest.raises(ValueError):
        assert_valid_transition(CANDIDATE_STATE_MACHINE, "new", "hired")
