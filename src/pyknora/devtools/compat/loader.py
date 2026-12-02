"""契约来源选择：devtools 用真实契约，还是用 ``devtools/compat`` 里的镜像。

小组约定接口在后续开发中逐步统一。统一之前，主干上的真实契约来自不同成员、
彼此并不一致，所以 devtools 默认使用自己的镜像，保证 Fake 行为稳定，不会因为
别人合入契约而变化。每统一完一个模块，就把该模块名加进
``ADOPTED_REAL_MODULES`` 并删掉对应的镜像；全部统一后整个 compat 层即可删除。

调试时可临时用环境变量切换：
- ``PYKNORA_REAL_CONTRACTS=<模块,模块|all>``：对指定模块采用真实契约；
- ``PYKNORA_STRICT_CONTRACTS=1``：全部采用真实契约，缺失即报错。
"""

from __future__ import annotations

import importlib
import os
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

ContractSource = Literal["REAL", "FALLBACK"]

ADOPTED_REAL_MODULES: frozenset[str] = frozenset(
    {"identity", "models", "runtime", "knowledge", "ingestion", "retrieval"}
)
"""已统一并采纳 ``pyknora.contracts.<模块>`` 的模块名（M0 全量采纳）。"""


@dataclass(frozen=True, slots=True)
class ContractResolution:
    """Tracks whether a contract symbol was resolved from real contracts or fallback."""

    module_name: str
    symbol_name: str
    source: ContractSource


_RESOLUTIONS: dict[str, ContractResolution] = {}


def is_strict_contracts_mode() -> bool:
    """Return True when PYKNORA_STRICT_CONTRACTS=1 forbids fallback contract symbols."""
    return os.environ.get("PYKNORA_STRICT_CONTRACTS", "").strip() in {
        "1",
        "true",
        "TRUE",
    }


def _env_real_modules() -> Iterable[str]:
    raw = os.environ.get("PYKNORA_REAL_CONTRACTS", "").strip()
    if not raw:
        return ()
    if raw.lower() == "all":
        return ("all",)
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def real_contracts_enabled_for(module_name: str) -> bool:
    """真实契约只在显式启用时采用：已统一的模块、环境变量，或严格模式。"""
    if is_strict_contracts_mode():
        return True
    if module_name in ADOPTED_REAL_MODULES:
        return True
    return module_name in _env_real_modules() or "all" in _env_real_modules()


def resolve_contract_symbol[T](module_name: str, symbol_name: str, fallback: T) -> T:
    """Return the real ``pyknora.contracts.<module_name>`` symbol when enabled, else the mirror."""
    fq_name = f"pyknora.contracts.{module_name}"
    key = f"{module_name}.{symbol_name}"
    real_symbol: object = None
    if real_contracts_enabled_for(module_name):
        try:
            mod = importlib.import_module(fq_name)
            real_symbol = getattr(mod, symbol_name, None)
        except (ImportError, AttributeError):
            real_symbol = None

    if real_symbol is not None:
        _RESOLUTIONS[key] = ContractResolution(
            module_name=module_name,
            symbol_name=symbol_name,
            source="REAL",
        )
        return real_symbol  # type: ignore[return-value]

    if is_strict_contracts_mode():
        raise ImportError(f"Strict contracts mode enabled: missing {fq_name}.{symbol_name}")

    _RESOLUTIONS[key] = ContractResolution(
        module_name=module_name,
        symbol_name=symbol_name,
        source="FALLBACK",
    )
    return fallback


def get_resolution_report() -> dict[str, ContractResolution]:
    """Return a copy of all resolved contract symbol sources."""
    return dict(_RESOLUTIONS)


def list_fallback_symbols() -> list[str]:
    """Return sorted keys of symbols currently resolved via fallback mirror."""
    return sorted(k for k, v in _RESOLUTIONS.items() if v.source == "FALLBACK")
