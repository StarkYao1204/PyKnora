"""受控运维入口：初始化本地账号与租户。

保证工作区始终至少一位管理员；仅用于初始部署，不作为 HTTP API 暴露。
用法：
  python -m pyknora.modules.identity.ops create-user --username alice --password secret
  python -m pyknora.modules.identity.ops create-workspace --name ws1 --admin-username alice
"""

from __future__ import annotations

import argparse
import sys
import uuid

from sqlalchemy import select

from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.accounts.repository import normalize_username
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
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
            existing = await session.execute(select(User).where(User.username == username))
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
                await session.execute(select(User).where(User.username == admin_username))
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

    args = parser.parse_args(argv)
    import asyncio

    if args.command == "create-user":
        asyncio.run(create_user(args.username, args.password, args.display_name))
        return 0
    if args.command == "create-workspace":
        return asyncio.run(create_workspace(args.name, args.admin_username))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
