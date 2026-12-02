"""M1 的路由入口：汇总 accounts 与 tenancy 的路由。

模块路由约定：模块根的 ``api.py`` 定义 ``router``（单个）或 ``routers``（列表），
``app/routers.py`` 会自动挂载。子包内部如何拆分路由由本模块自己决定。
"""

from __future__ import annotations

from fastapi import APIRouter

from pyknora.modules.identity.accounts.api import router as accounts_router
from pyknora.modules.identity.tenancy.api import router as tenancy_router

routers: list[APIRouter] = [accounts_router, tenancy_router]
