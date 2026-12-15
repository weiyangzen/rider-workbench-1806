"""Unit & 100% State-Pair Exhaustive Tests for Task 3 (#1806): Workbench Service."""

from __future__ import annotations

import hashlib
import hmac
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

TASK_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = TASK_ROOT.parents[1] if len(TASK_ROOT.parents) >= 2 else TASK_ROOT
for _p in (str(TASK_ROOT), str(REPO_ROOT / "platform")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from rider_contract_v1 import CANDIDATE_STATE_MACHINE, assert_valid_transition  # noqa: E402

from backend_fastapi.app import create_app  # noqa: E402
from backend_fastapi.repository import WorkbenchRepository  # noqa: E402


def _hdr(client: TestClient) -> dict[str, str]:
    tok = client.post("/api/v1/auth/demo-token").json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def test_ac1_import_100_leads_with_dedup_and_assignment() -> None:
    repo = WorkbenchRepository(database_url=None)
    client = TestClient(create_app(repo))
    hdr = _hdr(client)

    leads = [
        {
            "name": f"批量线索{i}",
            "phone": f"1397777{i % 90:04d}",  # 10 intentional duplicates out of 100!
            "city": "shanghai",
            "district": "浦东新区",
            "source_channel": "batch_excel",
        }
        for i in range(100)
    ]
    resp = client.post("/api/v1/leads/import", headers=hdr, json={"leads": leads})
    assert resp.status_code == 200
    body = resp.json()
    assert body["received"] == 100
    assert body["inserted"] == 90
    assert body["deduplicated"] == 10


def test_ac2_exhaustive_100pct_candidate_state_pairs() -> None:
    states = CANDIDATE_STATE_MACHINE["states"]
    valid_pairs = {(u, v) for u, v in CANDIDATE_STATE_MACHINE["valid_transitions"]}
    checked = 0
    for src in states:
        for dst in states:
            checked += 1
            if (src, dst) in valid_pairs:
                assert_valid_transition(CANDIDATE_STATE_MACHINE, src, dst)
            else:
                try:
                    assert_valid_transition(CANDIDATE_STATE_MACHINE, src, dst)
                    raise AssertionError(f"Expected forbidden transition ({src} -> {dst}) to raise")
                except ValueError:
                    pass
    assert checked == len(states) * len(states) == 64


def test_ac3_50_concurrent_bookings_vs_5_quota_zero_oversell() -> None:
    repo = WorkbenchRepository(database_url=None)
    client = TestClient(create_app(repo))
    hdr = _hdr(client)
    assert (
        client.post("/api/v1/stations/st_sh_pd_01/reset-quota", headers=hdr, json={"open_quota": 5}).status_code == 200
    )

    def _attempt(idx: int) -> int:
        r = client.post(
            "/api/v1/bookings",
            headers=hdr,
            json={"candidate_id": f"race_cand_{idx}", "station_id": "st_sh_pd_01", "slot_time": "2026-12-16 10:00"},
        )
        return int(r.status_code)

    with ThreadPoolExecutor(max_workers=20) as pool:
        codes = list(pool.map(_attempt, range(50)))

    assert codes.count(200) == 5, f"Expected exact 5 bookings, got {codes.count(200)}"
    assert codes.count(409) == 45, f"Expected exact 45 conflicts, got {codes.count(409)}"
    st = next(
        s for s in client.get("/api/v1/stations", headers=hdr).json()["stations"] if s["station_id"] == "st_sh_pd_01"
    )
    assert st["open_quota"] == 0


def test_ac4_ac5_outbox_hmac_detokenize_and_mandatory_reject_reason() -> None:
    repo = WorkbenchRepository(database_url=None, webhook_secret="test-secret-hmac")
    client = TestClient(create_app(repo))
    hdr = _hdr(client)
    cand = client.get("/api/v1/candidates", headers=hdr).json()["items"][0]
    cid = cand["candidate_id"]
    assert "****" in cand["phone_masked"]

    # Reject without reason -> 400
    assert (
        client.post(f"/api/v1/candidates/{cid}/transition", headers=hdr, json={"target_status": "rejected"}).status_code
        == 400
    )
    # Reject with valid reason -> 200 + HMAC signed outbox event
    r_rej = client.post(
        f"/api/v1/candidates/{cid}/transition",
        headers=hdr,
        json={"target_status": "rejected", "reject_reason": "候选人暂不考虑外卖配送岗位"},
    )
    assert r_rej.status_code == 200

    # Detokenize requires >= 4 char reason
    assert (
        client.post(f"/api/v1/candidates/{cid}/detokenize-phone", headers=hdr, json={"reason": "查"}).status_code == 422
    )
    r_det = client.post(
        f"/api/v1/candidates/{cid}/detokenize-phone",
        headers=hdr,
        json={"reason": "电话确认面试时间"},
    )
    assert r_det.status_code == 200
    assert len(r_det.json()["plaintext_phone"]) == 11

    # Verify HMAC-SHA256 signature on outbox event
    events = client.get("/api/v1/outbox", headers=hdr).json()["events"]
    assert len(events) >= 1
    ev = events[-1]
    expected_sig = hmac.new(b"test-secret-hmac", ev["payload_json"].encode("utf-8"), hashlib.sha256).hexdigest()
    assert hmac.compare_digest(ev["signature_hex"], expected_sig)
