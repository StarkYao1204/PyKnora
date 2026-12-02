"""表定义自动发现的护栏测试：模块内 models 文件都会注册进 Base.metadata。"""

from __future__ import annotations

from pyknora.shared.db.base import Base
from pyknora.shared.db.metadata import import_module_tables


def test_import_module_tables_discovers_started_modules() -> None:
    names = import_module_tables()
    assert "pyknora.modules.identity.accounts.models" in names
    assert "pyknora.modules.identity.tenancy.models" in names
    assert "pyknora.modules.models.config.models" in names
    assert "pyknora.modules.runtime.models" in names


def test_metadata_contains_core_tables() -> None:
    import_module_tables()
    tables = set(Base.metadata.tables)
    assert {
        "users",
        "auth_sessions",
        "workspaces",
        "workspace_members",
        "kb_access",
        "model_configs",
        "runs",
        "audit_events",
    } <= tables
