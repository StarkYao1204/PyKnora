"""documents/versions 读写。

定义 `DocumentRepository` Protocol 与内存 Fake 实现，供 S-B2 自测。

> 台账备注（S-B2）：
> 内存 Repository 仅用于 Fake 开发自测；不持久化、不支持多 Worker 共享数据。
> 后续接入 `shared/db` 时新增 `PostgreSQLDocumentRepository`，遵守同一套
> `DocumentRepository` Protocol，service / api 无改动。

状态：dataclass 先行（可运行）。
"""

from __future__ import annotations

from typing import Optional, Protocol

from .models import Document, DocumentVersion, SourceArchive


class DocumentRepository(Protocol):
    """文档与版本的持久化接口。

    service 依赖本接口而非具体实现，后续换 PostgreSQL 实现时契约不变。
    """

    def get_document(self, workspace_id: str, kb_id: str, document_id: str) -> Optional[Document]:
        """按租户 + 库 + 文档取文档（不存在返回 None）。"""
        ...

    def list_documents(
        self,
        workspace_id: str,
        kb_id: str,
        status: Optional[str] = None,
    ) -> list[Document]:
        """列出某库下的文档，可按最新版本状态筛选。"""
        ...

    def save_document(self, document: Document) -> None:
        """写入/覆盖文档（upsert）。"""
        ...

    def add_version(self, version: DocumentVersion) -> None:
        """新增一个版本。"""
        ...

    def get_version(self, document_id: str, version_id: str) -> Optional[DocumentVersion]:
        """按文档 + 版本取版本记录。"""
        ...

    def list_versions(self, document_id: str) -> list[DocumentVersion]:
        """列出某文档的全部版本，按 version_no 升序。"""
        ...

    def set_active_version(self, document_id: str, version_id: str) -> None:
        """切换文档的 active_version_id 到指定版本。"""
        ...


class SourceArchiveRepository(Protocol):
    """来源归档的持久化接口。

    归档按 version_id 强绑定：同一 version_id 只对应一条归档记录。
    service 依赖本接口，后续换 PostgreSQL 实现时契约不变。
    """

    def get_by_version(self, workspace_id: str, kb_id: str, version_id: str) -> Optional[SourceArchive]:
        """按租户 + 库 + 版本取来源归档（不存在返回 None）。"""
        ...

    def save(self, archive: SourceArchive) -> None:
        """写入/覆盖来源归档（按 version_id upsert）。"""
        ...


class InMemoryDocumentRepository:
    """内存 Fake 实现（仅自测，不持久化）。

    S-B2 提供文档/版本读写；S-B3 扩展来源归档读写。
    """

    def __init__(self) -> None:
        self._documents: dict[str, Document] = {}
        self._versions: dict[str, list[DocumentVersion]] = {}
        self._archives: dict[str, SourceArchive] = {}

    def get_document(self, workspace_id: str, kb_id: str, document_id: str) -> Optional[Document]:
        doc = self._documents.get(document_id)
        if doc is None:
            return None
        if doc.workspace_id != workspace_id or doc.kb_id != kb_id:
            return None  # 租户隔离：跨租户视为不存在
        return doc

    def list_documents(
        self,
        workspace_id: str,
        kb_id: str,
        status: Optional[str] = None,
    ) -> list[Document]:
        docs = [
            d
            for d in self._documents.values()
            if d.workspace_id == workspace_id and d.kb_id == kb_id and d.deleted_at is None
        ]
        if status is not None:
            filtered = []
            for d in docs:
                latest = self._latest_version(d.document_id)
                if latest is not None and latest.status.value == status:
                    filtered.append(d)
            docs = filtered
        return docs

    def save_document(self, document: Document) -> None:
        self._documents[document.document_id] = document

    def add_version(self, version: DocumentVersion) -> None:
        self._versions.setdefault(version.document_id, []).append(version)

    def get_version(self, document_id: str, version_id: str) -> Optional[DocumentVersion]:
        for v in self._versions.get(document_id, []):
            if v.version_id == version_id:
                return v
        return None

    def list_versions(self, document_id: str) -> list[DocumentVersion]:
        return sorted(self._versions.get(document_id, []), key=lambda v: v.version_no)

    def set_active_version(self, document_id: str, version_id: str) -> None:
        doc = self._documents.get(document_id)
        if doc is not None:
            doc.active_version_id = version_id

    def get_by_version(self, workspace_id: str, kb_id: str, version_id: str) -> Optional[SourceArchive]:
        archive = self._archives.get(version_id)
        if archive is None:
            return None
        if archive.workspace_id != workspace_id or archive.kb_id != kb_id:
            return None  # 租户隔离：跨租户视为不存在
        return archive

    def save(self, archive: SourceArchive) -> None:
        self._archives[archive.version_id] = archive

    def _latest_version(self, document_id: str) -> Optional[DocumentVersion]:
        versions = self.list_versions(document_id)
        return versions[-1] if versions else None
