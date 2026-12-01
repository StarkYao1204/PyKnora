"""12 个跨域 Protocol 端口。

本期（精简方案 P0）只落地 B 侧作为生产者的 `ContentReader` 端口签名，
其余端口（AuthzPort / ModelConfigPort / RunPort / IndexWritePort /
ModelProviderPort / RetrievalPort / PageQualityPort / VisionPort 等）
由各自生产者（A/C/D）在对应任务中实现，B 不越界。

B 侧端口职责：
- 提供：ContentReader（B → C）
- 消费：AuthzPort、ModelConfigPort、RunPort（A）；ModelProviderPort.embed_texts、
  IndexWritePort.upsert_pending/delete_version（C）——这些签名待 A/C 冻结后再接入。

状态：dataclass/Protocol 先行（可运行）。后续切换 Pydantic 或引入依赖注入容器时，
保持方法签名不变，仅替换实现。
"""

from __future__ import annotations

from typing import Protocol

from .common import ActiveScope, SourceExcerpt, SourceRef


class ContentReader(Protocol):
    """B 提供给 C 的检索范围与原文片段读取端口（接口契约 §5）。

    - active_scope: 在同一数据库快照内返回当前有效版本过滤条件，供两路召回使用。
    - get_excerpt: 引用二次鉴权，校验切片、活动版本与原件归属，失败返回稳定领域错误。

    本期只冻结签名；真实实现由 B 在 P2/P3 提供，C 可先用 Fake 开发。
    """

    async def active_scope(self, scope: object, tx: object) -> ActiveScope:
        """根据授权范围（AuthorizedScope）返回当前有效版本过滤视图。

        scope 类型在 A 域冻结后替换为 AuthorizedScope；tx 为事务连接。
        """
        ...

    async def get_excerpt(self, ctx: object, source_ref: SourceRef) -> SourceExcerpt:
        """按 SourceRef 二次鉴权并返回净化原文片段。

        ctx 类型在 A 域冻结后替换为 AuthContext。
        """
        ...
