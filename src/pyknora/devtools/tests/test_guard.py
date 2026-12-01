"""Tests for production guard blocking pyknora.devtools imports."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from pyknora.devtools.guard import (
    DevtoolsForbiddenInProductionError,
    assert_devtools_allowed,
    is_production_env,
)


def test_is_production_env_detects_production_values() -> None:
    assert is_production_env({"APP_ENV": "production"}) is True
    assert is_production_env({"APP_ENV": "PROD"}) is True
    assert is_production_env({"PYKNORA_ENV": "production"}) is True
    assert is_production_env({"APP_ENV": "test"}) is False
    assert is_production_env({}) is False


def test_assert_devtools_allowed_raises_in_production() -> None:
    with pytest.raises(DevtoolsForbiddenInProductionError):
        assert_devtools_allowed({"APP_ENV": "production"})


def test_importing_devtools_fails_in_production_subprocess() -> None:
    env = dict(os.environ)
    env["APP_ENV"] = "production"
    proc = subprocess.run(
        [sys.executable, "-c", "import pyknora.devtools"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "DevtoolsForbiddenInProductionError" in proc.stderr
