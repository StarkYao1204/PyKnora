# s01 · 跨租户隔离

> 主要域：A（身份/授权）+ C（检索/会话） · 复核：A、C

## 目标

验证双租户与三角色的隔离边界，以及同一用户跨租户的角色重算。

## 前置

- 种子：租户 A/B；`WORKSPACE_ADMIN` / `CONTRIBUTOR` / `KNOWLEDGE_USER`；同一用户在 A 为 ADM、在 B 为 USE；一个撤权账号。
- 两租户各有已发布（`READY` 且为 `active_version_id`）的知识库与文档。

## 步骤

1. `GET /auth/csrf` → `POST /auth/login`，取得会话与 CSRF。
2. `GET /workspaces`、`GET W/knowledge-bases`、`GET K/documents`；按 B 的 ID 直读。
3. 用 A 的会话发起检索与问答。
4. 撤权后复用同一会话再访问。
5. 用 B 的会话访问 A 的资源。
6. 同一用户切到 B 租户，确认角色与权限重算。

## 验收编号

| 编号 | 验收点 |
| --- | --- |
| S01-1 | A 的列表不含 B 资源；按 B 的 ID 直读返回 `403 FORBIDDEN`（`AC-01.3`），文案不泄露详情 |
| S01-2 | 检索与问答结果不含 B 的 `SourceRef`；请求含越权 `kb_id` 时整项拒绝并审计 |
| S01-3 | 撤权在同一会话立即生效（403），无需重新登录 |
| S01-4 | 同租户内不存在的资源返回 404；失效引用 410 `VERSION_UNAVAILABLE` |
| S01-5 | 会话与 CSRF 不跨租户复用；切租户后角色重算 |
| S01-6 | 历史消息、改写输入、引用预览均按当前权限过滤 |

## 运行

```powershell
uv run pytest integration-tests/scenarios/s01_tenant_isolation
```
