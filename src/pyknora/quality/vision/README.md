# vision · 云多模态适配

> 所属：D 域 quality · 负责人 D · 依据 01 §5、02 §5

## 1. 职责

- `VisionPort.recognize`：按页结构化转录（标题、段落、表格、脚注、坐标）与原页定位。
- 出站最小化：**仅发送当前待识别页面**；读取前校验租户、私有原件引用与出站策略。
- 失败分类：超时 / 限流 / 鉴权 / 载荷 / 内容不可识别。
- 预算与并发：单页调用、像素上限、调用次数；与云 OCR 分别配置。

**不做：** 质量判定（`review`）、入库编排（B）。

## 2. 接口规范

```text
VisionPort.recognize(ctx: ExecutionContext, page: PageInput, budget: ExecutionBudget)
    -> PageCandidate
```

- `PageCandidate`：`page_no`、`recognition_source = VISION`、`status = SUCCESS/ERROR`、`text?`、`blocks[{text,bbox?}]`、`confidence?`、`failure?`。
- 提示约束：只转录原图可辨认的文字/字段；输出带页号与可选坐标。
- 调用失败区分可重试与最终失败；有限重试受本次预算约束。

## 3. 依赖

- 契约：`contracts/quality.py`、`contracts/runtime.py`。
- 共享：`shared/observability`。
- Mock：`mocks/vision`。

## 4. 技术栈

- httpx；云多模态 API；凭据只读挂载。
- 页图裁剪/缩放（Pillow）在出站前完成。
- 测试：pytest + `mocks/vision` + 可控时钟。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/quality/vision/tests
```

- 结构化字段完整性与顺序。
- 五类失败分类映射。
- 出站仅含当前页；超预算拒绝。
- 大页图缩放后仍可转录。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 2 | 适配器与结果结构 |
| 阶段 2 | 失败分类与超时 |
| 阶段 2 | 出站最小化与预算 |
| 阶段 3 起 | s03 复核接入 |

## 7. 验收标准

- s03 二次复核路径可用。
- 出站仅发送待识别页；敏感字段不进入请求。
- 超时/限流可重试，鉴权失败不重试。
- 单页调用有硬上限，超限返回稳定失败原因。
