# identity · M1 身份、会话与工作区

## 职责

- **accounts/**：账号状态（PENDING / ACTIVE / REJECTED）、登录登出、服务端会话、CSRF、
  数据库登录限流（`users` / `auth_sessions` / `login_rate_buckets`）。
- **tenancy/**：工作区、成员、两角色（`WORKSPACE_ADMIN` / `USER`）、注册审核。
- **adapters/authz.py**：`AuthzPort` 实现（`resolve` / `require_kbs` / `recheck_actor` /
  `require_can_create_knowledge_base`）；库级授权表已下线。
- **ops.py**：受控运维入口（口令 15–64 位、账号必须 ACTIVE）。

## 权限口径

- 一个账号只属一个工作区；自助注册后为 `PENDING`，管理员审核通过才可登录。
- 管理员在工作区内拥有 `MANAGE`；普通用户只有 `READ/WRITE`，且文档归属过滤由各模块落实
  （普通用户看不到他人上传的文档，统一按 404 处理）。
- 跨工作区资源一律 403；同工作区缺失/他人资源 404；被停用或未激活账号 403。

## 对外

- 契约：`contracts/identity.py`（视图、`AuthPrincipal` / `AuthContext` / `AuthorizedScope`、
  `AuthzPort` / `ChatScopePort` / `KnowledgeScopePort`）。
- 路由：`/auth/*`（csrf / login / register / register-admin / logout / me / change-password）、
  `/workspaces*`（成员、create-user、审核、重置口令）。
- 会话 Cookie 只存随机令牌，库中存 SHA-256 摘要；登录成功轮换 CSRF。

## 测试

```powershell
uv run --frozen pytest src/pyknora/modules/identity
```

跨模块租户隔离与越权回归见 `integration-tests/scenarios/s01_tenant_isolation/` 与
`s09_authz_regression/`。
