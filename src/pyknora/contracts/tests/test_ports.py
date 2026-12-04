"""端口签名回归：A 的 AuthzPort / ModelConfigPort / RunPort 契约方法声明。"""

from __future__ import annotations

from pyknora.contracts.identity import AuthzPort
from pyknora.contracts.models import ModelConfigPort
from pyknora.contracts.runtime import RunPort


def test_authz_port_declares_contract_methods() -> None:
    for name in ("resolve", "require_kbs", "recheck_actor", "require_can_create_knowledge_base"):
        assert callable(getattr(AuthzPort, name))
    # 库级授权已下线：端口不再声明 grant_creator。
    assert not hasattr(AuthzPort, "grant_creator")


def test_model_config_port_declares_get_runtime() -> None:
    assert callable(ModelConfigPort.get_runtime)


def test_run_port_declares_contract_methods() -> None:
    for name in ("start", "finish", "cancel_requested", "audit"):
        assert callable(getattr(RunPort, name))
