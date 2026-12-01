# quality · D 域（M4 识别质量 / M8 评测）

> 负责人：**D · 质量与门禁**
> 写入范围：`src/pyknora/quality/**`、`src/pyknora/devtools/**`、`test-fixtures/**`、`mocks/**`、`integration-tests/**`、`.github/workflows/**`
> **字段、枚举与入口以 01/02 为准。**

## 1. 边界

**负责：**

- 云多模态适配 `VisionPort.recognize`：按页识别、出站最小化、结构化转录、失败分类、预算。
- 页级质量 `PageQualityPort.review_ocr/review_vision`：初检 `PASS` / `FALLBACK` / `SKIP_BLANK`，复核 `PASS` / `REJECT`；阈值按文档类型与版本校准。
- 离线评测：`python -m pyknora.quality.eval run --suite <path> --base-url <url> --out <path>`，输出 `EvalReport` 与失败明细。
- 共享测试资产与 CI：`test-fixtures/`、`mocks/`、`integration-tests/`、`.github/`。

**不负责：** 入库编排与落库（B）、问答生成（C）、运行记录（A）。D 不拥有业务表写入；决策作为端口返回值，由 B 落 `page_quality_records`。

## 2. 切片

| 切片 | 目录 | 职责 |
| --- | --- | --- |
| vision | `quality/vision/` | `VisionPort.recognize`、出站、页图最小化 |
| review | `quality/review/` | 阈值策略、`review_ocr`、`review_vision` |
| evaluation | `quality/evaluation/` | 评测 CLI、runner、metrics、report、datasets |

## 3. 端口

**提供：** `VisionPort.recognize`（B）、`PageQualityPort.review_ocr/review_vision`（B）。

**消费：** `ContentReader`（B，评测抽样）、`RetrievalPort`（C，可选）。

## 4. 数据归属

D 无业务表。页质量记录由 B 写入 `page_quality_records`；评测报告与失败明细写入 `dist/eval/<run_id>/`，不入库。
`quality/evaluation/datasets/` 只放版本清单与标注索引，不放大文件。

## 5. 接口规范

| 类型 | 关键字段 |
| --- | --- |
| `PageInput` | `version:VersionRef`、`attempt:AttemptRef`、`page_no`、`image_ref?`、`width_px?`、`height_px?`、`has_visible_content?`、`document_type` |
| `PageCandidate` | `page_no`、`recognition_source: OCR/VISION`、`status: SUCCESS/ERROR`、`text?`、`blocks[]`、`confidence?`、`failure?` |
| `QualityPolicyRef` | `policy_version`、`document_type`、`thresholds` |
| `PageReviewDecision` | `page_no`、`stage`、`recognition_source`、`policy_version`、`verdict`、`reason_codes[]`、`scores`、`checked_at` |

`ReviewVerdict = PASS / FALLBACK / SKIP_BLANK / REJECT`；`FALLBACK` 只在初检产生。

## 6. 技术栈

- httpx（超时、重试、错误分类）+ 云多模态 API；凭据只读挂载。
- 版本化策略对象 + 纯函数判定；记录识别路径、阈值版本、结论、原因码。
- 评测：pytest + httpx（REST/SSE）；指标用标准库与 numpy（如需）。
- Mock：`mocks/` 与真实端口同构；CI：GitHub Actions。

## 7. 任务

- 可选 `quality.eval_run`（长评测异步）与 `quality.vision_review`（批量复核，与 B 协调）。

## 8. 单元测试

```powershell
make test-quality
# 等价于：uv run pytest src/pyknora/quality
```

| 测试 | 覆盖 |
| --- | --- |
| `vision/tests` | 结构化转录、五类失败分类、页图最小化、预算与并发 |
| `review/tests` | 短页、空白页、乱码、原页不对应、阈值版本切换、误准入样本 |
| `evaluation/tests` | 指标口径、门禁边界、失败明细 |
| `tests/test_review_paths.py` | 初检 → 降级 → 复核全路径（mock） |

## 9. 分阶段交付

| 阶段 | 任务 | 验收 |
| --- | --- | --- |
| 阶段 1 | `D-01` CI、REST/SSE 客户端、Mock、种子 | CI 可跑 |
| 阶段 2 | `D-02` 多模态适配 | 出站与失败分类 |
| 阶段 2 | `D-03` 初检与复核 | 稳定结论与原因 |
| 阶段 3 | `D-04` 质量回归 | 两路径与拦截 |
| 阶段 3 | `D-05` 评测集/执行器/门禁 | 可重复报告 |
| 阶段 4 | `D-06` 端到端联调 | 真实环境证据 |
| 阶段 5 | `D-07` 七项门禁汇总 | 发布报告 |

## 10. 验收标准

- s03 两类降级与二次复核；s08 评测门禁通过。
- 七项上线门槛（架构 §1.3）在同一候选版本全部达标。
- 页图出站仅当前页；嵌入/重排/聊天按最小必要输入。
- `SKIP_BLANK` 不产生外部调用；`REJECT` 不进入索引。
- `mocks/` 覆盖成功、超时、限流、鉴权失败、异常载荷。
- CI 分域触发；`contracts` 变化触发全模块回归。

## PRD 追踪

| 任务 | PRD | 场景 |
| --- | --- | --- |
| `D-01` | 支撑全部 `FR`；`AC-P0-05` 测试入口 | 全场景 |
| `D-02` | `FR-004` 补充（OCR 降级）、`AC-04.1/04.2` | s03 |
| `D-03` | `FR-004` 补充、`AC-04.1`~`04.3` | s03 |
| `D-04` | `FR-004`、`AC-04.1`~`04.3` | s03 |
| `D-05` | PRD `D-14`、§8.1、§8.2 | s08 |
| `D-06` | `AC-01/02/03/04`、`AC-P0-05` | 全场景 |
| `D-07` | §8.1、§8.2 | 发布门禁 |
