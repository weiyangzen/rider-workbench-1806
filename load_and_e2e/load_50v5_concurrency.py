#!/usr/bin/env python3
"""50-Concurrent-Bookings vs 5-Remaining-Slots Live Stress Test against PG16 (#1806 AC 3)."""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import sys
import time
from typing import Any

import httpx


async def run_50v5_load(base_url: str, station_id: str = "st_sh_pd_01") -> dict[str, Any]:
    async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
        tok_resp = await client.post("/api/v1/auth/demo-token")
        tok_resp.raise_for_status()
        hdr = {"Authorization": f"Bearer {tok_resp.json()['access_token']}"}

        # Reset station open_quota to exact 5 before firing 50 simultaneous requests
        rst = await client.post(f"/api/v1/stations/{station_id}/reset-quota", headers=hdr, json={"open_quota": 5})
        rst.raise_for_status()

        t0 = time.perf_counter()

        async def _book(i: int) -> int:
            r = await client.post(
                "/api/v1/bookings",
                headers=hdr,
                json={
                    "candidate_id": f"load50_cand_{i:02d}",
                    "station_id": station_id,
                    "slot_time": "2026-12-16 10:00",
                },
            )
            return r.status_code

        codes = await asyncio.gather(*(_book(i) for i in range(50)))
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        sts = (await client.get("/api/v1/stations", headers=hdr)).json()["stations"]
        final_quota = next(s["open_quota"] for s in sts if s["station_id"] == station_id)

    success_200 = codes.count(200)
    conflict_409 = codes.count(409)
    other = 50 - success_200 - conflict_409
    passed = success_200 == 5 and conflict_409 == 45 and other == 0 and final_quota == 0
    return {
        "base_url": base_url,
        "station_id": station_id,
        "concurrent_requests": 50,
        "initial_quota": 5,
        "success_200": success_200,
        "conflict_409": conflict_409,
        "other_errors": other,
        "final_quota": final_quota,
        "oversell_count": max(0, success_200 - 5),
        "elapsed_ms": elapsed_ms,
        "passed": passed,
    }


def main() -> int:
    base_url = os.getenv("WB_BASE_URL", "http://127.0.0.1:28060")
    out_file = pathlib.Path(
        os.getenv("LOAD_OUT_FILE", "tasks/rider_1806_workbench/load_and_e2e/artifacts/load_50v5_report.json")
    )
    out_file.parent.mkdir(parents=True, exist_ok=True)
    res = asyncio.run(run_50v5_load(base_url))
    out_file.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
