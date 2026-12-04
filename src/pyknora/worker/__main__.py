"""Worker 进程入口。

    python -m pyknora.worker [Celery worker 参数]

并发数、是否内置 beat 取自部署配置（Settings），命令行参数可覆盖。
Windows 宿主机默认 solo 进程池（Celery 的 prefork 在 Windows 上不可用）；Linux 容器默认 prefork。
"""

from __future__ import annotations

import platform
import sys
from typing import Any

from pyknora.settings import Settings, get_settings

_WIN = "Windows"


def build_worker_argv(argv: list[str], settings: Settings) -> list[str]:
    """拼出 Celery ``worker`` 子命令的参数；显式传入的参数优先于配置。"""
    has_pool = any(arg.startswith("--pool") or arg.startswith("-P") for arg in argv)
    has_beat = any(
        arg in {"--beat", "-B"} or arg.startswith("--beat=") or arg.startswith("-s ")
        for arg in argv
    )
    windows = platform.system() == _WIN
    worker: list[str] = ["worker", "--loglevel=INFO"]
    # solo 池忽略并发数，传了只会得到一条告警。
    if not (windows and not has_pool):
        worker.append(f"--concurrency={settings.worker_concurrency}")
    if settings.worker_beat and not has_beat:
        worker.append("--beat")
    if windows and not has_pool:
        worker.append("--pool=solo")
    return worker + argv


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    # 导入即注册任务；任务模块必须先于 worker_main 加载。
    from pyknora.app import celery_tasks  # noqa: F401
    from pyknora.app.celery_app import default_celery_app

    app: Any = default_celery_app()
    app.worker_main(argv=build_worker_argv(argv, get_settings()))


if __name__ == "__main__":
    main()
