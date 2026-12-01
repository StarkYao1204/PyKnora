"""双索引就绪后原子切换版本（S-B5）。

发布协调器：只有向量 + 关键词双索引都写入成功（就绪）后，才以条件更新切换
`active_version_id`；任一索引写入失败则抛错、不切换、旧版保留可用。

本期用 Fake IndexWritePort 独立开发；后续 C 冻结真实 `IndexWritePort` 后，
`Publisher` 通过同一方法签名对接真实实现，业务逻辑不变。

状态：dataclass 先行（可运行）。
"""

from __future__ import annotations

from typing import Protocol

from pyknora.contracts.knowledge import DocumentChunk
from pyknora.knowledge.documents.models import DocumentVersion


class IndexWritePort(Protocol):
    """C 域索引写入端口的消费侧视图（B 视角的最小依赖）。

    注意：这是 B 侧对 C 端口的「最小消费签名」抽象，供 Fake 与后续真实实现对接；
    真正的端口契约由 C 在其任务中冻结，B 不越界定义/修改 C 的契约。
    """

    def upsert_pending(self, attempt: object, entries: list[object], tx: object = None) -> None:
        """写入双索引（向量 + 关键词）。"""
        ...

    def delete_version(self, ref: object, tx: object = None) -> None:
        """删除某版本索引条目。"""
        ...


class PublishError(Exception):
    """发布失败（双索引未就绪），旧版保留。"""


class Publisher:
    """发布协调器（B 侧）。

    依赖注入 index_port 与 active_version 切换回调，避免直接依赖 repository，
    便于用 Fake 端口独立自测。
    """

    def __init__(self, index_port: object, switch_active) -> None:
        self._index_port = index_port
        self._switch_active = switch_active

    def publish(
        self,
        version: DocumentVersion,
        chunks: list[DocumentChunk],
        attempt: object = None,
    ) -> None:
        """发布一个版本：先写双索引，成功后才切换 active_version_id。

        失败（任一索引写失败）抛 PublishError，不调用 switch_active，旧版保留。
        """
        try:
            self._index_port.upsert_pending(attempt, chunks, None)
        except Exception as exc:  # noqa: BLE001 - 捕获 Fake/真实端口统一失败
            raise PublishError(f"index write failed: {exc}") from exc

        # 双索引写入成功 -> 条件切换 active_version_id
        self._switch_active(version.document_id, version.version_id)
