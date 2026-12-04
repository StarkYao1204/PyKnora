"""失败分类测试：瞬时错误值得重试，确定性错误重跑只会再失败一次。"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError

from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.modules.ingestion.failures import (
    PERMANENT,
    TIMEOUT,
    TRANSIENT,
    FailureKind,
    classify_failure,
)


def _http_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://model.example/embeddings")
    return httpx.HTTPStatusError(
        f"{status}", request=request, response=httpx.Response(status, request=request)
    )


class SoftTimeLimitExceeded(Exception):
    """与 Celery 的软超时异常同名；分类器按类名识别，不依赖 celery 包。"""


@pytest.mark.parametrize(
    "exc, expected",
    [
        (httpx.ConnectTimeout("连接超时"), FailureKind(TRANSIENT, True)),
        (httpx.ReadTimeout("读超时"), FailureKind(TRANSIENT, True)),
        (httpx.ConnectError("连接被拒"), FailureKind(TRANSIENT, True)),
        (_http_error(503), FailureKind(TRANSIENT, True)),
        (_http_error(429), FailureKind(TRANSIENT, True)),
        (_http_error(400), FailureKind(PERMANENT, False)),
        (_http_error(401), FailureKind(PERMANENT, False)),
        (asyncio.TimeoutError(), FailureKind(TRANSIENT, True)),
        (ConnectionResetError(), FailureKind(TRANSIENT, True)),
        (OSError("磁盘满"), FailureKind(PERMANENT, False)),
        (ValueError("向量数量不一致"), FailureKind(PERMANENT, False)),
        (
            DomainError(ErrorCode.UPSTREAM_UNAVAILABLE, "上游不可用", retryable=True),
            FailureKind(TRANSIENT, True),
        ),
        (DomainError(ErrorCode.INVALID_STATE, "状态不对"), FailureKind(PERMANENT, False)),
        (SoftTimeLimitExceeded(), FailureKind(TIMEOUT, False)),
    ],
)
def test_classification(exc: Exception, expected: FailureKind) -> None:
    assert classify_failure(exc) == expected


def test_database_connection_errors_are_transient_but_data_errors_are_not() -> None:
    statement = "SELECT 1"
    parameters: dict = {}
    operational = OperationalError(
        statement, parameters, Exception("连接已断开"), connection_invalidated=True
    )
    assert classify_failure(operational) == FailureKind(TRANSIENT, True)
    assert classify_failure(
        InterfaceError(statement, parameters, Exception("无法连接"))
    ) == FailureKind(TRANSIENT, True)
    integrity = IntegrityError(statement, parameters, Exception("duplicate key"))
    assert classify_failure(integrity) == FailureKind(PERMANENT, False)
