"""把库里已有文档灌进索引，供 RAG 评测集使用（可重复运行，已索引的会跳过）。

用法：
    uv run python scripts/prepare_rag_eval.py            # 增量灌库
    uv run python scripts/prepare_rag_eval.py --reset    # 清空本脚本写入的索引后重灌

只走项目自己的 IngestionRuntime：解析 -> 切片 -> 百炼 Embedding -> 写 search_entries。
默认按 Markdown 章节切片，每片最多 12 行有效内容，便于按事实定位证据。
"""

from __future__ import annotations

import asyncio
import sys
import uuid

from sqlalchemy import text

from pyknora.app.container import build_container
from pyknora.contracts.enums import ActorType, JobStatus, JobType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import ChunkPolicy
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.modules.ingestion.models import IngestJob
from pyknora.settings import Settings

POLICY = ChunkPolicy(chunk_size=12, chunk_overlap=2, strategy="SECTION")
MAX_ATTEMPTS = 3


async def main() -> None:
    settings = Settings()
    container = build_container(settings)
    # 脚本内覆盖默认策略：默认 LINES/800 行会把整篇文档切成一大块，评测粒度太粗。
    container.ingestion._policy = POLICY

    if "--reset" in sys.argv:
        async with container.session_factory() as db:
            await db.execute(text("delete from search_entries"))
            await db.execute(text("delete from job_attempts"))
            await db.execute(text("delete from ingest_jobs where idempotency_key like 'eval-seed:%'"))
            await db.commit()
        print("已清空索引与本脚本产生的入库任务")

    async with container.session_factory() as db:
        result = await db.execute(
            text(
                "select d.document_id, d.workspace_id, d.kb_id, d.active_version_id, "
                "d.title, w.name as ws_name, k.name as kb_name "
                "from documents d "
                "join workspaces w on w.workspace_id = d.workspace_id "
                "join knowledge_bases k on k.kb_id = d.kb_id "
                "where d.deleted_at is null and d.active_version_id is not null "
                "order by w.name, k.name, d.title"
            )
        )
        documents = [dict(zip(result.keys(), row)) for row in result]
        result = await db.execute(text("select distinct document_id from search_entries"))
        indexed_docs = {row[0] for row in result}

    print(f"待处理文档 {len(documents)} 篇")
    succeeded = 0
    for row in documents:
        if row["document_id"] in indexed_docs:
            print(f"  跳过（已索引）: {row['title']}")
            continue
        ctx = AuthContext(
            request_id=uuid.uuid4(),
            actor_type=ActorType.SERVICE,
            actor_id=uuid.uuid4(),
            workspace_id=row["workspace_id"],
        )
        await container.ensure_default_generation(ctx, row["kb_id"])

        outcome = None
        for attempt_no in range(1, MAX_ATTEMPTS + 1):
            job_id = uuid.uuid4()
            payload = JobPayloadV1(
                job_id=job_id,
                job_type=JobType.INGEST_FILE,
                workspace_id=row["workspace_id"],
                kb_id=row["kb_id"],
                document_id=row["document_id"],
                version_id=row["active_version_id"],
                target_id=row["active_version_id"],
                expected_attempt_no=1,
                request_id=ctx.request_id,
                actor_type=ActorType.SERVICE,
                actor_id=ctx.actor_id,
            )
            async with container.session_factory() as db:
                db.add(
                    IngestJob(
                        job_id=job_id,
                        workspace_id=row["workspace_id"],
                        kb_id=row["kb_id"],
                        job_type=JobType.INGEST_FILE.value,
                        status=JobStatus.QUEUED.value,
                        expected_attempt_no=1,
                        idempotency_key=f"eval-seed:{row['workspace_id']}:{job_id}",
                        payload=payload.model_dump(mode="json"),
                        target_id=row["active_version_id"],
                    )
                )
                await db.commit()
            outcome = await container.ingestion.run(payload)
            if outcome.status is JobStatus.SUCCEEDED:
                break
            if attempt_no < MAX_ATTEMPTS:
                print(f"  [重试 {attempt_no}] {row['title']}: {outcome.reason}")

        mark = "OK" if outcome is not None and outcome.status is JobStatus.SUCCEEDED else "FAIL"
        print(
            f"  [{mark}] {row['ws_name']}/{row['kb_name']}/{row['title']}: "
            f"chunks={outcome.written if outcome else 0}, reason={outcome.reason if outcome else ''}"
        )
        if mark == "OK":
            succeeded += 1
            indexed_docs.add(row["document_id"])

    async with container.session_factory() as db:
        result = await db.execute(text("select count(*) from search_entries"))
        total = result.scalar()
        result = await db.execute(
            text(
                "select k.name, count(*) from search_entries s "
                "join knowledge_bases k on k.kb_id = s.kb_id group by k.name order by k.name"
            )
        )
        by_kb = result.all()
    print(f"\n成功 {succeeded}/{len(documents)}，search_entries 共 {total} 条")
    for name, count in by_kb:
        print(f"  {name}: {count}")
    await container.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
