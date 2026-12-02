"""汇总四域路由。

阶段 1 只挂载健康探针；业务域路由在 A-02 及 B/C/D 各自任务中接入。
"""

from __future__ import annotations

from fastapi import APIRouter

from pyknora.app.health import router as health_router
from pyknora.platform.identity.api import router as identity_router
from pyknora.platform.model_config.api import router as model_config_router
from pyknora.platform.runtime_control.api import router as runtime_control_router
from pyknora.platform.tenancy.api import router as tenancy_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health_router)
api_router.include_router(identity_router)
api_router.include_router(tenancy_router)
api_router.include_router(model_config_router)
api_router.include_router(runtime_control_router)
