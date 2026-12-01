# quality · D 域（M4 识别质量 / M8 评测）

> 负责人：**D · 质量与门禁**
> 写入范围：`src/pyknora/quality/**`、`src/pyknora/devtools/**`、`test-fixtures/**`、`mocks/**`、`integration-tests/**`、`.github/workflows/**`
> 复核人：D 主笔，B 复核质量接口，A 复核 CI/镜像，C 复核评测口径

## 1. 边界

**负责：**

- 云多模态适配：页图结构化转录、出站最小化、失败分类、预算与并发。
- 页级质量：OCR 初检（`pass` / `fallback` / `skip_blank`）与多模态二次审核（`pass` / `reject`），阈值按文档类型配置并用标注样本校准。
- 离线评测：场景执行、指标（Recall@K、引用准确率、拒答准确率、TTFT）、报告与七项上线门禁。
- 共享测试资产与 CI：`test-fixtures/`、`mocks/`、`integration-tests/`、`.github/workflows/`。

**不负责：** 入库流水线编排（B）、问答生成（C）、运行记录（A）。

## 2. 切片

| 切片 | 目录 | 职责 |
| --- | --- | --- |
| vision | `quality/vision/` | `VisionPort`、出站、页图最小化 |
| review | `quality/review/` | 阈值策略、OCR 初检、二次审核、`PageQualityPort` |
| evaluation | `quality/evaluation/` | 评测 CLI、runner、metrics、report、datasets |

## 3. 端口

**提供：** `VisionPort`（B）、`PageQualityPort`（B）。

**消费：** `ContentReader`（B，评测抽样）、`RetrievalPort`（C，可选）。

## 4. 数据归属

P0 无业务表。评测报告与失败明细写入 `dist/eval/`（构建产物），不入库。
`quality/evaluation/datasets/` 只放**版本清单与标注索引**，不放大文件；实际数据在 `test-fixtures/eval/`。

## 5. 接口规范

**端口（`contracts/quality.py`）：**

- `VisionPort.transcribe(page: PageInput, budget: RunContext) -> VisionResult`
- `PageQualityPort.decide(page: PageInput, policy: ReviewPolicyRef) -> ReviewDecision`

**CLI：**

```powershell
uv run python -m pyknora.quality.evaluation run    --dataset <version> --api <base_url> --out dist/eval
uv run python -m pyknora.quality.evaluation report --run <run_id>
```

**门禁：** 输出 `EvalReport`（七项指标、阈值、通过/失败、失败明细），作为 `ci-release.yml` 判定输入。

## 6. 技术栈

- HTTP：httpx（超时、重试、错误分类）、云多模态 API；凭据只读挂载。
- 策略：版本化阈值对象 + 纯函数判定；记录识别路径、阈值版本、结论与原因类别。
- 评测：pytest 场景执行 + httpx REST/SSE 客户端；指标用标准库与 numpy（如需）。
- Mock：独立 HTTP 服务（`mocks/`），与真实端口同构。
- CI：GitHub Actions 分域流水线 + 发布门禁。

## 7. 任务（Worker）

- `quality.eval_run`（可选）：长评测异步执行，产出报告路径。
- `quality.vision_review`：批量复核任务（与 B 的入库流程协调）。

## 8. 单元测试

```powershell
make test-quality
# 等价于：uv run pytest src/pyknora/quality
```

| 测试 | 覆盖 |
| --- | --- |
| `vision/tests` | 结构化转录、五类失败分类、页图最小化、预算与并发 |
| `review/tests` | 短页、空白页、乱码、原页不对应、阈值版本切换、误准入样本 |
| `evaluation/tests` | 指标口径、门禁判定边界、报告失败明细 |
| `tests/test_review_paths.py` | 初检 → 降级 → 二次审核全路径（mock 服务） |

`devtools/tests` 另验证 Fake 与端口一致性，归属 D 但属于跨域资产。

## 9. 分阶段交付

| 阶段 | 内容 | 验收 |
| --- | --- | --- |
| D01–D03 | 冻结质量 DTO；`mocks/`、`test-fixtures/`、CI 骨架 | 契约测试绿 |
| D04–D08 | vision + review 策略与初检 | 短页/空白/乱码路径绿 |
| D09–D12 | 二次审核与端口实现 | s03 通过 |
| D13–D20 | evaluation runner + metrics + report（第二波） | s08 评测部分通过 |
| D21–D24 | 七项门禁接入 `ci-release.yml` | 门槛可判定 |
| D25–D27 | 候选版本七项门槛汇总 | 发布证据包 |

## 10. 验收标准

- s03 两类降级与二次复核；s08 迁移与离线评测门禁通过。
- 七项上线门槛（`docs/architecture/overview.md` §1.3）在同一候选版本上全部达标。
- 页图出站仅发送当前待识别页；嵌入/重排/聊天各按最小必要输入。
- 阈值按文档类型与标注样本校准；`reject` 页不进入索引，`skip_blank` 不产生外部调用。
- `mocks/` 覆盖成功、超时、限流、鉴权失败、异常载荷五类响应。
- CI 分域触发：仅自身目录或 `contracts` 变化触发；`contracts` 变化触发全模块回归。
