"""受控运维入口（带外 CLI）：建号、建工作区。

用法：``pyknora ops create-user|create-workspace ...``。这是部署侧的可信入口，
不经过 HTTP；账号建好即是激活状态，口令策略与 HTTP 路径一致（15–64 个字符）。
"""

from __future__ import annotations

import sys
import uuid
from argparse import ArgumentParser, Namespace

from pyknora.contracts.enums import Role, UserStatus
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.accounts.repository import UserRepository, normalize_username
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
from pyknora.settings import get_settings
from pyknora.shared.db.engine import make_engine, make_session_factory
from pyknora.shared.security.passwords import hash_password

# 口令策略：与 HTTP 路径一致（accounts/schemas.NewPassword）。
MIN_PASSWORD_LENGTH = 15
MAX_PASSWORD_LENGTH = 64


def _validate_password(password: str) -> str:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError(f"口令长度须在 {MIN_PASSWORD_LENGTH}–{MAX_PASSWORD_LENGTH} 个字符之间。")
    return password


async def create_user(username: str, password: str, display_name: str | None) -> int:
    _validate_password(password)
    settings = get_settings()
    engine = make_engine(settings)
    factory = make_session_factory(engine)
    username = normalize_username(username)
    try:
        async with factory() as session:
            existing = await UserRepository().get_by_username(session, username)
            if existing is not None:
                print(f"用户 {username} 已存在，跳过。")
                return 0
            user = User(
                user_id=uuid.uuid4(),
                username=username,
                display_name=display_name or username,
                password_hash=hash_password(password),
                status=UserStatus.ACTIVE.value,
            )
            session.add(user)
            await session.commit()
            print(f"已创建用户 {username}（user_id={user.user_id}）")
    finally:
        await engine.dispose()
    return 0


async def create_workspace(name: str, admin_username: str) -> int:
    settings = get_settings()
    engine = make_engine(settings)
    factory = make_session_factory(engine)
    admin_username = normalize_username(admin_username)
    try:
        async with factory() as session:
            admin = await UserRepository().get_by_username(admin_username, for_update=True)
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
                    role=Role.WORKSPACE_ADMIN.value,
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


def _run(args: Namespace) -> int:
    import asyncio

    if args.command == "create-user":
        return asyncio.run(create_user(args.username, args.password, args.display_name))
    return asyncio.run(create_workspace(args.name, args.admin_username))


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(prog="pyknora ops", description="PyKnora 受控运维入口")
    sub = parser.add_subparsers(dest="command", required=True)

    cu = sub.add_parser("create-user", help="初始化内置账号（建好即可登录）")
    cu.add_argument("--username", required=True)
    cu.add_argument("--password", required=True)
    cu.add_argument("--display-name", default=None)

    cw = sub.add_parser("create-workspace", help="初始化工作区并指定管理员")
    cw.add_argument("--name", required=True)
    cw.add_argument("--admin-username", required=True)

    args = parser.parse_args(argv)
    try:
        return _run(args)
    except ValueError as exc:
        # 口令不合规等可预期的输入错误：说明原因，不打印堆栈。
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
