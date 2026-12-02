# citations · 引用绑定与预览

> 所属：C 域 rag · 负责人 C · 依据 01 §4、02 §4

## 1. 职责

- 将回答引用编号绑定到 `SourceRef`（消息、文档、版本、切片）。
- 引用预览：返回高亮原文与上下文，需实时二次鉴权。
- 失效处理：撤权、删除、覆盖后返回稳定状态。

**不做：** 检索（`retrieval`）、生成（`qa`）。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `S/citations/{citation_id}` | `CitationPreview` |

字段：`CitationView{citation_id,number,title,locator}`；`CitationPreview` 加 `text`、`highlight_ranges[{start,end}]`。

二次鉴权必须同时校验：

1. 会话本人；
2. 引用绑定属于该消息与该轮证据；
3. 当前租户与知识库权限；
4. 文档与 `version_id` 有效性。

约定：

- 每条回答的引用编号从 1 开始且唯一。
- 失效版本 → `410 VERSION_UNAVAILABLE`；撤权/越权 → `403 FORBIDDEN`；不存在 → `404 NOT_FOUND`。
- 预览返回净化文本；网页预览清理活动内容；高亮范围以 Unicode 字符索引表示。

## 3. 依赖

- 表：`citation_bindings`。
- 端口：`AuthzPort`（A）、`ContentReader.get_excerpt`（B）。
- 契约：`contracts/qa.py`（`CitationView`、`CitationPreview`）、`contracts/errors.py`。

## 4. 技术栈

- FastAPI + SQLAlchemy 2.x async；绑定在生成完成时写入，`(message_id,number)` 唯一。
- 测试：pytest + Fake `ContentReader` + 授权矩阵。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/rag/citations/tests
```

- 伪造编号 404；跨租户编号 404/403。
- 撤权 403；覆盖/删除 410。
- 片段与 `SourceRef` 一致；高亮范围在边界内。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 3 | 绑定写入与预览 |
| 阶段 3 | 四项二次鉴权与失效状态 |
| 阶段 3 | 与 B 的 `get_excerpt` 联调 |

## 7. 验收标准

- s05 引用部分：引用准确率 ≥ 95%。
- 编号不可伪造；撤权/删除/覆盖后状态正确。
- 预览与生效版本一致，不泄露失效或未发布内容。
- 状态可被前端稳定区分（403/404/410）。
