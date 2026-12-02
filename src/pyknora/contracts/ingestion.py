"""M4 合规采集与解析入库的契约：页面质量复核与多模态识别的端口。

只放端口签名，不放实现。本模块尚未开工，字段类型待小组统一契约时补充。
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Protocol, runtime_checkable

from pyknora.contracts.identity import AuthContext


@runtime_checkable
class PageQualityPort(Protocol):
    def review_ocr(self, page: object, candidate: object, policy: object) -> Awaitable[object]: ...

    def review_vision(
        self, page: object, candidate: object, policy: object
    ) -> Awaitable[object]: ...


@runtime_checkable
class VisionPort(Protocol):
    def recognize(self, ctx: AuthContext, page: object, budget: object) -> Awaitable[object]: ...
