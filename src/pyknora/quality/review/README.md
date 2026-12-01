# review · 页级质量与二次复核

> 所属：D 域 quality · 负责人 D · 依据 01 §5、02 §5

## 1. 职责

- 按文档类型维护版本化阈值（`QualityPolicyRef`），用标注样本校准。
- `review_ocr`：初检 → `PASS` / `FALLBACK` / `SKIP_BLANK`。
- `review_vision`：二次复核 → `PASS` / `REJECT`。
- 输出 `PageReviewDecision`（含 `verdict`、`reason_codes`、`scores`、`policy_version`），由 B 落 `page_quality_records`。

**不做：** 实际转录（`vision`）、入库编排（B）。

## 2. 接口规范

```text
PageQualityPort.review_ocr(page: PageInput, candidate: PageCandidate, policy: QualityPolicyRef)
    -> PageReviewDecision
PageQualityPort.review_vision(page: PageInput, candidate: PageCandidate, policy: QualityPolicyRef)
    -> PageReviewDecision
```

判定顺序：

1. 确认空白 → `SKIP_BLANK`（记录并跳过，不产生外部调用）。
2. OCR 调用失败或有效信息低于阈值 → `FALLBACK`（交 B 认领多模态降级）。
3. 复核：文本可读性、关键字段/表格参考价值、原页对应、异常新增内容任一不通过 → `REJECT`。
4. 其余 → `PASS`。

约定：

- 短文本/短表格按单独规则，**不以字符数量独立判定**；模型置信度仅作辅助信号。
- 常见原因码：`OCR_CALL_FAILED`、`OCR_LOW_VALUE`、`BLANK_CONFIRMED`、`TEXT_UNREADABLE`、`SOURCE_MISMATCH`、`UNSUPPORTED_ADDITION`、`REVIEW_REJECTED`、`VISION_CALL_FAILED`、`BUDGET_EXCEEDED`、`EGRESS_DENIED`。

## 3. 依赖

- 契约：`contracts/quality.py`。
- 端口：`VisionPort`（本域）。
- 策略：`policy.py` 版本化。

## 4. 技术栈

- 版本化策略 + 纯函数判定；分数为可解释质量分量。
- 测试：pytest + 构造页特征 + `mocks/vision`。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/quality/review/tests
```

- 空白页 `SKIP_BLANK` 且 mock 调用计数为 0。
- 短页/短表格/乱码 → `FALLBACK`。
- 原页不对应/异常新增 → `REJECT`；置信度边界可复现。
- 策略版本切换改变判定，`policy_version` 可追溯。
- `PASS` 不触发多模态。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 2 | 策略与初检三态 |
| 阶段 2 | 二次复核两态 |
| 阶段 2 | 端口实现与 B 联调 |
| 阶段 3 起 | s03 完整路径 |

## 7. 验收标准

- s03 两类降级与二次复核通过。
- 每条决策带 `reason_codes`、`scores`、`policy_version`。
- 空白页不产生外部调用；`PASS` 不浪费预算。
- 阈值按文档类型校准，有误准入样本回归。
