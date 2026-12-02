"""运行与审计证据快照：导出 runs / audit_events 的计数。

写入 dist/evidence/<run_id>/db_snapshot.json，记录运行的总数与按状态、类型的
计数，以及审计事件的总数与按动作、结果的计数。只读，不改任何业务表。
用法：
  python -m pyknora.modules.runtime.evidence --run-id demo-01 --out dist/evidence
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pyknora.modules.runtime.models import AuditEvent, Run
from pyknora.settings import get_settings
from pyknora.shared.db.engine import make_engine, make_session_factory


async def _snapshot(session: AsyncSession) -> dict[str, Any]:
    """查询运行与审计计数（runs / audit_events）。"""
    runs_total = (await session.execute(select(func.count()).select_from(Run))).scalar_one()
    run_by_status = dict(
        (await session.execute(select(Run.status, func.count()).group_by(Run.status))).all()
    )
    run_by_kind = dict(
        (await session.execute(select(Run.kind, func.count()).group_by(Run.kind))).all()
    )
    audits_total = (
        await session.execute(select(func.count()).select_from(AuditEvent))
    ).scalar_one()
    audit_by_action = dict(
        (
            await session.execute(
                select(AuditEvent.action, func.count()).group_by(AuditEvent.action)
            )
        ).all()
    )
    audit_by_outcome = dict(
        (
            await session.execute(
                select(AuditEvent.outcome, func.count()).group_by(AuditEvent.outcome)
            )
        ).all()
    )
    return {
        "runs": {
            "total": runs_total,
            "by_status": run_by_status,
            "by_kind": run_by_kind,
        },
        "audit_events": {
            "total": audits_total,
            "by_action": audit_by_action,
            "by_outcome": audit_by_outcome,
        },
    }


async def evidence(run_id: str, out_dir: str) -> int:
    """导出运行与审计证据快照（db_snapshot.json）。"""
    settings = get_settings()
    engine = make_engine(settings)
    factory = make_session_factory(engine)
    try:
        async with factory() as session:
            tables = await _snapshot(session)
        snapshot = {
            "run_id": run_id,
            "generated_at": datetime.now(UTC).isoformat(),
            "tables": tables,
        }
        target_dir = Path(out_dir) / run_id
        target_dir.mkdir(parents=True, exist_ok=True)
        out_file = target_dir / "db_snapshot.json"
        out_file.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已导出运行/审计证据：{out_file}")
    finally:
        await engine.dispose()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PyKnora 运行与审计证据快照")
    parser.add_argument("--run-id", required=True, help="证据目录名")
    parser.add_argument("--out", default="dist/evidence", help="证据输出根目录")

    args = parser.parse_args(argv)
    import asyncio

    return asyncio.run(evidence(args.run_id, args.out))


if __name__ == "__main__":
    raise SystemExit(main())
