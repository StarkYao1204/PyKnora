# review · 页级质量与二次复核

> 所属：D 域 quality · 负责人 D

## 1. 职责

- 按**文档类型**维护阈值策略（版本化），用标注样本校准。
- OCR 初检：`pass` / `fallback` / `skip_blank`。
- 多模态二次审核：`pass` / `reject`。
- 记录每次审核的识别路径、阈值版本、结论与原因类别；供重试与审核追踪。

**不做：** 实际转录（`vision`）、入库编排（B）。

## 2. 接口规范

`PageQualityPort`：

```text
decide(page: PageInput, policy: ReviewPolicyRef) -> ReviewDecision
```

`ReviewDecision`：`{action, confidence, reasons[], policy_version, path}`。

判定顺序（架构 §6.4）：

1. 确认空白页 → `skip_blank`（记录并跳过，不产生外部调用）。
2. OCR 调用失败，或有效信息低于参考阈值 → `fallback`（交原页图像给多模态）。
3. 二次审核：文本可读性、关键字段/表格参考价值、原页对应、异常新增内容任一不通过 → `reject`。
4. 其余 → `pass`。

质量规则综合考虑短表格、短文本与空白页，**不以字符数量独立判定**；模型置信度仅作附加信号。

## 3. 依赖

- 契约：`contracts/quality.py`（`PageInput`、`ReviewDecision`、`ReviewPolicyRef`）。
- 端口：`VisionPort`（本域）。
- 策略：`policy.py`，按文档类型与版本可切换。

## 4. 技术栈

- 版本化策略对象 + 纯函数判定，便于逐条单测与回归。
- 页面质量记录字段：租户、版本、任务尝试、页码、识别路径、阈值版本、初检/复核结论、原因类别。
- 测试：pytest；页特征用构造样本，多模态用 `mocks/vision`。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/quality/review/tests
```

- 空白页 `skip_blank` 且 mock 调用计数为 0。
- 短页、短表格、乱码 → `fallback`。
- 原页不对应、异常新增内容 → `reject`；置信度边界可复现。
- 策略版本切换改变判定，输出 `policy_version` 可追溯。
- `pass` 路径不触发多模态调用。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D07 | 策略与初检三态 |
| D08 | 二次审核两态 |
| D09 | 端口实现与 B 联调 |
| D12+ | s03 完整路径 |

## 7. 验收标准

- s03 两类降级与二次复核通过。
- 判定可解释：每条决策带 `reasons`、`path` 与 `policy_version`。
- 空白页不产生外部调用；`pass` 不浪费预算。
- 阈值按文档类型校准，有误准入样本回归，避免误伤正常页。
