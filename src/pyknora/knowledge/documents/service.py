"""文档/版本状态机与同名覆盖（S-B2）。

核心业务逻辑：
- 上传登记：新建文档 + 首个版本（QUEUED）。
- 同名覆盖：已存在同名文档时，旧版保持可用，生成新版本（独立 version_id）。
- 状态流转：QUEUED → PARSING → READY / FAILED；失败保留旧版可用。
- 列表/详情/状态筛选。

本期不接真实 DB（用 repository 内存实现）、不接 Authz（租户隔离由 repository 保证）、
不接索引写入（S-B5 才接 C 的 IndexWritePort）。

状态：dataclass 先行（可运行）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from pyknora.contracts.enums import SourceType, VersionStatus

from .models import Document, DocumentVersion
from .repository import DocumentRepository


class DocumentNotFoundError(Exception):
    """文档不存在（对应 404 NOT_FOUND）。"""


class VersionNotFoundError(Exception):
    """版本不存在（对应 404 / 410）。"""


@dataclass(frozen=True)
class UploadResult:
    """上传登记结果。"""

    document: Document
    version: DocumentVersion
    is_overwrite: bool


def _normalize_name(filename: str) -> str:
    """规范化名称键（去除首尾空白、统一小写用于比较）。"""
    return filename.strip().lower()


class DocumentService:
    """文档与版本服务。"""

    def __init__(self, repo: DocumentRepository) -> None:
        self._repo = repo

    def upload(
        self,
        workspace_id: str,
        kb_id: str,
        document_id: str,
        filename: str,
        version_id: str,
        sha256: str = "",
        overwrite: bool = False,
    ) -> UploadResult:
        """登记一次上传，返回文档 + 新版本。

        - 新文档：创建文档 + version_no=1 的版本。
        - 同名且未覆盖：旧文档仍在，新版本追加（version_no 递增）。
        - 覆盖：切换到新版本（active_version_id 指向新版本，旧版立即失效）。

        同名冲突的判断与确认令牌由 api 层处理；本方法只负责登记。
        """
        doc = self._repo.get_document(workspace_id, kb_id, document_id)
        if doc is None:
            doc = Document(
                workspace_id=workspace_id,
                kb_id=kb_id,
                document_id=document_id,
                filename=filename,
                normalized_name=_normalize_name(filename),
            )
            version_no = 1
        else:
            version_no = self._next_version_no(doc)

        version = DocumentVersion(
            workspace_id=workspace_id,
            kb_id=kb_id,
            document_id=document_id,
            version_id=version_id,
            version_no=version_no,
            status=VersionStatus.QUEUED,
            source_type=SourceType.FILE,
            sha256=sha256,
        )

        self._repo.save_document(doc)
        self._repo.add_version(version)

        is_overwrite = doc.active_version_id is not None
        if overwrite:
            self._repo.set_active_version(document_id, version_id)
            is_overwrite = True

        return UploadResult(document=doc, version=version, is_overwrite=is_overwrite)

    def transition_status(
        self,
        document_id: str,
        version_id: str,
        new_status: VersionStatus,
    ) -> DocumentVersion:
        """驱动版本状态流转（QUEUED → PARSING → READY/FAILED）。

        终态（READY/FAILED）不可回退；失败保留旧版（不切 active_version_id）。
        """
        version = self._repo.get_version(document_id, version_id)
        if version is None:
            raise VersionNotFoundError(version_id)

        if version.status in (VersionStatus.READY, VersionStatus.FAILED):
            return version  # 终态保持

        version.status = new_status
        return version

    def get_document(
        self,
        workspace_id: str,
        kb_id: str,
        document_id: str,
    ) -> Document:
        doc = self._repo.get_document(workspace_id, kb_id, document_id)
        if doc is None:
            raise DocumentNotFoundError(document_id)
        return doc

    def list_documents(
        self,
        workspace_id: str,
        kb_id: str,
        status: Optional[str] = None,
    ) -> list[Document]:
        return self._repo.list_documents(workspace_id, kb_id, status)

    def _next_version_no(self, doc: Document) -> int:
        versions = self._repo.list_versions(doc.document_id)
        return (versions[-1].version_no + 1) if versions else 1
