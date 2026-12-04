"""Worker 入口之一：自动发现各模块的 ``tasks.py`` 并汇总任务处理器。

约定（见 ``worker/README.md``）：各模块在 ``modules/<m>/tasks.py`` 里定义任务，
并在模块级导出 ``TASK_HANDLERS: dict[str, Callable]``；这里扫描发现，
**不维护中央登记文件**。新增模块只要放一个 tasks.py 就会被自动发现。

本文件只做纯 Python 的发现与校验，可在单测里跑。真正的常驻消费入口是
``python -m pyknora.worker``（Celery 应用与任务定义在装配层 ``app/celery_app.py``、
``app/celery_tasks.py``、``app/jobs.py``）。
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Callable
from types import ModuleType
from typing import Any

MODULES_PACKAGE = "pyknora.modules"
TASKS_MODULE_SUFFIX = "tasks"
HANDLERS_ATTR = "TASK_HANDLERS"


def discover_task_modules(package: str = MODULES_PACKAGE) -> list[ModuleType]:
    """扫描 ``package`` 下所有子包的 ``tasks`` 模块并导入，返回模块对象列表。

    找不到 tasks 子模块的包直接跳过（多数模块本期没有任务）；导入失败向上抛出，
    避免任务被静默漏注册。
    """
    pkg = importlib.import_module(package)
    found: list[ModuleType] = []
    for module_info in pkgutil.iter_modules(pkg.__path__):
        if not module_info.ispkg:
            continue
        subpkg = f"{package}.{module_info.name}"
        try:
            sub = importlib.import_module(subpkg)
        except ImportError:
            continue
        if not hasattr(sub, "__path__"):
            continue
        if not any(m.name == TASKS_MODULE_SUFFIX for m in pkgutil.iter_modules(sub.__path__)):
            continue
        found.append(importlib.import_module(f"{subpkg}.{TASKS_MODULE_SUFFIX}"))
    return found


def collect_handlers(package: str = MODULES_PACKAGE) -> dict[str, Callable[..., Any]]:
    """汇总所有已发现模块的 TASK_HANDLERS；键为 job_type 字符串。

    Raises:
        ValueError: 两个模块注册了同名任务（防止静默覆盖）。
    """
    handlers: dict[str, Callable[..., Any]] = {}
    for module in discover_task_modules(package):
        registered = getattr(module, HANDLERS_ATTR, None)
        if registered is None:
            continue
        if not isinstance(registered, dict):
            raise TypeError(f"{module.__name__}.{HANDLERS_ATTR} 必须是 dict")
        for name, handler in registered.items():
            if name in handlers:
                raise ValueError(f"任务名冲突：{name} 在 {module.__name__} 重复注册")
            handlers[name] = handler
    return handlers
