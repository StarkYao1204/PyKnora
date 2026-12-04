"""HTTP 层问答冒烟：合并端点（stream 标志）真实路由 + 假容器。

覆盖：SSE 帧顺序（meta → delta… → citations → done）、citations 不含正文、
同步模式与流式同源（同一事件流聚合）、运行记录收尾。
"""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pyknora.contracts.enums import ActorType, Role
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import SourceExcerpt, SourceLocator, SourceRef
from pyknora.contracts.retrieval import Evidence
from pyknora.modules.models.providers.chat import ChatProvider
from pyknora.modules.qa.api import router
from pyknora.shared.web.dependencies import current_context, get_authz, require_csrf


def _parse_frames(body: str) -> list[tuple[str, dict]]:
    frames = []
    for chunk in body.strip().split("\n\n"):
        event = ""
        data = ""
        for line in chunk.splitlines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data = line[6:]
        if event:
            frames.append((event, json.loads(data)))
    return frames


class _RunPort:
    def __init__(self) -> None:
        self.finished: list[str] = []

    async def start(self, spec, tx=None):
        del tx
        return SimpleNamespace(run_id=uuid.uuid4(), request_id=spec.context.request_id)

    async def finish(self, ctx, run_id, outcome, tx=None):
        del ctx, run_id, tx
        self.finished.append(outcome.status.value)

    async def audit(self, event, tx=None):
        del event, tx


def _build_client():
    workspace = uuid.uuid4()
    kb = uuid.uuid4()
    ctx = AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=workspace,
        role=Role.WORKSPACE_ADMIN,
    )
    source = SourceRef(
        workspace_id=workspace,
        kb_id=kb,
        document_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        chunk_id=uuid.uuid4(),
    )
    evidence = [
        Evidence(
            ref=source,
            text="每月 15 日发薪。",
            locator=SourceLocator(kind="SECTION", section_path=["员工手册"]),
            title="员工手册",
            score=0.9,
            rank=1,
        )
    ]

    async def authorized_search(*args, **kwargs):
        del args, kwargs
        return evidence

    async def require_kbs(*args, **kwargs):
        del args, kwargs
        return None

    async def get_excerpt(context, ref):
        del context, ref
        return SourceExcerpt(
            ref=source,
            title="员工手册",
            locator=SourceLocator(kind="SECTION", section_path=["员工手册"]),
            text="每月 15 日发薪。",
        )

    runtime = SimpleNamespace(provider="mock", model_name="mock-chat")

    async def get_runtime(*args):
        del args
        return runtime

    engine = create_async_engine("sqlite+aiosqlite://")

    async def _ddl() -> None:
        async with engine.begin() as connection:
            await connection.exec_driver_sql(
                "CREATE TABLE qa_conversations ("
                "conversation_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, "
                "actor_id TEXT NOT NULL, kb_ids TEXT NOT NULL, title TEXT, "
                "created_at TEXT NOT NULL)"
            )
            await connection.exec_driver_sql(
                "CREATE TABLE qa_messages ("
                "message_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, "
                "conversation_id TEXT NOT NULL, run_id TEXT, role TEXT NOT NULL, "
                "content TEXT NOT NULL, citations TEXT NOT NULL, status TEXT NOT NULL, "
                "answer_kind TEXT NOT NULL DEFAULT 'ANSWER', "
                "cancel_requested INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL)"
            )
            await connection.exec_driver_sql(
                "CREATE TABLE retrieval_settings ("
                "workspace_id TEXT PRIMARY KEY, top_k INTEGER NOT NULL, "
                "min_score REAL NOT NULL, rrf_min_score REAL NOT NULL DEFAULT 0)"
            )

    import asyncio

    asyncio.run(_ddl())
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    container = SimpleNamespace(
        session_factory=session_factory,
        settings=SimpleNamespace(
            retrieval_top_k=10,
            retrieval_min_score=0.0,
            retrieval_rrf_min_score=0.0,
            run_max_seconds=120,
            run_max_output_tokens=2048,
        ),
        chat_provider=ChatProvider(get_runtime),
        authorized_search=authorized_search,
        authz=SimpleNamespace(require_kbs=require_kbs),
        content_reader=SimpleNamespace(get_excerpt=get_excerpt),
        run=_RunPort(),
    )
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[current_context] = lambda: ctx
    app.dependency_overrides[get_authz] = lambda: container.authz
    app.dependency_overrides[require_csrf] = lambda: None
    app.state.container = container
    app.state.settings = container.settings
    return app, container, engine, workspace, kb


def test_stream_flag_emits_ordered_events() -> None:
    app, container, engine, workspace, kb = _build_client()
    try:
        with TestClient(app) as client:
            response = client.post(
                f"/api/v1/workspaces/{workspace}/qa/ask",
                json={"query": "发薪日？", "kb_ids": [str(kb)], "stream": True},
            )
            assert response.status_code == 200, response.text
            frames = _parse_frames(response.text)
            types = [name for name, _ in frames]
            assert types[0] == "meta"
            assert types[-2] == "citations"
            assert types[-1] == "done"
            assert sum(1 for name in types if name in {"done", "error"}) == 1
            assert frames[0][1]["run_id"] == frames[-1][1]["run_id"]
            assert "发薪日" in "".join(data["text"] for name, data in frames if name == "delta")
            items = frames[-2][1]["items"]
            assert items and "text" not in items[0] and len(items[0]["quote_hash"]) == 64
            assert frames[-1][1]["answer_kind"] == "ANSWER"
            assert container.run.finished == ["COMPLETED"]
    finally:
        import asyncio

        asyncio.run(engine.dispose())


def test_sync_mode_aggregates_same_stream() -> None:
    app, container, engine, workspace, kb = _build_client()
    try:
        with TestClient(app) as client:
            response = client.post(
                f"/api/v1/workspaces/{workspace}/qa/ask",
                json={"query": "发薪日？", "kb_ids": [str(kb)]},
            )
            assert response.status_code == 200, response.text
            data = response.json()
            assert data["answer_kind"] == "ANSWER"
            assert data["status"] == "COMPLETED"
            assert data["grounded"] is True
            assert data["citations"] and "text" not in data["citations"][0]
            assert "发薪日" in data["answer"]
            assert container.run.finished == ["COMPLETED"]
    finally:
        import asyncio

        asyncio.run(engine.dispose())
