"""Development, test harness, fakes, seeds, and evidence tooling (non-production only)."""

from __future__ import annotations

from pyknora.devtools.guard import (
    DevtoolsForbiddenInProductionError,
    assert_devtools_allowed,
    is_production_env,
)

assert_devtools_allowed()

__all__ = [
    "DevtoolsForbiddenInProductionError",
    "assert_devtools_allowed",
    "is_production_env",
]
