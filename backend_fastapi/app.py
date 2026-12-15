"""FastAPI ASGI Application for Task 3 (#1806): Recruitment Workbench & Core Business Service."""

from __future__ import annotations

import csv
import io
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field

TASK_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = TASK_ROOT.parents[1] if len(TASK_ROOT.parents) >= 2 else TASK_ROOT
for _p in (str(TASK_ROOT), str(REPO_ROOT / "platform")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from rider_contract_v1 import (  # noqa: E402
    CANDIDATE_STATE_MACHINE,
    StaffActor,
    StaffRole,
    assert_valid_transition,
    create_ops_router,
    create_staff_jwt,
    require_staff_actor,
)

from backend_fastapi.repository import WorkbenchRepository  # noqa: E402


class LeadItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=64)
    phone: str = Field(..., min_length=7, max_length=24)
    city: str = Field(default="shanghai", min_length=2, max_length=64)
    district: str = Field(default="浦东新区", min_length=2, max_length=64)
    source_channel: str = Field(default="boss_zhipin", min_length=2, max_length=64)


class LeadBatchImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    leads: list[LeadItem] = Field(..., min_length=1, max_length=500)


class StatusTransitionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_status: str = Field(..., min_length=2, max_length=32)
    reject_reason: str | None = Field(default=None, max_length=300)


class AtomicBookBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_id: str = Field(..., min_length=2, max_length=64)
    station_id: str = Field(..., min_length=2, max_length=64)
    slot_time: str = Field(default="2026-12-16 10:00", min_length=4, max_length=64)


class DetokenizeViewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(..., min_length=4, max_length=256)


class ResetQuotaBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    open_quota: int = Field(..., ge=0, le=500)


def seed_initial_demo_leads(repo: WorkbenchRepository) -> None:
    if repo.list_candidates():
        return
    channels = ["boss_zhipin", "kuaishou_ad", "douyin_live", "station_qr", "referral"]
    districts = ["浦东新区", "徐汇区", "闵行区", "西湖区"]
    surnames = ["陈志强", "王建国", "李明华", "张伟", "周文涛", "赵晓峰", "刘海洋", "孙立军"]
    demo = [
        {
            "name": surnames[i % len(surnames)],
            "phone": f"1381234{5000 + i:04d}",
            "city": "hangzhou" if i % 4 == 3 else "shanghai",
            "district": districts[i % 4],
            "source_channel": channels[i % 5],
        }
        for i in range(1, 25)
    ]
    repo.import_leads(demo, ["rec_sh_01", "rec_sh_02", "rec_hz_01"])


