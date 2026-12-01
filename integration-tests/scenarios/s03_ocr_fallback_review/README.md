# s03 · OCR 降级与二次复核

> 主要域：B（流水线）+ D（质量决策） · 复核：B、D

## 场景目标

验证页级质量判定的两条降级路径与多模态二次复核，确保低质页不进入检索。

## 前置条件

- 样例：`test-fixtures/documents/` 中的扫描件、低质页、空白页、乱码页。
- `mocks/ocr`、`mocks/vision` 可切换场景。

## 步骤

1. 上传扫描件，走 OCR 直通。
2. 上传低质页，触发 `fallback` 并调用多模态转录。
3. 上传空白页，期望 `skip_blank` 且无外部调用。
4. 构造原页不对应，触发二次复核 `reject`。
5. 查询文档状态与切片来源。

## 验收编号

| 编号 | 验收点 |
| --- | --- |
| S03-1 | 直通 OCR 正常，页码映射正确 |
| S03-2 | `fallback` 后多模态转录结果进入切片，来源标注降级路径 |
| S03-3 | 空白页 `skip_blank`，不产生外部调用（mock 计数为 0） |
| S03-4 | `reject` 的页不进入发布内容，文档状态可解释 |
| S03-5 | 每条决策带 `reasons` 与 `policy_version`，可追溯原页 |

## 运行

```powershell
uv run pytest integration-tests/scenarios/s03_ocr_fallback_review
```
