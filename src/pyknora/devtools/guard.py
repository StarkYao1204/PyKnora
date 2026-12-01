"""Production guard that blocks loading devtools in production environments."""

from __future__ import annotations

import os
from collections.abc import Mapping

_PROD_VALUES = frozenset({"production", "prod"})


class DevtoolsForbiddenInProductionError(RuntimeError):
    """Raised when pyknora.devtools is imported or invoked under production settings."""


def is_production_env(env: Mapping[str, str] | None = None) -> bool:
    """Return True when APP_ENV or PYKNORA_ENV indicates a production deployment."""
    source = os.environ if env is None else env
    for key in ("APP_ENV", "PYKNORA_ENV"):
        value = source.get(key, "").strip().lower()
        if value in _PROD_VALUES:
            return True
    return False


def assert_devtools_allowed(env: Mapping[str, str] | None = None) -> None:
    """Fail fast when devtools is loaded in a production environment."""
    if is_production_env(env):
        raise DevtoolsForbiddenInProductionError(
            "pyknora.devtools is forbidden when APP_ENV or PYKNORA_ENV is set to production."
        )
