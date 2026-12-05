"""Transactional login failure windows and cooldowns shared across workers."""

from __future__ import annotations

from collections.abc import Callable
from hashlib import sha256
from math import ceil
from time import time

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from pyknora.modules.identity.accounts.models import LoginRateBucket
from pyknora.shared.web.errors import rate_limited


class LoginRateLimiter:
    def __init__(
        self,
        max_failures: int = 5,
        window_seconds: float = 300.0,
        cooldown_seconds: float = 300.0,
        clock: Callable[[], float] = time,
    ) -> None:
        self._max = max(1, max_failures)
        self._window = window_seconds
        self._cooldown = cooldown_seconds
        self._clock = clock

    async def acquire(self, session: AsyncSession, key: str) -> LoginRateBucket:
        """Serialize attempts for one client until the enclosing login transaction commits."""
        client_key = sha256(key.encode("utf-8")).hexdigest()
        insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else postgresql_insert
        statement = insert(LoginRateBucket).values(
            client_key=client_key, failures=[], locked_until=0.0, expires_at=0.0
        )
        statement = statement.on_conflict_do_update(
            index_elements=[LoginRateBucket.client_key],
            set_={"client_key": statement.excluded.client_key},
        ).returning(LoginRateBucket)
        bucket = (await session.scalars(statement)).one()
        now = self._clock()
        if bucket.locked_until > now:
            raise rate_limited(ceil((bucket.locked_until - now) * 1000))
        return bucket

    async def record_failure(self, session: AsyncSession, bucket: LoginRateBucket) -> None:
        now = self._clock()
        failures = [failed_at for failed_at in bucket.failures if failed_at > now - self._window]
        failures.append(now)
        if len(failures) >= self._max:
            bucket.locked_until = now + self._cooldown
            bucket.failures = []
            bucket.expires_at = bucket.locked_until
        else:
            bucket.locked_until = 0.0
            bucket.failures = failures
            bucket.expires_at = now + self._window

        # Bound work per request and avoid locking buckets being used by other workers.
        # ``expires_at > 0`` 排除「刚取到、还没登记过失败」的桶：它们的过期时间是初值 0，
        # 只存在于当前事务里（例如同一次登录里的另一个限流桶），不能当成过期桶清掉。
        #
        # 同理，本事务里已经加载的桶一律不清：同一次登录会先取地址桶、再取账号桶，两者
        # 常常同时过期——先登记地址桶时若把账号桶的行删掉，随后登记账号桶会对已删除的行
        # 发 UPDATE，匹配不到行而抛 StaleDataError（表现为登录接口 500）。
        loaded = {
            obj.client_key
            for obj in session.identity_map.values()
            if isinstance(obj, LoginRateBucket)
        }
        conditions = [LoginRateBucket.expires_at > 0, LoginRateBucket.expires_at <= now]
        if loaded:
            conditions.append(LoginRateBucket.client_key.not_in(loaded))
        else:
            conditions.append(LoginRateBucket.client_key != bucket.client_key)
        expired = (
            select(LoginRateBucket.client_key)
            .where(*conditions)
            .order_by(LoginRateBucket.expires_at)
            .limit(64)
            .with_for_update(skip_locked=True)
        )
        await session.execute(
            delete(LoginRateBucket)
            .where(LoginRateBucket.client_key.in_(expired))
            .execution_options(synchronize_session=False)
        )
