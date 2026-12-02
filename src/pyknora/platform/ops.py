"""受控运维入口：初始化本地账号与租户，导出运行/审计证据。

保证工作区始终至少一位管理员；仅用于初始部署，不作为 HTTP API 暴露。
用法：
  python -m pyknora.platform.ops create-user --username alice --password secret
  python -m pyknora.platform.ops create-workspace --name ws1 --admin-username alice
  python -m pyknora.platform.ops evidence --run-id demo-01 --out dist/evidence
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pyknora.platform.identity.models import User
from pyknora.platform.identity.repository import normalize_username
from pyknora.platform.runtime_control.models import AuditEvent, Run
from pyknora.platform.tenancy.models import Workspace, WorkspaceMember
from pyknora.settings import get_settings
from pyknora.shared.db.engine import make_engine, make_session_factory
from pyknora.shared.security.passwords import hash_password


async def create_user(username: str, password: str, display_name: str | None) -> None:
    settings = get_settings()
    engine = make_engine(settings)
    factory = make_session_factory(engine)
    username = normalize_username(username)
    try:
        async with factory() as session:
            existing = await session.execute(
                select(User).where(User.username == username)
            )
            if existing.scalar_one_or_none() is not None:
                print(f"用户 {username} 已存在，跳过。")
                return
            user = User(
                user_id=uuid.uuid4(),
                username=username,
                display_name=display_name or username,
                password_hash=hash_password(password),
            )
            session.add(user)
            await session.commit()
            print(f"已创建用户 {username}（user_id={user.user_id}）")
    finally:
        await engine.dispose()


async def create_workspace(name: str, admin_username: str) -> int:
    settings = get_settings()
    engine = make_engine(settings)
    factory = make_session_factory(engine)
    admin_username = normalize_username(admin_username)
    try:
        async with factory() as session:
            admin = (
                await session.execute(
                    select(User).where(User.username == admin_username)
                )
            ).scalar_one_or_none()
            if admin is None:
                print(
                    f"管理员账号 {admin_username} 不存在，请先 create-user。",
                    file=sys.stderr,
                )
                return 1
            workspace = Workspace(workspace_id=uuid.uuid4(), name=name)
            session.add(workspace)
            await session.flush()
            session.add(
                WorkspaceMember(
                    workspace_id=workspace.workspace_id,
                    user_id=admin.user_id,
                    role="WORKSPACE_ADMIN",
                )
            )
            await session.commit()
            print(
                f"已创建工作区 {name}（workspace_id={workspace.workspace_id}），"
                f"管理员 {admin_username}"
            )
    finally:
        await engine.dispose()
    return 0


async def _snapshot(session: AsyncSession) -> dict[str, Any]:
    """查询 A 域运行/审计计数（runs / audit_events）。"""
    runs_total = (
        await session.execute(select(func.count()).select_from(Run))
    ).scalar_one()
    run_by_status = dict(
        (
            await session.execute(select(Run.status, func.count()).group_by(Run.status))
        ).all()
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
    """导出 A 域运行与审计证据快照（仅 A 负责的 db_snapshot 部分）。

    写入 dist/evidence/<run_id>/db_snapshot.json，记录 runs / audit_events 的
    总数与按状态、类型、动作、结果的计数。完整证据包（api_trace / index_snapshot
    / report / pytest.xml / runbook）由 D 的 devtools.evidence 汇总，本命令不越界。
    """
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
        out_file.write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"已导出 A 域运行/审计证据：{out_file}")
    finally:
        await engine.dispose()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PyKnora 受控运维入口")
    sub = parser.add_subparsers(dest="command", required=True)

    cu = sub.add_parser("create-user", help="初始化本地内置账号")
    cu.add_argument("--username", required=True)
    cu.add_argument("--password", required=True)
    cu.add_argument("--display-name", default=None)

    cw = sub.add_parser("create-workspace", help="初始化工作区并指定管理员")
    cw.add_argument("--name", required=True)
    cw.add_argument("--admin-username", required=True)

    ev = sub.add_parser("evidence", help="导出 A 域运行/审计证据快照")
    ev.add_argument("--run-id", required=True)
    ev.add_argument("--out", default="dist/evidence")

    args = parser.parse_args(argv)
    import asyncio

    if args.command == "create-user":
        asyncio.run(create_user(args.username, args.password, args.display_name))
        return 0
    if args.command == "create-workspace":
        return asyncio.run(create_workspace(args.name, args.admin_username))
    if args.command == "evidence":
        return asyncio.run(evidence(args.run_id, args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
