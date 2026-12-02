"""汇总路由：健康探针 + 各模块的路由。

模块路由约定：模块根的 ``api.py`` 定义 ``router``（单个 APIRouter）或
``routers``（APIRouter 列表），在这里被自动挂载，不需要在本文件登记。
新增模块因此只需新增一个目录。
"""

from __future__ import annotations

import importlib
import pkgutil
from importlib.util import find_spec

from fastapi import APIRouter

from pyknora import modules
from pyknora.app.health import router as health_router

API_PREFIX = "/api/v1"


def _module_names() -> list[str]:
    """pyknora.modules 下的子包名（按字母序），保证挂载顺序稳定。"""
    return sorted(info.name for info in pkgutil.iter_modules(modules.__path__) if info.ispkg)


def collect_routers() -> list[APIRouter]:
    """健康探针 + 所有模块的路由。"""
    routers: list[APIRouter] = [health_router]
    for name in _module_names():
        module_name = f"pyknora.modules.{name}.api"
        if find_spec(module_name) is None:
            continue
        api = importlib.import_module(module_name)
        single = getattr(api, "router", None)
        if isinstance(single, APIRouter):
            routers.append(single)
        routers.extend(
            router for router in getattr(api, "routers", []) if isinstance(router, APIRouter)
        )
    return routers


def build_api_router() -> APIRouter:
    api_router = APIRouter(prefix=API_PREFIX)
    for router in collect_routers():
        api_router.include_router(router)
    return api_router


api_router = build_api_router()
