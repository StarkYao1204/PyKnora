"""M2 的路由入口：汇总模型配置的路由。

模块路由约定：模块根的 ``api.py`` 定义 ``router``（单个）或 ``routers``（列表），
``app/routers.py`` 会自动挂载。子包内部如何拆分路由由本模块自己决定。
"""

from __future__ import annotations

from fastapi import APIRouter

from pyknora.modules.models.config.api import router as config_router

routers: list[APIRouter] = [config_router]
