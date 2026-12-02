"""汇总各模块的表定义。

约定：模块的 ORM 表放在模块内名为 ``models`` 的文件里（可以是模块根，也可以是
子包，如 ``modules/identity/accounts/models.py``）。这里自动把它们全部导入，
表因此注册进 ``Base.metadata``，供 Alembic 迁移和测试建表使用；新增表不需要在
任何中央文件登记。
"""

from __future__ import annotations

import importlib
import pkgutil

from pyknora.shared.db.base import Base

TABLE_MODULE_SUFFIX = ".models"


def import_module_tables() -> list[str]:
    """导入所有模块的表定义，返回已导入的模块名（排序后稳定）。

    ``pyknora.modules`` 及各表定义模块都用 importlib 动态导入：本函数是纯粹的
    聚合器，不在静态 import 里依赖任何业务模块。
    """
    modules_pkg = importlib.import_module("pyknora.modules")
    names = sorted(
        info.name
        for info in pkgutil.walk_packages(modules_pkg.__path__, prefix=f"{modules_pkg.__name__}.")
        if info.name.endswith(TABLE_MODULE_SUFFIX)
    )
    for name in names:
        importlib.import_module(name)
    return names


__all__ = ["Base", "import_module_tables"]
