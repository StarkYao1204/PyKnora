"""文档版本判定（VersionJudgePort）与发布切换（PublishPort）实现（FR-S1-02 / FR-S1-03）。

提供：
- ``KnowledgeVersionJudge``：按 ``(workspace_id, kb_id, document_name)`` 与 ``content_sha256``
  判定 ``NEW`` / ``UNCHANGED`` / ``CHANGED``。
- ``KnowledgePublisher``：将目标版本置为 ``READY`` 并原子切换 ``documents.active_version_id``。

两者的 ``tx`` 参数均兼容 ``AsyncSession``、``AsyncConnection`` 以及带 ``.session`` 的
``Transaction`` 对象，便于与 ``IngestionRuntime`` 和 ``KnowledgeService`` 同事务复用连接。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select, update

from pyknora.contracts.common import Ack
from pyknora.contracts.enums import VersionStatus, VersionVerdict
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import VersionDecision, VersionRef
from pyknora.modules.knowledge.models import Document, DocumentVersion
from pyknora.shared.web.errors import not_found


def _executor(tx: Any) -> Any:
    """从 AsyncSession / Transaction / AsyncConnection 取出可执行 SQL 的句柄。"""
    return getattr(tx, "session", tx)


class KnowledgeVersionJudge:
    """实现 ``VersionJudgePort``：同内容去重、变更生新版、无命中新建。"""

    async def judge_version(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        document_name: str,
        content_sha256: str,
        tx: object,
    ) -> VersionDecision:
        exe = _executor(tx)
        doc_stmt = select(Document.document_id, Document.active_version_id).where(
            Document.workspace_id == ctx.workspace_id,
            Document.kb_id == kb_id,
            Document.title == document_name,
            Document.deleted_at.is_(None),
        )
        doc_row = (await exe.execute(doc_stmt)).first()
        if doc_row is None:
            return VersionDecision(
                verdict=VersionVerdict.NEW,
                document_id=None,
                version_id=None,
                content_sha256=content_sha256,
            )

        document_id, active_version_id = doc_row.document_id, doc_row.active_version_id
        current_ver = None
        if active_version_id is not None:
            ver_stmt = select(
                DocumentVersion.version_id, DocumentVersion.content_sha256
            ).where(DocumentVersion.version_id == active_version_id)
            current_ver = (await exe.execute(ver_stmt)).first()
        if current_ver is None:
            latest_stmt = (
                select(DocumentVersion.version_id, DocumentVersion.content_sha256)
                .where(DocumentVersion.document_id == document_id)
                .order_by(DocumentVersion.version_no.desc())
                .limit(1)
            )
            current_ver = (await exe.execute(latest_stmt)).first()

        if current_ver is not None and current_ver.content_sha256 == content_sha256:
            return VersionDecision(
                verdict=VersionVerdict.UNCHANGED,
                document_id=document_id,
                version_id=current_ver.version_id,
                content_sha256=content_sha256,
            )

        return VersionDecision(
            verdict=VersionVerdict.CHANGED,
            document_id=document_id,
            version_id=current_ver.version_id if current_ver is not None else None,
            content_sha256=content_sha256,
        )


class KnowledgePublisher:
    """实现 ``PublishPort``：新版本就绪后原子切换 ``documents.active_version_id``。"""

    async def activate_version(
        self, ctx: AuthContext, ref: VersionRef, tx: object
    ) -> Ack:
        exe = _executor(tx)
        doc_stmt = select(Document.document_id).where(
            Document.document_id == ref.document_id,
            Document.kb_id == ref.kb_id,
            Document.workspace_id == ctx.workspace_id,
            Document.deleted_at.is_(None),
        )
        if (await exe.execute(doc_stmt)).first() is None:
            raise not_found("文档不存在。")

        ver_stmt = select(DocumentVersion.version_id).where(
            DocumentVersion.version_id == ref.version_id,
            DocumentVersion.document_id == ref.document_id,
        )
        if (await exe.execute(ver_stmt)).first() is None:
            raise not_found("文档版本不存在。")

        await exe.execute(
            update(DocumentVersion)
            .where(DocumentVersion.version_id == ref.version_id)
            .values(status=VersionStatus.READY.value)
        )
        await exe.execute(
            update(Document)
            .where(Document.document_id == ref.document_id)
            .values(active_version_id=ref.version_id)
        )
        return Ack(ok=True)
