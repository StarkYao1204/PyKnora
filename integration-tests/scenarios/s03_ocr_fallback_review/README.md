# s03 · OCR 降级与二次复核

> 主要域：B（流水线）+ D（质量） · 复核：B、D

## 目标

验证 `ReviewVerdict` 两条降级路径与二次复核，确保低质页不进入索引。

## 前置

- 样例：扫描件、低质页、空白页、乱码页、原页不对应样本。
- `mocks/ocr`、`mocks/vision` 可切换场景。

## 步骤

1. 上传扫描件，走 OCR 直通（`NATIVE` 无文本层 → `OCR`）。
2. 上传低质页，初检 `FALLBACK`，B 认领一轮多模态降级。
3. 上传空白页，期望 `SKIP_BLANK` 且无外部调用。
4. 构造原页不对应，复核 `REJECT`。
5. 查询 `W/ingestion-jobs/{job_id}` 的阶段与 `page_quality_records`。

## 验收编号

| 编号 | 验收点 |
| --- | --- |
| S03-1 | 直通 OCR 正常，页码映射与原页一致 |
| S03-2 | `FALLBACK` 后 `VisionPort.recognize` 结果进入切片，`recognition_source=VISION` |
| S03-3 | 空白页 `SKIP_BLANK`，mock 调用计数为 0 |
| S03-4 | `REJECT` 的页不进入发布；版本 `FAILED`，记录页码与 `reason_codes` |
| S03-5 | 每条决策带 `policy_version`、`scores`、`reason_codes`；每页至多一轮降级 |
| S03-6 | 覆盖场景下复核失败保留上一已发布版本可用 |

## 运行

```powershell
uv run pytest integration-tests/scenarios/s03_ocr_fallback_review
```
