"""Worker 启动参数拼装的单测：Windows 默认 solo 池，Linux 默认 prefork，显式参数优先。"""

from __future__ import annotations

import platform

import pytest

from pyknora.settings import Settings
from pyknora.worker.__main__ import build_worker_argv


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, worker_concurrency=3, worker_beat=True)


def test_windows_defaults_to_solo_pool_without_concurrency(monkeypatch, settings) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    assert build_worker_argv([], settings) == ["worker", "--loglevel=INFO", "--beat", "--pool=solo"]


def test_linux_defaults_to_prefork_with_configured_concurrency(monkeypatch, settings) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    assert build_worker_argv([], settings) == [
        "worker",
        "--loglevel=INFO",
        "--concurrency=3",
        "--beat",
    ]


def test_explicit_arguments_win_over_defaults(monkeypatch, settings) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    argv = build_worker_argv(["--pool=gevent", "-B", "--loglevel=DEBUG"], settings)
    # 显式指定了进程池与 beat：不再追加默认值，其余参数原样透传。
    assert argv == [
        "worker",
        "--loglevel=INFO",
        "--concurrency=3",
        "--pool=gevent",
        "-B",
        "--loglevel=DEBUG",
    ]


def test_beat_can_be_disabled_by_settings(monkeypatch, settings) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    settings.worker_beat = False
    assert "--beat" not in build_worker_argv([], settings)
