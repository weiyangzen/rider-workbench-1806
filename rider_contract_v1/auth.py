"""Fail-closed JWT Staff AuthN, Candidate Session AuthN, and City/Station RBAC/ABAC."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi import Depends, Header, HTTPException, status

from .models import StaffRole

DEFAULT_JWT_SECRET = "dev-only-change-in-env-rider-sic-v1-key-32b"
JWT_ALG = "HS256"


@dataclass(frozen=True)
class StaffActor:
    actor_id: str
    display_name: str
    employee_no: str
    role: StaffRole
    city_scope: tuple[str, ...]
    station_scope: tuple[str, ...]


def _jwt_secret() -> str:
    return os.getenv("RIDER_JWT_SECRET", DEFAULT_JWT_SECRET)


def create_staff_jwt(
    *,
    actor_id: str,
    role: StaffRole,
    display_name: str = "测试专员",
    employee_no: str = "EMP001",
    city_scope: list[str] | tuple[str, ...] = ("shanghai",),
    station_scope: list[str] | tuple[str, ...] = (),
    ttl_minutes: int = 120,
    secret: str | None = None,
) -> str:
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "typ": "staff",
        "sub": actor_id,
        "name": display_name,
        "emp": employee_no,
        "role": role.value,
        "cities": list(city_scope),
        "stations": list(station_scope),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl_minutes)).timestamp()),
    }
    return str(jwt.encode(payload, secret or _jwt_secret(), algorithm=JWT_ALG))


def decode_staff_jwt(token: str, secret: str | None = None) -> StaffActor:
    try:
        claims = jwt.decode(token, secret or _jwt_secret(), algorithms=[JWT_ALG])
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_INVALID_TOKEN", "message": f"员工令牌无效或已过期: {exc}"},
        ) from exc
    if claims.get("typ") != "staff":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_WRONG_TOKEN_TYPE", "message": "非员工身份令牌"},
        )
    try:
        role = StaffRole(str(claims["role"]))
    except (KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "AUTH_INVALID_ROLE", "message": "无效的员工角色"},
        ) from exc
    return StaffActor(
        actor_id=str(claims["sub"]),
        display_name=str(claims.get("name", "员工")),
        employee_no=str(claims.get("emp", "EMP000")),
        role=role,
        city_scope=tuple(str(c) for c in (claims.get("cities") or [])),
        station_scope=tuple(str(s) for s in (claims.get("stations") or [])),
    )


def create_candidate_token(session_id: str, ttl_minutes: int = 240, secret: str | None = None) -> str:
    now = datetime.now(UTC)
    payload = {
        "typ": "candidate",
        "sid": session_id,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl_minutes)).timestamp()),
    }
    return str(jwt.encode(payload, secret or _jwt_secret(), algorithm=JWT_ALG))


def decode_candidate_token(token: str, secret: str | None = None) -> str:
    try:
        claims = jwt.decode(token, secret or _jwt_secret(), algorithms=[JWT_ALG])
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "CANDIDATE_SESSION_INVALID", "message": f"求职者会话令牌无效: {exc}"},
        ) from exc
    if claims.get("typ") != "candidate" or not claims.get("sid"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "CANDIDATE_SESSION_INVALID", "message": "缺少有效求职者会话"},
        )
    return str(claims["sid"])


def require_staff_actor(authorization: str | None = Header(default=None)) -> StaffActor:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_REQUIRED", "message": "缺少 Bearer JWT 员工凭证"},
        )
    return decode_staff_jwt(authorization.removeprefix("Bearer ").strip())


def require_candidate_session(x_candidate_token: str | None = Header(default=None)) -> str:
    if not x_candidate_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "CANDIDATE_AUTH_REQUIRED", "message": "缺少求职者会话令牌"},
        )
    return decode_candidate_token(x_candidate_token.strip())


def require_roles(*allowed: StaffRole) -> Callable[[StaffActor], StaffActor]:
    allowed_set = set(allowed)

    def _checker(actor: StaffActor = Depends(require_staff_actor)) -> StaffActor:
        if actor.role not in allowed_set:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "RBAC_FORBIDDEN",
                    "message": f"角色 {actor.role.value} 无权执行此操作",
                },
            )
        return actor

    return _checker


def enforce_city_station_scope(
    actor: StaffActor,
    *,
    target_city: str | None = None,
    target_station: str | None = None,
) -> None:
    """Fail-closed ABAC scope enforcement preventing cross-city / cross-station IDOR."""
    if actor.role in (StaffRole.ADMIN, StaffRole.AUDITOR):
        return
    if target_city and "*" not in actor.city_scope and target_city not in actor.city_scope:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "ABAC_CITY_SCOPE_DENIED",
                "message": f"越权访问城市 {target_city} 数据已拦截",
            },
        )
    if (
        actor.role == StaffRole.STATION_MANAGER
        and target_station
        and "*" not in actor.station_scope
        and target_station not in actor.station_scope
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "ABAC_STATION_SCOPE_DENIED",
                "message": f"越权访问站点 {target_station} 数据已拦截",
            },
        )