def create_app(repo: WorkbenchRepository | None = None) -> FastAPI:
    db_url = os.getenv("DATABASE_URL") or None
    store = repo if repo is not None else WorkbenchRepository(database_url=db_url)
    seed_initial_demo_leads(store)

    app = FastAPI(
        title="骑手招聘工作台与业务服务（任务 3 / #1806）",
        version="1.0.0",
        description="支持 100 线索导入去重、全状态对校验、PG16 行锁零超卖预约、HMAC Outbox Webhook 与一次性脱敏查看。",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.repo = store
    app.include_router(create_ops_router("rider-workbench-service"))

    @app.post("/api/v1/auth/demo-token", tags=["auth"])
    def issue_demo_token() -> dict[str, Any]:
        tok = create_staff_jwt(
            actor_id="staff_zm_102",
            display_name="张明",
            employee_no="EMP102",
            role=StaffRole.RECRUITER,
            city_scope=("shanghai", "hangzhou"),
            station_scope=("*",),
        )
        return {
            "access_token": tok,
            "staff": {
                "display_name": "张明",
                "employee_no": "EMP102",
                "role": "recruiter",
                "watermark": f"张明 · EMP102 · {datetime.now(UTC).date().isoformat()}",
            },
        }

    @app.post("/api/v1/leads/import", tags=["leads"])
    def import_leads_json(
        body: LeadBatchImportBody, _actor: StaffActor = Depends(require_staff_actor)
    ) -> dict[str, Any]:
        return store.import_leads([x.model_dump() for x in body.leads], ["rec_sh_01", "rec_sh_02", "rec_hz_01"])

    @app.post("/api/v1/leads/import-csv", tags=["leads"])
    async def import_leads_csv(file: UploadFile, _actor: StaffActor = Depends(require_staff_actor)) -> dict[str, Any]:
        raw = (await file.read()).decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(raw)))
        return store.import_leads(rows, ["rec_sh_01", "rec_sh_02", "rec_hz_01"])

    @app.get("/api/v1/candidates", tags=["candidates"])
    def list_candidates(
        status: str | None = None,
        city: str | None = None,
        q: str | None = None,
        _actor: StaffActor = Depends(require_staff_actor),
    ) -> dict[str, Any]:
        items = store.list_candidates(status=status, city=city, q=q)
        return {"total": len(items), "items": items}

    @app.post("/api/v1/candidates/{candidate_id}/transition", tags=["candidates"])
    def transition_candidate(
        candidate_id: str,
        body: StatusTransitionBody,
        _actor: StaffActor = Depends(require_staff_actor),
    ) -> dict[str, Any]:
        cand = store.get_candidate(candidate_id)
        if cand is None:
            raise HTTPException(status_code=404, detail={"code": "CANDIDATE_NOT_FOUND", "message": "候选人不存在"})
        if body.target_status == "rejected" and not (body.reject_reason and len(body.reject_reason.strip()) >= 4):
            raise HTTPException(
                status_code=400,
                detail={"code": "REJECT_REASON_REQUIRED", "message": "标记不合适必须填写不少于 4 字的原因"},
            )
        try:
            assert_valid_transition(CANDIDATE_STATE_MACHINE, cand.status, body.target_status)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail={"code": "INVALID_TRANSITION", "message": str(exc)}) from exc
        return store.update_candidate_status(
            candidate_id, new_status=body.target_status, reject_reason=body.reject_reason
        )

    @app.post("/api/v1/candidates/{candidate_id}/detokenize-phone", tags=["candidates"])
    def detokenize_phone(
        candidate_id: str,
        body: DetokenizeViewBody,
        actor: StaffActor = Depends(require_staff_actor),
    ) -> dict[str, Any]:
        try:
            return store.detokenize_phone_mock(
                candidate_id=candidate_id,
                actor_id=actor.actor_id,
                reason=body.reason.strip(),
            )
        except KeyError as exc:
            raise HTTPException(
                status_code=404, detail={"code": "CANDIDATE_NOT_FOUND", "message": "候选人不存在"}
            ) from exc

    @app.get("/api/v1/stations", tags=["stations"])
    def list_stations(_actor: StaffActor = Depends(require_staff_actor)) -> dict[str, Any]:
        return {"stations": store.list_stations()}

    @app.post("/api/v1/stations/{station_id}/reset-quota", tags=["stations"])
    def reset_quota(
        station_id: str,
        body: ResetQuotaBody,
        _actor: StaffActor = Depends(require_staff_actor),
    ) -> dict[str, Any]:
        try:
            return store.reset_station_quota(station_id, body.open_quota)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail={"code": "STATION_NOT_FOUND", "message": "站点不存在"}) from exc

    @app.post("/api/v1/bookings", tags=["bookings"])
    def book_interview(body: AtomicBookBody, _actor: StaffActor = Depends(require_staff_actor)) -> dict[str, Any]:
        try:
            return store.book_station_atomic(
                candidate_id=body.candidate_id,
                station_id=body.station_id,
                slot_time=body.slot_time,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail={"code": "STATION_NOT_FOUND", "message": str(exc)}) from exc
        except OverflowError as exc:
            raise HTTPException(
                status_code=409,
                detail={"code": "STATION_QUOTA_EXHAUSTED", "message": "该站点面试名额已满，请选择其他站点"},
            ) from exc

    @app.get("/api/v1/bookings", tags=["bookings"])
    def list_bookings(_actor: StaffActor = Depends(require_staff_actor)) -> dict[str, Any]:
        return {"bookings": store.list_bookings()}

    @app.get("/api/v1/outbox", tags=["webhooks"])
    def list_outbox(_actor: StaffActor = Depends(require_staff_actor)) -> dict[str, Any]:
        return {"events": store.list_outbox()}

    return app


app = create_app()
