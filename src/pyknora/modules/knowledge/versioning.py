"""文档版本判定（VersionJudgePort）、发布切换（PublishPort）与版本状态（VersionStatusPort）。

提供：
- ``KnowledgeVersionJudge``：按 ``(workspace_id, kb_id, document_name)`` 与 ``content_sha256``
  判定 ``NEW`` / ``UNCHANGED`` / ``CHANGED``。
- ``KnowledgePublisher``：将目标版本置为 ``READY``，并在它是最新未失败版本时切换
  ``documents.active_version_id``（旧任务晚到不会把指针拨回去）。
- ``KnowledgeVersionStatus``：入库流水线驱动 QUEUED / PARSING / FAILED 之间的流转。

``tx`` 参数兼容 ``AsyncSession``、``AsyncConnection`` 以及带 ``.session`` 的 ``Transaction`` 对象，
便于与 ``IngestionRuntime`` 和 ``KnowledgeService`` 同事务复用连接。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select, update

from pyknora.contracts.common import Ack
from pyknora.contracts.enums import VersionStatus, VersionVerdict
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import VersionDecision, VersionRef
from pyknora.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase
from pyknora.shared.web.errors import not_found


def _executor(tx: Any) -> Any:
    """从 AsyncSession / Transaction / AsyncConnection 取出可执行 SQL 的句柄。"""
    return getattr(tx, "session", tx)


class KnowledgeVersionJudge:
    """实现 ``VersionJudgePort``：同内容去重、变更生新版、无命中新建。

    同一文档按「**知识库归属人** + 知识库 + 文件名」识别：文档归属人等于库归属人，
    管理员上传到用户库时命中的是用户已有文档，从而生成用户的新版本。
    """

    async def judge_version(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        document_name: str,
        content_sha256: str,
        tx: object,
    ) -> VersionDecision:
        exe = _executor(tx)
        kb = await exe.get(KnowledgeBase, kb_id)
        if kb is not None and kb.workspace_id != ctx.workspace_id:
            raise not_found("知识库不存在。")
        # 真实上传路径已由 authz 保证知识库存在；直接调用（单测/脚本）时按上传人归属。
        owner_user_id = (kb.owner_user_id if kb is not None else None) or ctx.actor_id
        doc_stmt = select(Document.document_id, Document.active_version_id).where(
            Document.workspace_id == ctx.workspace_id,
            Document.kb_id == kb_id,
            Document.owner_user_id == owner_user_id,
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
            ver_stmt = select(DocumentVersion.version_id, DocumentVersion.content_sha256).where(
                DocumentVersion.version_id == active_version_id
            )
            current_ver = (await exe.execute(ver_stmt)).first()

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


async def _has_newer_live_version(exe: Any, document_id: uuid.UUID, version_no: int) -> bool:
    """是否存在比 ``version_no`` 更新、且没有失败的版本。

    已失败的新版本不算：它不会再生效，旧版本晚到时仍应能顶上。
    """
    newer = await exe.execute(
        select(DocumentVersion.version_id)
        .where(
            DocumentVersion.document_id == document_id,
            DocumentVersion.status != VersionStatus.FAILED.value,
            DocumentVersion.version_no > version_no,
        )
        .limit(1)
    )
    return newer.first() is not None


class KnowledgePublisher:
    """实现 ``PublishPort``：新版本就绪后切换 ``documents.active_version_id``。

    带版本序号保护：同一文档的新版本先完成时，晚到的旧版本只把自己置为 READY，
    不切生效指针——否则旧任务会把已生效的新内容拨回去。
    """

    async def activate_version(self, ctx: AuthContext, ref: VersionRef, tx: object) -> Ack:
        exe = _executor(tx)
        doc_stmt = select(Document.document_id).where(
            Document.document_id == ref.document_id,
            Document.kb_id == ref.kb_id,
            Document.workspace_id == ctx.workspace_id,
            Document.deleted_at.is_(None),
        )
        if (await exe.execute(doc_stmt)).first() is None:
            raise not_found("文档不存在。")

        ver_stmt = select(DocumentVersion.version_no).where(
            DocumentVersion.version_id == ref.version_id,
            DocumentVersion.document_id == ref.document_id,
        )
        ver_row = (await exe.execute(ver_stmt)).first()
        if ver_row is None:
            raise not_found("文档版本不存在。")

        await exe.execute(
            update(DocumentVersion)
            .where(DocumentVersion.version_id == ref.version_id)
            .values(status=VersionStatus.READY.value)
        )
        if await _has_newer_live_version(exe, ref.document_id, ver_row.version_no):
            return Ack(ok=True)
        await exe.execute(
            update(Document)
            .where(Document.document_id == ref.document_id)
            .values(active_version_id=ref.version_id)
        )
        return Ack(ok=True)


class KnowledgeVersionStatus:
    """实现 ``VersionStatusPort``：入库流水线驱动 QUEUED / PARSING / FAILED。"""

    async def mark_parsing(self, ctx: AuthContext, ref: VersionRef, tx: object) -> Ack:
        await _executor(tx).execute(
            update(DocumentVersion)
            .where(
                DocumentVersion.version_id == ref.version_id,
                DocumentVersion.document_id == ref.document_id,
                DocumentVersion.status.in_(
                    [VersionStatus.QUEUED.value, VersionStatus.PARSING.value]
                ),
            )
            .values(status=VersionStatus.PARSING.value)
        )
        return Ack(ok=True)

    async def mark_queued(self, ctx: AuthContext, ref: VersionRef, tx: object) -> Ack:
        await _executor(tx).execute(
            update(DocumentVersion)
            .where(
                DocumentVersion.version_id == ref.version_id,
                DocumentVersion.document_id == ref.document_id,
                DocumentVersion.status != VersionStatus.READY.value,
            )
            .values(status=VersionStatus.QUEUED.value)
        )
        return Ack(ok=True)

    async def mark_failed(self, ctx: AuthContext, ref: VersionRef, tx: object) -> Ack:
        await _executor(tx).execute(
            update(DocumentVersion)
            .where(
                DocumentVersion.version_id == ref.version_id,
                DocumentVersion.document_id == ref.document_id,
                DocumentVersion.status != VersionStatus.READY.value,
            )
            .values(status=VersionStatus.FAILED.value)
        )
        return Ack(ok=True)
