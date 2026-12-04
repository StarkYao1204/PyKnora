"""失败分类：判断一次失败「同样的输入再跑一次，结果会不会变」。

- 瞬时（TRANSIENT）：网络超时、连接被拒、上游 5xx / 429、数据库连接断开——值得退避重试。
- 确定性（PERMANENT）：解析失败、上游 4xx、数据不合法、代码缺陷——重跑只会再失败一次。

未知异常按确定性处理：宁可让用户看到失败并重传，也不在缺陷上空转。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import httpx
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError

from pyknora.contracts.errors import DomainError

# 错误类别（落 job_attempts.error_class 与 ingest_jobs.last_error_class）。
TRANSIENT = "TRANSIENT"
PERMANENT = "PERMANENT"
STUCK = "STUCK"
TIMEOUT = "TIMEOUT"
QUEUE_UNAVAILABLE = "QUEUE_UNAVAILABLE"

# Celery 的软超时异常按类名识别：本模块不 import celery，单测与内联模式都不需要它。
_SOFT_TIME_LIMIT_EXCEEDED = "SoftTimeLimitExceeded"


@dataclass(frozen=True)
class FailureKind:
    """一次失败的归类。"""

    error_class: str
    transient: bool


def classify_failure(exc: BaseException) -> FailureKind:
    """把异常归到错误类别，并判断是否值得重试。"""
    # 软超时：这份文档对本环境来说太慢，重跑还是慢，按确定性失败处理。
    if type(exc).__name__ == _SOFT_TIME_LIMIT_EXCEEDED:
        return FailureKind(error_class=TIMEOUT, transient=False)
    # 契约自带的 retryable 标记（如 UPSTREAM_TIMEOUT、UPSTREAM_UNAVAILABLE）。
    if isinstance(exc, DomainError):
        return FailureKind(
            error_class=TRANSIENT if exc.retryable else PERMANENT, transient=exc.retryable
        )
    # 模型网关：超时与传输错误可重试；429 / 5xx 可重试；其余 4xx 是请求本身的问题。
    if isinstance(exc, httpx.TimeoutException | httpx.TransportError):
        return FailureKind(error_class=TRANSIENT, transient=True)
    if isinstance(exc, httpx.HTTPStatusError):
        retryable = exc.response.status_code >= 500 or exc.response.status_code == 429
        return FailureKind(error_class=TRANSIENT if retryable else PERMANENT, transient=retryable)
    # 数据库连接层：断连、无法连接可重试；约束冲突等数据问题不重试。
    if isinstance(exc, OperationalError | InterfaceError):
        return FailureKind(error_class=TRANSIENT, transient=True)
    if isinstance(exc, DBAPIError):
        return FailureKind(error_class=PERMANENT, transient=False)
    # 本地等待超时与连接错误可重试；其余 OSError（如磁盘）不重试。
    if isinstance(exc, asyncio.TimeoutError | ConnectionError):
        return FailureKind(error_class=TRANSIENT, transient=True)
    return FailureKind(error_class=PERMANENT, transient=False)
