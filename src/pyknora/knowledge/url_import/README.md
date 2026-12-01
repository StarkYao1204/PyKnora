# url_import · 单 URL 导入

> 所属：B 域 knowledge · 负责人 B

## 1. 职责

- 单 URL 提交、平台白名单初检、**工作区管理员逐条人工确认**、抓取、归档、去重。
- 抓取前执行 `robots.txt`、许可与出站目标检查；仅允许 HTTP(S)。
- SSRF 防护：阻断私有、环回、链路本地与其他保留地址；重定向**逐跳**复核。
- 归档网页快照作为文档来源，进入标准入库流程。

**不做：** 网页正文解析细节（`ingestion/parsers/html.py`）、质量复核（D）。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/url-imports` | 提交 `{url, kb_id}`；状态 `pending_confirmation` |
| `GET` | `/url-imports?kb_id=` | 列表 |
| `GET` | `/url-imports/{id}` | 详情（合规结论、抓取状态、去重结果） |
| `POST` | `/url-imports/{id}/confirm` | 仅管理员；记录确认人、时间、授权依据 |
| `DELETE` | `/url-imports/{id}` | 取消未确认的导入 |

状态机：`pending_confirmation → fetching → archived → queued`，异常进入 `rejected` / `failed`。确认与文档解析状态分别管理。

**去重：** 同一知识库内，规范化 URL 且内容哈希未变时复用已有文档并记录去重结果；内容变更走版本发布；重新导入同样需人工确认。

## 3. 依赖

- 表：`url_imports`、`source_archives`。
- 共享：`shared/storage`（归档落盘）、`shared/observability`（出站审计）。
- 端口：`AuthzPort`、`IngestTaskPort`。

## 4. 技术栈

- httpx：超时、大小上限（流式截断）、`follow_redirects=False` 逐跳判定。
- 白名单来自**部署配置**，非用户可配；robots 按 UA 解析并缓存。
- 测试：pytest + 本地 mock HTTP 服务。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/knowledge/url_import/tests
```

- SSRF：内网 IP、`localhost`、链路本地、重定向到内网全部拒绝。
- 白名单：未授权域名拒绝；robots 禁止路径拒绝；许可不明终止。
- 去重：同规范化 URL 且内容未变返回既有文档；内容变更走新版本。
- 确认留痕：确认前不入队；确认后记录人/时间/依据；非管理员确认 403。
- 登录墙/验证码/付费墙：终止并留痕。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D12 | 提交与合规策略（第二波起始） |
| D13 | 抓取、逐跳复核、归档 |
| D14 | 去重与确认留痕 |
| D15+ | s04 场景 |

## 7. 验收标准

- s04 白名单、robots、SSRF、去重全部通过。
- 未确认的 URL 不进入入库队列；确认动作可审计且仅管理员可做。
- 归档记录标题、原始 URL、最终 URL、抓取时间与内容哈希。
- 出站请求记录目标、耗时、结果，不含正文。
