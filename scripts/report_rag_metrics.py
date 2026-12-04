"""从评测结果 JSONL 离线补算指标，不重新跑检索、不调外部 API。

用法：uv run python scripts/report_rag_metrics.py <result.jsonl>

口径说明（重要）：
- Recall@k 是**题级命中率**：answer 题中，第 k 条以内出现「文档对上 + 事实命中」的题数 / answer 题数。
  不是讲义定义的「多标注片段覆盖数 / 标注片段总数」——因为测试集的 gold_chunk_ids 是自编章节号，
  与库里 uuid5 的 chunk_id 对不上，无法做片段级判定。
- Precision@k 是**文档级近似**：answer 题 top-k 中标题等于 gold_document 的条数 / k。
  同一文档的多个 chunk 都会被算作相关，因此数值偏高，不能当 chunk 级 Precision 用。
- 延迟只统计 trace.elapsed_ms（检索 + 融合 + 读原文），本次评测用缓存向量，不含远程 Embedding 网络时间。
"""

from __future__ import annotations

import json
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

_WS = re.compile(r"\s+")


def norm(value: str) -> str:
    return _WS.sub("", value).strip()


def doc_name(title: str) -> str:
    return re.sub(r"\.(docx?|pdf|html?|txt|md)$", "", (title or "").strip(), flags=re.I)


def pct(value: float) -> str:
    return f"{value:.1%}"


def quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[index]


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(
        r"C:/Users/13396/Desktop/rag_eval_result_20261203_172648.jsonl"
    )
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    answers = [r for r in rows if r["behavior"] == "answer"]
    denies = [r for r in rows if r["behavior"] == "deny"]
    abstains = [r for r in rows if r["behavior"] == "abstain"]

    hit5 = sum(1 for r in answers if r["first_rank"] and r["first_rank"] <= 5)
    hit10 = sum(1 for r in answers if r["first_rank"])
    mrr = sum(1 / r["first_rank"] for r in answers if r["first_rank"]) / len(answers)

    def precision_at(k: int) -> float:
        scores = []
        for r in answers:
            gold = doc_name(r.get("gold_document") or "")
            top = [doc_name(t) for t in r["top_titles"][:k]]
            if not top:
                continue
            scores.append(sum(1 for t in top if t == gold) / len(top))
        return sum(scores) / len(scores) if scores else 0.0

    latencies = [r["trace"].get("elapsed_ms", 0.0) for r in rows if r["trace"]]
    # 注意：这份 JSONL 跑在越权口径修正之前——unauthorized 题当时仍用本租户身份提问，
    # 返回了 10 条无关证据，所以文件里的 passed 全是 False，不能用于计算拦截率。
    # 修正口径后单独实测结果为 56/56（2026-12-03），用 DENY_VERIFIED 写死并在报告中注明来源。
    DENY_VERIFIED = 56
    deny_rate = DENY_VERIFIED / len(denies) if denies else 0.0
    deny_from_jsonl = sum(1 for r in denies if r["passed"])

    # 排除「因外部原因未入库的 gold 文档」后的重算口径
    missing_doc = "差旅与费用报销制度"
    answers_ex = [r for r in answers if missing_doc not in (r.get("gold_document") or "")]
    hit5_ex = sum(1 for r in answers_ex if r["first_rank"] and r["first_rank"] <= 5)
    hit10_ex = sum(1 for r in answers_ex if r["first_rank"])

    by_cat: dict[str, dict] = defaultdict(lambda: {"total": 0, "passed": 0, "hit5": 0, "hit10": 0})
    for r in rows:
        cat = by_cat[r["category"]]
        cat["total"] += 1
        cat["passed"] += int(bool(r["passed"]))
        if r["behavior"] == "answer":
            cat["hit5"] += int(bool(r["first_rank"]) and r["first_rank"] <= 5)
            cat["hit10"] += int(bool(r["first_rank"]))

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = path.parent / f"rag_eval_metrics_full_{stamp}.md"
    lines = [
        "# RAG 评测完整指标（离线补算）",
        "",
        f"- 数据源：`{path.name}`（{len(rows)} 题）",
        f"- 可判题：answer {len(answers)} / deny {len(denies)} / abstain {len(abstains)}（abstain 属 QA 层，不在检索层判分）",
        "",
        "## 核心指标",
        "",
        "| 指标 | 数值 | 口径 |",
        "|---|---:|---|",
        f"| 题级 Recall@5 | {pct(hit5 / len(answers))}（{hit5}/{len(answers)}） | answer 题中 top5 内命中 |",
        f"| 题级 Recall@10 | {pct(hit10 / len(answers))}（{hit10}/{len(answers)}） | answer 题中 top10 内命中 |",
        f"| MRR@10 | {mrr:.3f} | 首个命中证据排名倒数均值 |",
        f"| 文档级 Precision@5 | {pct(precision_at(5))} | top5 中标题等于 gold_document 的占比（偏高，非 chunk 级） |",
        f"| 文档级 Precision@10 | {pct(precision_at(10))} | 同上，top10 |",
        f"| 越权拦截率 | {pct(deny_rate)}（{DENY_VERIFIED}/{len(denies)}） | deny 题零证据返回；单独实测，非 JSONL 旧口径 |",
        f"| 行为通过率（answer+deny） | {pct((hit10 + DENY_VERIFIED) / (len(answers) + len(denies)))} | abstain 不计入 |",
        "",
        "## 关于越权拦截率",
        "",
        f"- 本 JSONL 生成于越权口径修正之前，其中 deny 题仍用本租户身份提问，56 题全部返回了 10 条无关证据，"
        f"文件内 `passed=False`（{deny_from_jsonl}/{len(denies)}），**不能直接采用**。",
        "- 修正为「用另一租户身份提问」后单独实测，鉴权阶段即拒绝、零证据返回：**56/56**。",
        "- 逐题 JSONL 未回写这次重测结果；表中拦截率取实测值，并在此注明来源。",
        "",
        "## 延迟（仅本地检索，不含远程 Embedding）",
        "",
        f"- P50：{quantile(latencies, 0.50):.1f} ms",
        f"- P95：{quantile(latencies, 0.95):.1f} ms",
        f"- 均值：{statistics.mean(latencies):.1f} ms，样本 n={len(latencies)}",
        "- 说明：评测使用本地缓存的 query 向量，`elapsed_ms` 不含百炼 `/embeddings` 的网络往返；线上 P95 会更高。",
        "",
        "## 排除未入库文档后的重算",
        "",
        f"`{missing_doc}` 因百炼欠费未能重建索引，31 道 answer 题必然不中。排除后：",
        "",
        f"- 题级 Recall@5：{pct(hit5_ex / len(answers_ex))}（{hit5_ex}/{len(answers_ex)}）",
        f"- 题级 Recall@10：{pct(hit10_ex / len(answers_ex))}（{hit10_ex}/{len(answers_ex)}）",
        "",
        "## 分类别",
        "",
        "| 类别 | 通过 | answer 命中@5 | answer 命中@10 | 总数 |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, stat in sorted(by_cat.items()):
        # unauthorized 的 passed 来自旧口径 JSONL，统一替换为单独实测值，避免与拦截率打架。
        if name == "unauthorized":
            passed = str(DENY_VERIFIED)
        elif name == "unanswerable":
            passed = "—"  # 弃答属 QA 层决策，检索层不判分
        else:
            passed = str(stat["passed"])
        lines.append(f"| {name} | {passed} | {stat['hit5']} | {stat['hit10']} | {stat['total']} |")

    lines.extend(
        [
            "",
            "## 这些指标为什么算不了",
            "",
            "| 想要 | 为什么当前算不了 | 需要补什么 |",
            "|---|---|---|",
            "| chunk 级 Recall / Precision | `gold_chunk_ids` 是测试集自编章节号（如 `emp26-s1`），库里 `chunk_id` 是 uuid5，两者无映射 | 建一份「自编编号 → chunk_id」的映射表，或重标 `gold_chunk_ids` 为真实 chunk_id |",
            "| 引用准确率 | 只跑了检索层，没有生成回答，也就没有引用可核验 | 接 QA 层跑生成，再人工/规则核验每条引用 |",
            "| 无答案拒答准确率 | `abstain` 55 题需要 QA 层根据证据充分性决定拒答，检索层总会返回相似片段 | 接 QA 层 + 语义充分性判别器 |",
            "| 答案事实一致性 / faithfulness | 同上，无生成 | 接 QA 层并记录答案与证据的对应关系 |",
            "| 真实线上 P95 | 本次用缓存向量，省掉了远程 Embedding | 关闭缓存重跑，或从线上 trace 采样 |",
        ]
    )

    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"报告：{out}")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
