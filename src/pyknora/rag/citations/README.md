# citations · 引用绑定与预览

> 所属：C 域 rag · 负责人 C

## 1. 职责

- 将问答中的引用角标绑定到 `SourceRef`（消息、文档、版本、切片、定位）。
- 引用预览：返回高亮原文与上下文，需**实时二次鉴权**。
- 失效处理：撤权、删除、覆盖后返回稳定状态。

**不做：** 检索（`retrieval`）、生成（`qa`）。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/citations/{citation_id}` | 引用预览 |

响应：`CitationView{citation_id, doc_id, version_id, chunk_id, locator, snippet, available}`。

二次鉴权必须同时校验：

1. 会话归属；
2. 引用绑定（角标属于该消息、该轮证据）；
3. 当前租户与知识库权限；
4. 文档与版本有效性。

约定：

- 伪造或不存在的编号返回 404。
- 撤权返回 403；删除/覆盖返回 410 `citation_gone`，`available=false`。
- 预览片段是已发布版本的子串，不重新生成；网页正文预览前清理活动内容。

## 3. 依赖

- 表：`citation_bindings`。
- 端口：`AuthzPort`（A）、`ContentReader`（B，取片段与定位）。
- 契约：`contracts/qa.py`（`Citation`、`CitationView`、`CitationState`）。

## 4. 技术栈

- FastAPI + SQLAlchemy 2.x async。
- 绑定在生成完成时一次性写入；`(message_id, ordinal)` 唯一。
- 测试：pytest + Fake `ContentReader` + 授权矩阵。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/rag/citations/tests
```

- 伪造编号 404；跨租户编号 404。
- 撤权后 403；覆盖/删除后 410 且 `available=false`。
- 片段与 `SourceRef` 一致（同版本同定位）；预览返回高亮与上下文。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D18 | 绑定写入与预览 |
| D19 | 四项二次鉴权与失效状态 |
| D20+ | s05 引用部分 |

## 7. 验收标准

- s05 引用部分通过：引用准确率 ≥ 95%（人工标注核验结论、位置与编号映射）。
- 编号不可伪造；撤权/删除/覆盖后状态正确。
- 预览内容与发布版本一致，不泄露未发布版本或已失效版本。
- 失效状态可被前端稳定区分（403/404/410）。
