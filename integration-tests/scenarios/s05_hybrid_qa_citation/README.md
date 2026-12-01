# s05 · 混合检索与引用

> 主要域：C · 复核：C、B、D

## 目标

验证双路召回、融合、Rerank、硬阈值、双拒答、冲突并列与引用二次鉴权。

## 前置

- 已发布知识库（`READY` + `active_version_id`），含 `test-fixtures/eval/` 问答集与标注。
- `mocks/deepseek|embeddings|rerank` 可用。

## 步骤

1. `POST S/message-streams` 提问，消费 SSE 至 `run.finished`。
2. 核对 `answer.citation` 与期望文档/定位。
3. 提交无证据问题，确认 `REFUSAL` 且引用为空。
4. 构造多源冲突，确认并列呈现。
5. `GET S/citations/{citation_id}`；再撤权/覆盖后重访。

## 验收编号

| 编号 | 验收点 |
| --- | --- |
| S05-1 | Recall@K 达门槛；结果不跨租户/库/未发布版本 |
| S05-2 | `answer.citation` 编号与 `SourceRef` 一致；引用准确率 ≥ 95% |
| S05-3 | 无证据 → `run.finished{status: COMPLETED, answer_kind: REFUSAL}`，零引用 |
| S05-4 | 冲突时并列各条款与适用范围，不臆造 |
| S05-5 | 伪造编号 404；撤权 403；覆盖/删除后 410 `VERSION_UNAVAILABLE` |
| S05-6 | 预览返回 `CitationPreview`（`text`、`highlight_ranges`），与生效版本一致 |

## 运行

```powershell
uv run pytest integration-tests/scenarios/s05_hybrid_qa_citation
```
