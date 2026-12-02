"""端口再导出门面：直接采用真实 ``pyknora.contracts.*`` 的 Protocol。

真实端口以 ``def ... -> Awaitable[T]`` 声明异步；Fake 以 ``async def`` 实现，
二者语义等价（反射守护据此比对）。新增端口（VersionJudge/Publish/Generation/
DocumentParser/Chunker）的 Fake 由 A/B/C 在 M1 提供，暂不列入 STREAMLINED_PORTS。
"""

from __future__ import annotations

from typing import Any

from pyknora.contracts.identity import AuthzPort
from pyknora.contracts.knowledge import ContentReader
from pyknora.contracts.models import ModelConfigPort, ModelProviderPort
from pyknora.contracts.retrieval import IndexWritePort, RetrievalPort
from pyknora.contracts.runtime import RunPort

STREAMLINED_PORTS: dict[str, type[Any]] = {
    "AuthzPort": AuthzPort,
    "ModelConfigPort": ModelConfigPort,
    "RunPort": RunPort,
    "ContentReader": ContentReader,
    "IndexWritePort": IndexWritePort,
    "ModelProviderPort": ModelProviderPort,
    "RetrievalPort": RetrievalPort,
}

__all__ = [
    "STREAMLINED_PORTS",
    "AuthzPort",
    "ContentReader",
    "IndexWritePort",
    "ModelConfigPort",
    "ModelProviderPort",
    "RetrievalPort",
    "RunPort",
]
