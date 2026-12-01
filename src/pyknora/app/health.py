"""live/ready 探针。

ready 必须确认数据库可连且已应用迁移；未就绪返回 503。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request, Response
from sqlalchemy import text

from pyknora.app.request_context import request_id_of
from pyknora.contracts.common import ApiResponse, HealthView
from pyknora.contracts.enums import HealthStatus

router = APIRouter(tags=["health"])


def _envelope(status: HealthStatus, request_id: uuid.UUID) -> ApiResponse[HealthView]:
    return ApiResponse(data=HealthView(status=status), request_id=request_id)


@router.get("/health/live")
async def live(request: Request) -> ApiResponse[HealthView]:
    return _envelope(HealthStatus.OK, request_id_of(request))


@router.get("/health/ready")
async def ready(request: Request, response: Response) -> ApiResponse[HealthView]:
    rid = request_id_of(request)
    engine = request.app.state.engine
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
            version = (
                await connection.execute(
                    text("SELECT version_num FROM alembic_version LIMIT 1")
                )
            ).scalar()
    except Exception:  # noqa: BLE001 - 探针必须兜底任何连接失败并返回 503
        response.status_code = 503
        return _envelope(HealthStatus.NOT_READY, rid)
    if not version:
        response.status_code = 503
        return _envelope(HealthStatus.NOT_READY, rid)
    return _envelope(HealthStatus.OK, rid)
