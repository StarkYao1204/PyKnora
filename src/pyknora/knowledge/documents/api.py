"""上传、列表、状态、批量、下载（S-B2 路由骨架）。

本期以「返回契约 DTO」为目标，不接 FastAPI 装饰器（等 A-01 的 app 装配就绪）。
api 层职责：把 service 结果映射为《01-统一接口契约》§3 的 DTO 与错误语义。

- 同名冲突：409 `CONFIRMATION_REQUIRED` + confirmation_token（本期返回占位令牌）。
- 超限/格式：413 `FILE_TOO_LARGE` / 415 `UNSUPPORTED_FILE_TYPE`（校验在 service 上层）。
- 列表：按 status 筛选，返回 `Page<DocumentView>` 语义（本期返回 list 便于自测）。

状态：dataclass 先行（可运行）；后续接 FastAPI 时保持返回形状不变。
"""

from __future__ import annotations

from typing import Optional

from pyknora.contracts.enums import VersionStatus
from pyknora.contracts.knowledge import DocumentView, IngestionJobView, SourceArchiveView

from .repository import DocumentRepository
from .service import DocumentNotFoundError, DocumentService, SourceArchiveService


class NameConflictError(Exception):
    """同名冲突（对应 409 CONFIRMATION_REQUIRED）。"""

    def __init__(self, confirmation_token: str) -> None:
        super().__init__("name conflict")
        self.confirmation_token = confirmation_token


def to_document_view(doc: object, latest_status: VersionStatus, latest_job_id: Optional[str]) -> DocumentView:
    """把领域 Document 映射为公开 DocumentView。"""
    d = doc  # type: ignore[assignment]
    return DocumentView(
        document_id=d.document_id,
        kb_id=d.kb_id,
        filename=d.filename,
        status=latest_status,
        active_version_id=d.active_version_id,
        latest_job_id=latest_job_id,
    )


class DocumentApi:
    """文档接口层。"""

    def __init__(self, service: DocumentService) -> None:
        self._service = service

    def upload(
        self,
        workspace_id: str,
        kb_id: str,
        document_id: str,
        filename: str,
        version_id: str,
        sha256: str = "",
        overwrite: bool = False,
    ) -> dict:
        """上传登记，返回 UploadAccepted 语义 {document, job}。"""
        result = self._service.upload(
            workspace_id, kb_id, document_id, filename, version_id, sha256, overwrite
        )
        job = IngestionJobView(
            job_id="job-" + version_id,
            document_id=document_id,
            version_id=version_id,
            status="QUEUED",
        )
        doc_view = to_document_view(result.document, result.version.status, job.job_id)
        return {"document": doc_view, "job": job}

    def list_documents(
        self,
        workspace_id: str,
        kb_id: str,
        status: Optional[str] = None,
    ) -> list[DocumentView]:
        docs = self._service.list_documents(workspace_id, kb_id, status)
        out: list[DocumentView] = []
        for d in docs:
            versions = self._service._repo.list_versions(d.document_id)
            latest_status = versions[-1].status if versions else VersionStatus.QUEUED
            out.append(to_document_view(d, latest_status, None))
        return out

    def get_document(self, workspace_id: str, kb_id: str, document_id: str) -> DocumentView:
        doc = self._service.get_document(workspace_id, kb_id, document_id)
        versions = self._service._repo.list_versions(document_id)
        latest_status = versions[-1].status if versions else VersionStatus.QUEUED
        return to_document_view(doc, latest_status, None)


def to_source_archive_view(archive: object) -> SourceArchiveView:
    """把领域 SourceArchive 映射为公开 SourceArchiveView。

    注意：不返回 storage_key 之外的主机路径，storage_key 本身是内部不透明键，
    按契约保留（真实文件流由受控下载接口单独提供）。
    """
    a = archive  # type: ignore[assignment]
    return SourceArchiveView(
        workspace_id=a.workspace_id,
        kb_id=a.kb_id,
        document_id=a.document_id,
        version_id=a.version_id,
        source_archive_id=a.source_archive_id,
        storage_key=a.storage_key,
        filename=a.filename,
        media_type=a.media_type,
        size_bytes=a.size_bytes,
        sha256=a.sha256,
    )


class SourceArchiveApi:
    """来源归档接口层（S-B3）。"""

    def __init__(self, service: SourceArchiveService) -> None:
        self._service = service

    def get_source(
        self,
        workspace_id: str,
        kb_id: str,
        version_id: str,
    ) -> SourceArchiveView:
        """按版本返回来源归档元数据（对应 GET K/documents/{id}/source 的元数据语义）。"""
        archive = self._service.get_by_version(workspace_id, kb_id, version_id)
        return to_source_archive_view(archive)
