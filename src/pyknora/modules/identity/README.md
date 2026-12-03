# identity · M1 身份与租户隔离

> 对应系统架构 M1 / PRD FR-001（登录、工作区与资源访问隔离）。

## 职责

- **accounts/**：账号、登录登出、服务端会话、CSRF 与数据库登录限流（users / auth_sessions / login_rate_buckets 表）。
- **tenancy/**：工作区、成员、三角色、库级授权（workspaces / workspace_members / kb_access 表）。
- **adapters/authz.py**：`AuthzPort` 实现（resolve / require_kbs / recheck_actor / grant_creator）。
- **ops.py**：受控运维入口（建号、建租户，保证工作区至少一位管理员）。

## 对外

- 契约：`contracts/identity.py`（视图类型、AuthPrincipal/AuthContext/AuthorizedScope、
  AuthzPort / ChatScopePort / KnowledgeScopePort）。
- 路由：`/auth/*`、`/workspaces*`（members、knowledge-bases/{kb_id}/grants）。
- 端口实现经 `app/container.py` 注入。

## 登录限流

默认每个客户端连续 5 分钟内失败 5 次后冷却 5 分钟。失败记录与冷却状态通过数据库跨进程共享，登录成功时清除该客户端的计数。部署前将数据库升级到包含 `0322` 的版本。

登录使用 ASGI 服务提供的客户端地址。经 Nginx 部署时，由 Nginx 设置 `X-Forwarded-For` 并由 Uvicorn 配置只信任该代理地址。代理与应用的信任设置需要成对部署，否则应用会以代理连接地址计数。

## 测试

```powershell
uv run pytest src/pyknora/modules/identity
```

跨模块的租户隔离回归在 `integration-tests/scenarios/s01_tenant_isolation/`。
