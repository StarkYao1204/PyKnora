"""documents.py —— B 域文档/版本/切片确定性种子。

为 B 单测、C 检索开发、D 端到端场景提供「固定 ID、固定内容、可重复」的
文档、版本、切片样例。四人复用同一份种子，避免各自造数据口径不一致。

本期只覆盖 TXT / MD 文本解析路径。

状态：dataclass 先行（可运行）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pyknora.contracts.common import SourceLocator, SourceRef
from pyknora.contracts.enums import SourceType, VersionStatus
from pyknora.contracts.knowledge import DocumentChunk, DocumentVersion

# 固定工作区 / 知识库（与 D 的双租户种子保持约定，实际值以 tenants.py 为准）
SEED_WORKSPACE_ID = "10000000-0000-4000-8000-000000000001"
SEED_KB_ID = "10000000-0000-4000-8000-000000000020"
SEED_DOCUMENT_ID = "10000000-0000-4000-8000-000000000040"
SEED_VERSION_ID = "10000000-0000-4000-8000-000000000041"

# 固定文档内容（TXT，含多行，便于验证行号锚点）
SEED_TXT_FILENAME = "policy.txt"
SEED_TXT_CONTENT = (
    "一线城市住宿费标准\n"
    "北京：500 元/晚\n"
    "上海：480 元/晚\n"
    "广州：420 元/晚\n"
)

SEED_MD_FILENAME = "handbook.md"
SEED_MD_CONTENT = (
    "# 差旅手册\n"
    "\n"
    "## 住宿\n"
    "\n"
    "一线城市住宿费标准见政策文件。\n"
)


@dataclass(frozen=True)
class SeedDocument:
    """一个固定文档 + 其版本 + 切片的完整样例。"""

    workspace_id: str
    kb_id: str
    document_id: str
    filename: str
    version: DocumentVersion
    chunks: list[DocumentChunk] = field(default_factory=list)


def build_txt_document() -> SeedDocument:
    """构造一个 READY 状态的 TXT 文档及其切片（行号锚点）。"""
    version = DocumentVersion(
        workspace_id=SEED_WORKSPACE_ID,
        kb_id=SEED_KB_ID,
        document_id=SEED_DOCUMENT_ID,
        version_id=SEED_VERSION_ID,
        version_no=1,
        status=VersionStatus.READY,
        source_type=SourceType.FILE,
        sha256="f" * 64,
    )
    chunks = [
        DocumentChunk(
            workspace_id=SEED_WORKSPACE_ID,
            kb_id=SEED_KB_ID,
            document_id=SEED_DOCUMENT_ID,
            version_id=SEED_VERSION_ID,
            chunk_id="10000000-0000-4000-8000-000000000050",
            chunk_ordinal=1,
            text=SEED_TXT_CONTENT,
            locator=SourceLocator(kind="TEXT_LINES", line_start=1, line_end=4),
            attempt_id="10000000-0000-4000-8000-000000000060",
        ),
    ]
    return SeedDocument(
        workspace_id=SEED_WORKSPACE_ID,
        kb_id=SEED_KB_ID,
        document_id=SEED_DOCUMENT_ID,
        filename=SEED_TXT_FILENAME,
        version=version,
        chunks=chunks,
    )


def build_md_document() -> SeedDocument:
    """构造一个 QUEUED 状态的 MD 文档（尚无切片）。"""
    version = DocumentVersion(
        workspace_id=SEED_WORKSPACE_ID,
        kb_id=SEED_KB_ID,
        document_id="10000000-0000-4000-8000-000000000070",
        version_id="10000000-0000-4000-8000-000000000071",
        version_no=1,
        status=VersionStatus.QUEUED,
        source_type=SourceType.FILE,
    )
    return SeedDocument(
        workspace_id=SEED_WORKSPACE_ID,
        kb_id=SEED_KB_ID,
        document_id="10000000-0000-4000-8000-000000000070",
        filename=SEED_MD_FILENAME,
        version=version,
        chunks=[],
    )


def source_ref_from_chunk(chunk: DocumentChunk) -> SourceRef:
    """从切片构造 SourceRef（供 C 检索/引用测试使用）。"""
    return SourceRef(
        workspace_id=chunk.workspace_id,
        kb_id=chunk.kb_id,
        document_id=chunk.document_id,
        version_id=chunk.version_id,
        chunk_id=chunk.chunk_id,
    )
