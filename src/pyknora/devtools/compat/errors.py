"""错误体系再导出门面：直接采用真实 ``pyknora.contracts.errors``。

注意：真实 ``DomainError`` 用 ``status`` 属性与 ``status=`` 关键字（非镜像的 http_status）。
"""

from __future__ import annotations

from pyknora.contracts.errors import (
    ERROR_HTTP_STATUS,
    ApiError,
    DomainError,
    FailureView,
)

__all__ = [
    "ERROR_HTTP_STATUS",
    "ApiError",
    "DomainError",
    "FailureView",
]
