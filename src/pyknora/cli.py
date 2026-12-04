"""``pyknora`` 命令行入口。

pyknora worker [Celery worker 参数]      启动常驻 Worker（入库 / 清理 / 索引迁移 / 巡检）
pyknora ops create-user|create-workspace 受控运维入口（见 identity 模块的 ops）
"""

from __future__ import annotations

import sys

_USAGE = __doc__ or ""


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in {"-h", "--help"}:
        print(_USAGE.strip())
        return 0
    command, rest = argv[0], argv[1:]
    if command == "worker":
        from pyknora.worker.__main__ import main as worker_main

        worker_main(rest)
        return 0
    if command == "ops":
        from pyknora.modules.identity.ops import main as ops_main

        return ops_main(rest)
    print(f"未知命令：{command}\n\n{_USAGE.strip()}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
