# evaluation · 离线评测与发布门禁

> 所属：D 域 quality · 负责人 D

## 1. 职责

- 在**发布候选版本**上按场景执行评测：REST 与 SSE 全链路，外部模型走 mocks 或授权测试端点。
- 指标：Recall@K、引用准确率、拒答准确率、平均首字延迟（TTFT），覆盖 §1.3 七项上线指标。
- 报告：`EvalReport`（指标、阈值、通过/失败、失败明细）。
- 发布门禁：作为 `ci-release.yml` 的判定输入之一。

**不做：** 在线监控；不评测未授权的外部服务。

## 2. 接口规范

```powershell
uv run python -m pyknora.quality.evaluation run    --dataset <version> --api <base_url> --out dist/eval
uv run python -m pyknora.quality.evaluation report --run <run_id>
```

输出目录：

```text
dist/eval/<run_id>/
├── report.json      # EvalReport（七项指标与阈值）
├── failures.jsonl   # 失败明细（逐问题，可定位到问题 ID）
└── metadata.json    # 数据版本、模型配置、质量规则版本、索引与部署条件
```

门禁：七项均有阈值；任一项低于硬阈值即整体失败，退出码非零。

## 3. 基准集

覆盖企业制度、技术手册、合规网页与扫描 PDF，用例包括：单文档事实查询、多轮指代、跨段落限制、多文档冲突、无证据、越权。

扫描样本按**初检通过 / 失败降级 / 低质降级 / 复核不通过**标注，分路径报告识别误准入、降级命中、页码关联与入库结果。

## 4. 依赖

- 数据集：`quality/evaluation/datasets/`（版本清单与标注索引）+ `test-fixtures/eval/`（实际数据）。
- 契约：`contracts/quality.py`（`EvalReport`、`EvalCase`、`Metric`）。
- 服务：被测 API（本地进程或 compose 拉起）；真实模式使用 D-06 授权测试端点。

## 5. 技术栈

- httpx（REST + SSE 消费）；pytest 作为执行骨架。
- 指标计算：标准库 + numpy（如需）。
- 报告：JSON（机器判定）+ Markdown 摘要。
- 测试：pytest；指标口径用固定小样本回归。

## 6. 单元测试

```powershell
uv run pytest src/pyknora/quality/evaluation/tests
```

- 指标口径：Recall@K、引用正确率、拒答率在小样本上的期望值。
- 门禁判定：边界值（恰好等于阈值）行为明确。
- 报告生成：失败明细逐条可定位。
- SSE 消费：超时、断流、错误事件都被记录。

## 7. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D13 | runner 与数据集加载（第二波） |
| D14 | metrics 与口径 |
| D15 | report 与失败明细 |
| D16–D20 | 接入门禁、s08 评测部分 |
| D25+ | 候选版本七项门槛 |

## 8. 验收标准

- s08 评测门禁通过；失败时给出可定位明细。
- 同一数据集在 mock 模式下重复运行结果一致。
- 记录数据版本、模型配置、质量规则版本、索引与部署条件，结果可复现。
- 评测只读调用 API，不修改业务数据；报告可被 CI 直接消费。
