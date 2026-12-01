"""跨端口同事务连接封装。

业务写入通过显式传入 tx 共享同一事务连接。禁止持锁期间等待外部网络调用。
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession


class Transaction:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def flush(self) -> None:
        await self.session.flush()


def transaction_from(session: AsyncSession) -> Transaction:
    return Transaction(session)
