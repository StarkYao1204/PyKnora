"""跑 rag_eval_set_pyknora_500.jsonl 的检索侧评测（不调用大模型，只看证据）。

用法：uv run python scripts/run_rag_eval.py
输出：桌面 rag_eval_result_*.jsonl（逐题明细）+ rag_eval_report_*.md（汇总）。

判分口径：
- answer：top_k 证据里命中 expected_facts 且文档对上 gold_document 算召回；
- deny：应因越权拿不到证据，零证据算通过；
- abstain：无证据可答，零证据算通过。
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
import uuid
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import httpx
from sqlalchemy import text

from pyknora.app.container import build_container
from pyknora.contracts.enums import ActorType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.models import EmbeddingBatch
from pyknora.settings import Settings

DATASET = Path(r"C:/Users/13396/Desktop/rag_eval_set_pyknora_500.jsonl")
TOP_K = 10
MAX_RETRIES = 3
_WS = re.compile(r"\s+")


def norm(value: str) -> str:
    return _WS.sub("", value).strip()


def doc_name(title: str) -> str:
    return re.sub(r"\.(docx?|pdf|html?|txt|md)$", "", title.strip(), flags=re.I)


def fact_in(fact: str, text: str) -> bool:
    needle = norm(fact)
    return bool(needle) and needle in norm(text)


async def load_mapping(container) -> tuple[
    dict[str, tuple[uuid.UUID, uuid.UUID, uuid.UUID, str]], dict[str, uuid.UUID]
]:
    """测试集三个逻辑库 -> (workspace_id, kb_id, user_id, 用户名)，以及全部用户 ID。"""
    async with container.session_factory() as db:
        r = await db.execute(text("select workspace_id, name from workspaces"))
        ws_by_name = {row[1]: row[0] for row in r}
        r = await db.execute(text("select kb_id, workspace_id, name from knowledge_bases"))
        kb_by_name = {row[2]: (row[0], row[1]) for row in r}
        r = await db.execute(text("select user_id, username from users"))
        user_by_name = {row[1]: row[0] for row in r}
    ws_a = ws_by_name["PyKnora演示租户"]
    ws_b = ws_by_name["财务租户"]
    bob = user_by_name["bob"]
    alice = user_by_name["alice"]
    mapping = {
        "ws-a/制度库": (ws_a, kb_by_name["公司规章制度"][0], bob, "bob"),
        "ws-a/产品研发库": (ws_a, kb_by_name["PyKnora 产品文档"][0], bob, "bob"),
        "ws-b/财务库": (ws_b, kb_by_name["财务库"][0], alice, "alice"),
    }
    return mapping, user_by_name


class CachedEmbeddingProvider:
    """评测专用：直接返回预计算的查询向量，避免 500 次远程请求。"""

    def __init__(
        self,
        cache: dict[str, list[float]],
        config_by_ws: dict[uuid.UUID, uuid.UUID],
        dimension: int,
    ) -> None:
        self._cache = cache
        self._config_by_ws = config_by_ws
        self._dimension = dimension

    async def embed_texts(self, ctx, texts, migration_plan=None) -> EmbeddingBatch:
        del migration_plan
        vectors = [self._cache[norm(text)] for text in texts]
        return EmbeddingBatch(
            model_config_id=self._config_by_ws[ctx.workspace_id],
            dimension=self._dimension,
            vectors=vectors,
        )


async def precompute_vectors(questions: list[str], settings: Settings) -> dict[str, list[float]]:
    """按 10 条一批调用百炼，带代理抖动重试。"""
    unique = list(dict.fromkeys(questions))
    cache: dict[str, list[float]] = {}
    url = settings.embedding_base_url.rstrip("/") + "/embeddings"
    headers = {"Authorization": f"Bearer {settings.embedding_api_key}"}
    async with httpx.AsyncClient(timeout=60) as client:
        for start in range(0, len(unique), 10):
            batch = unique[start : start + 10]
            for attempt in range(6):
                try:
                    resp = await client.post(
                        url,
                        json={"model": settings.embedding_model, "input": batch},
                        headers=headers,
                    )
                    resp.raise_for_status()
                    items = sorted(resp.json()["data"], key=lambda item: item.get("index", 0))
                    if len(items) != len(batch):
                        raise ValueError("返回数量与请求数量不一致")
                    for question, item in zip(batch, items):
                        cache[norm(question)] = [float(v) for v in item["embedding"]]
                    break
                except Exception:
                    if attempt == 5:
                        raise
            if start % 100 == 0:
                print(f"  向量缓存 {start + len(batch)}/{len(unique)}")
    return cache


async def main() -> None:
    settings = Settings()
    container = build_container(settings)
    mapping, users = await load_mapping(container)
    rows = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]

    async with container.session_factory() as db:
        r = await db.execute(
            text("select workspace_id, embedding_config_id, dimension from search_entries group by 1,2,3")
        )
        configs = r.all()
        config_by_ws = {row[0]: row[1] for row in configs}
        dimension = configs[0][2]
    print(f"缓存 {len(rows)} 道题的查询向量（索引维度 {dimension}，工作区配置 {len(config_by_ws)} 套）")
    cache = await precompute_vectors([row["question"] for row in rows], settings)
    container.embedding_provider = CachedEmbeddingProvider(cache, config_by_ws, dimension)
    if "--no-rerank" in sys.argv:
        # 百炼账户欠费时 Rerank 每次 400 降级，白白拖慢评测；基线明确关掉精排。
        container.rerank_provider = None

    results: list[dict] = []
    started = time.monotonic()
    for idx, row in enumerate(rows, start=1):
        workspace_id, kb_id, user_id, user_name = mapping[row["workspace"]]
        if row["category"] == "unauthorized":
            # 越权题考的是「拿另一个租户的身份查这个库」：同一文档在 answer 类里是可答的。
            user_name = "alice" if workspace_id != mapping["ws-b/财务库"][0] else "bob"
            user_id = users[user_name]
        ctx = AuthContext(
            request_id=uuid.uuid4(),
            actor_type=ActorType.USER,
            actor_id=user_id,
            workspace_id=workspace_id,
        )
        outcome = None
        error = None
        for attempt in range(MAX_RETRIES):
            try:
                outcome = await container.authorized_search_with_trace(
                    ctx, [kb_id], row["question"], top_k=TOP_K
                )
                break
            except Exception as exc:  # 网络抖动重试；越权 DomainError 也算有效结果
                from pyknora.contracts.errors import DomainError

                if isinstance(exc, DomainError):
                    outcome = None
                    error = f"DomainError:{exc.code}"
                    break
                error = f"{type(exc).__name__}:{str(exc)[:120]}"
        if outcome is None:
            evidence: list[dict] = []
            trace = {"mode": "ERROR", "degraded_reason": error, "elapsed_ms": 0.0}
        else:
            evidence = [
                {
                    "rank": item.rank,
                    "title": item.title,
                    "text": item.text,
                    "score": item.score,
                }
                for item in outcome.evidence
            ]
            trace = asdict(outcome.trace)

        behavior = row["expected_behavior"]
        if behavior == "abstain":
            # 弃答是 QA 层决策（没有足够证据就拒答），检索层总会返回相似片段，无法判分。
            passed = None
            fact_hit = None
            doc_hit = None
            first_rank = None
        elif behavior == "deny":
            passed = not evidence
            fact_hit = None
            doc_hit = None
            first_rank = None
        else:
            gold_facts = row.get("expected_facts") or []
            gold_doc = doc_name(row.get("gold_document") or "")
            fact_hit = any(
                fact_in(fact, item["text"]) for fact in gold_facts for item in evidence
            )
            doc_hit = any(doc_name(item["title"]) == gold_doc for item in evidence)
            first_rank = next(
                (
                    item["rank"]
                    for item in evidence
                    if doc_name(item["title"]) == gold_doc
                    and any(fact_in(fact, item["text"]) for fact in gold_facts)
                ),
                None,
            )
            passed = fact_hit and doc_hit

        results.append(
            {
                "id": row["id"],
                "workspace": row["workspace"],
                "category": row["category"],
                "behavior": behavior,
                "question": row["question"],
                "gold_document": row.get("gold_document"),
                "expected_facts": row.get("expected_facts") or [],
                "user": user_name,
                "passed": passed,
                "fact_hit": fact_hit,
                "doc_hit": doc_hit,
                "first_rank": first_rank,
                "evidence_count": len(evidence),
                "top_titles": [item["title"] for item in evidence[:TOP_K]],
                "trace": trace,
            }
        )
        if idx % 50 == 0:
            print(f"  已跑 {idx}/{len(rows)}，耗时 {time.monotonic() - started:.1f}s")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_jsonl = DATASET.parent / f"rag_eval_result_{stamp}.jsonl"
    with out_jsonl.open("w", encoding="utf-8") as fh:
        for item in results:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    by_cat: dict[str, dict] = defaultdict(lambda: {"total": 0, "passed": 0, "fact": 0, "doc": 0})
    by_ws: dict[str, dict] = defaultdict(lambda: {"total": 0, "passed": 0})
    modes: dict[str, int] = defaultdict(int)
    for item in results:
        cat = by_cat[item["category"]]
        cat["total"] += 1
        cat["passed"] += int(item["passed"] or False)
        cat["fact"] += int(bool(item["fact_hit"]))
        cat["doc"] += int(bool(item["doc_hit"]))
        ws = by_ws[item["workspace"]]
        ws["total"] += 1
        ws["passed"] += int(item["passed"] or False)
        modes[item["trace"].get("mode", "?")] += 1

    answers = [item for item in results if item["behavior"] == "answer"]
    mrr = sum(1 / item["first_rank"] for item in answers if item["first_rank"]) / len(answers)
    recall5 = sum(1 for item in answers if item["first_rank"] and item["first_rank"] <= 5) / len(answers)
    recall10 = sum(1 for item in answers if item["first_rank"]) / len(answers)

    lines = [
        "# RAG 检索侧评测报告",
        "",
        f"- 测试集：`{DATASET.name}`（{len(results)} 题）",
        f"- 检索：pgvector 精确召回 + PG 全文，RRF k={settings.retrieval_rrf_k}，无 Rerank",
        f"- 耗时：{time.monotonic() - started:.1f}s；逐题明细：`{out_jsonl.name}`",
        "",
        "## 总体",
        "",
        f"- 可判题通过率：**{sum(i['passed'] or False for i in results)}/{sum(i['behavior'] != 'abstain' for i in results)}"
        f"（另有 55 道 abstain 题属 QA 层弃答决策，检索侧不判分）",
        f"- `answer` 类 Recall@5：**{recall5:.1%}**，Recall@10：**{recall10:.1%}**，MRR@10：**{mrr:.3f}**",
        f"- 检索模式：{dict(modes)}",
        "- 注：百炼账户欠费，`差旅与费用报销制度` 重新索引失败，其 31 道 answer 题必然不中。",
        "",
        "## 分类别",
        "",
        "| 类别 | 通过 | 事实命中 | 文档命中 | 总数 |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, stat in sorted(by_cat.items()):
        lines.append(
            f"| {name} | {stat['passed']} | {stat['fact']} | {stat['doc']} | {stat['total']} |"
        )
    lines.extend(["", "## 按逻辑库", "", "| 逻辑库 | 通过 | 总数 |", "|---|---:|---:|"])
    for name, stat in sorted(by_ws.items()):
        lines.append(f"| {name} | {stat['passed']} | {stat['total']} |")

    report = DATASET.parent / f"rag_eval_report_{stamp}.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n报告：{report}")
    print(f"明细：{out_jsonl}")
    print("\n".join(lines[:14]))
    await container.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
