"""检索模式（Q11 A）：vector 只走向量一路，hybrid 才带关键词词元。"""

from __future__ import annotations

import uuid

from pyknora.contracts.enums import ActorType, GrantLevel
from pyknora.contracts.identity import AuthContext, AuthorizedScope
from pyknora.contracts.knowledge import ActiveScope
from pyknora.contracts.models import EmbeddingBatch
from pyknora.modules.retrieval.adapters import retrieval as adapter_module
from pyknora.modules.retrieval.adapters.retrieval import PostgresRecall


def _scope() -> ActiveScope:
    ctx = AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
    )
    return ActiveScope(
        scope=AuthorizedScope(context=ctx, kb_ids=[uuid.uuid4()], action=GrantLevel.READ)
    )


def _batch() -> EmbeddingBatch:
    return EmbeddingBatch(model_config_id=uuid.uuid4(), dimension=2, vectors=[[0.1, 0.2]])


async def _capture(monkeypatch, *, vector_only: bool) -> dict:
    captured: dict = {}

    async def fake_search_index(connection, **kwargs):
        del connection
        captured.update(kwargs)
        return []

    async def active_versions(scope):
        del scope
        return None

    monkeypatch.setattr(adapter_module, "search_index", fake_search_index)
    recall = PostgresRecall(object(), active_versions, candidate_limit=5, vector_only=vector_only)
    await recall(_scope(), "差旅报销标准", _batch())
    return captured


async def test_vector_mode_sends_no_keyword_tokens(monkeypatch) -> None:
    captured = await _capture(monkeypatch, vector_only=True)
    assert captured["keyword_tokens"] == []


async def test_hybrid_mode_sends_keyword_tokens(monkeypatch) -> None:
    captured = await _capture(monkeypatch, vector_only=False)
    assert captured["keyword_tokens"], "hybrid 模式必须带关键词词元"
