"""Thin compatibility loader that prefers real pyknora.contracts symbols."""

from __future__ import annotations

import importlib
import os
from dataclasses import dataclass
from typing import Literal

ContractSource = Literal["REAL", "FALLBACK"]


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


def resolve_contract_symbol[T](module_name: str, symbol_name: str, fallback: T) -> T:
    """Import symbol from pyknora.contracts.<module_name>, falling back before P0 freeze."""
    fq_name = f"pyknora.contracts.{module_name}"
    key = f"{module_name}.{symbol_name}"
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
        raise ImportError(
            f"Strict contracts mode enabled: missing {fq_name}.{symbol_name}"
        )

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
