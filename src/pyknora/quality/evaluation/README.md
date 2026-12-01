# evaluation · 离线评测与发布门禁

> 所属：D 域 quality · 负责人 D · 依据 01 §6、02 §5

## 1. 职责

- 在发布候选版本上按场景执行评测：真实 REST/SSE，外部模型可走 mocks 或授权测试端点。
- 指标：Recall@K、引用准确率、拒答准确率、平均首字延迟（TTFT），覆盖七项上线门槛。
- 输出 `EvalReport`（指标、门槛、通过/失败、失败明细）。
- 作为 `ci-release.yml` 的判定输入。

**不做：** 在线监控；不评测未授权服务。

## 2. 接口规范

```powershell
uv run python -m pyknora.quality.eval run --suite <path> --base-url <url> --out <path>
```

- 输入：版本化 `EvalCase`（`case_id`、`suite_version`、`scenario`、`actor_ref`、`workspace_ref`、`input_ref`、`expected`、`labels`）。
- 输出：`EvalReport{suite_version,candidate_revision,generated_at,environment,metrics[{name,value,unit,passed}],case_results[...]}`；验收未通过退出非零。
- 报告目录建议 `dist/eval/<run_id>/`：`report.json`、`failures.jsonl`、`metadata.json`。

## 3. 基准集

覆盖企业制度、技术手册、合规网页、扫描 PDF；用例含单文档事实、多轮指代、跨段落、多文档冲突、无证据、越权。
扫描样本按 **初检通过 / 失败降级 / 低质降级 / 复核不通过** 标注，分路径报告误准入、降级命中、页码关联与入库结果。

## 4. 依赖

- 数据集：`quality/evaluation/datasets/`（清单）+ `test-fixtures/eval/`（数据）。
- 契约：`contracts/quality.py`（`EvalCase`、`EvalReport`）。
- 服务：本地 compose 或授权测试端点；凭据由 CI 安全注入。

## 5. 技术栈

- httpx（REST + SSE）；pytest 执行骨架；指标标准库 + numpy（如需）。
- 报告 JSON（机器判定）+ Markdown 摘要。
- 测试：pytest；指标口径固定小样本回归。

## 6. 单元测试

```powershell
uv run pytest src/pyknora/quality/evaluation/tests
```

- 指标口径与门禁边界（恰好等于阈值）。
- 失败明细可定位到 `case_id`。
- SSE 超时、断流、错误事件均被记录。

## 7. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 3 | runner 与数据集加载（第二波） |
| 阶段 3 | metrics 与口径 |
| 阶段 3 | report 与失败明细 |
| 阶段 3–4 | 门禁接入、s08 评测部分 |
| 阶段 5 起 | 候选版本七项门槛 |

## 8. 验收标准

- s08 评测门禁通过；失败可定位。
- mock 模式重复运行结果一致。
- 记录数据、模型配置、质量规则、索引与部署条件，结果可复现。
- 只读调用 API；报告可被 CI 消费。
