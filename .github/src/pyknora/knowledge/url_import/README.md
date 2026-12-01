# url_import · 单 URL 导入

> 所属：B 域 knowledge · 负责人 B · 依据 01 §3、02 §3

## 1. 职责

- 单 URL 提交、平台固定白名单初检、**工作区管理员逐条确认**、抓取、归档、去重。
- 抓取前执行 `robots.txt`、许可与出站目标检查；仅允许 HTTP(S)。
- SSRF 防护：阻断私有、环回、链路本地与保留地址；重定向**逐跳**复核。
- 归档网页快照作为文档来源，进入标准入库流程。

**不做：** 网页正文解析细节（`ingestion/parsers`）、质量复核（D）。

## 2. 接口规范

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `K/url-imports?status=` | ADM 或 CON/WRITE | `Page<UrlImportView>`；CON 仅见本人提交 |
| POST | `K/url-imports` | ADM 或 CON/WRITE | `UrlImportInput{url}` → 201 `PENDING_CONFIRMATION` |
| GET | `K/url-imports/{url_import_id}` | ADM 或有权限的原发起者 | 详情（去重/版本结果） |
| POST | `K/url-imports/{url_import_id}/confirmation` | **仅 ADM** | `UrlConfirmInput{authorization_note}` → 202；登记确认人/依据并入队 |

`UrlStatus`：`PENDING_CONFIRMATION` / `QUEUED` / `FETCHING` / `PROCESSING` / `DEDUPED` / `READY` / `REJECTED` / `FAILED`。

**去重：** 同一知识库内，规范化 URL 且内容哈希未变 → `DEDUPED` 复用已有文档；内容变化走版本发布；重新导入仍需确认。

## 3. 依赖

- 表：`url_imports`、`source_archives`。
- 共享：`shared/storage`、`shared/observability`。
- 端口：`AuthzPort`；任务 `FETCH_URL`（`JobPayloadV1`）。

## 4. 技术栈

- httpx：超时、大小上限（流式截断）、`follow_redirects=False` 逐跳判定。
- 白名单来自部署配置，用户不可改；robots 按 UA 解析并缓存。
- 测试：pytest + 本地 mock HTTP 服务。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/knowledge/url_import/tests
```

- SSRF：内网、`localhost`、链路本地、重定向到内网全部拒绝。
- 白名单外域名 `403 URL_POLICY_BLOCKED`（带 `reason_code`）；robots 禁止路径拒绝。
- 去重：同规范化 URL 且内容未变返回 `DEDUPED`；变化走新版本。
- 确认：未确认不入队；非 ADM 确认 403；确认留痕（人/时间/依据）。
- 登录墙/验证码/付费墙：终止并留痕。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 3 | 提交与合规策略（第二波） |
| 阶段 4 | 抓取、逐跳复核、归档 |
| 阶段 4 | 去重与确认留痕 |
| 阶段 4 起 | s04 场景 |

## 7. 验收标准

- s04 白名单、robots、SSRF、去重全部通过。
- 未确认 URL 不进入入库队列；确认动作可审计且仅 ADM。
- 归档记录标题、原始/最终 URL、抓取时间、许可与哈希。
- 出站记录目标、耗时、结果，不含正文。
