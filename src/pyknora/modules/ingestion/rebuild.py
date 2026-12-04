"""索引重建用的「重新解析 + 切片」端口实现。

只读 ``source_blobs`` 原件、复用现有解析器与切片器，不写任何表；
嵌入、写索引与写切片由检索侧的重建服务在事务内完成。
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import SourceType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import ChunkPolicy, ParsedContent, TextChunk
from pyknora.contracts.knowledge import VersionRef
from pyknora.modules.ingestion.chunking import TextChunker, chunk_policy_for
from pyknora.modules.ingestion.models import SourceBlob
from pyknora.modules.ingestion.parsing import FileParser
from pyknora.shared.web.errors import not_found


class FileChunkBuilder:
    """按版本读取原件并按目标策略重新解析、切片。"""

    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        parser: FileParser,
        chunker: TextChunker | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._parser = parser
        self._chunker = chunker or TextChunker()

    async def build(
        self, ctx: AuthContext, ref: VersionRef, policy: ChunkPolicy
    ) -> tuple[ParsedContent, list[TextChunk]]:
        async with self._session_factory() as db:
            blob = await db.get(SourceBlob, ref.version_id)
            if blob is None or blob.workspace_id != ref.workspace_id:
                raise not_found("原文快照不存在，无法重建该版本。")
            raw = bytes(blob.content)
        parsed = await self._parser.parse(ctx, raw, SourceType.FILE)
        effective = chunk_policy_for(parsed, policy)
        chunks = await self._chunker.chunk(ctx, parsed, effective)
        return parsed, chunks


__all__ = ["FileChunkBuilder"]
