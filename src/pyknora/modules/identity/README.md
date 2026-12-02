# identity · M1 身份与租户隔离

> 对应系统架构 M1 / PRD FR-001（登录、工作区与资源访问隔离）。

## 职责

- **accounts/**：账号、登录登出、服务端会话、CSRF（users / auth_sessions 表）。
- **tenancy/**：工作区、成员、三角色、库级授权（workspaces / workspace_members / kb_access 表）。
- **adapters/authz.py**：`AuthzPort` 实现（resolve / require_kbs / recheck_actor / grant_creator）。
- **ops.py**：受控运维入口（建号、建租户，保证工作区至少一位管理员）。

## 对外

- 契约：`contracts/identity.py`（视图类型、AuthPrincipal/AuthContext/AuthorizedScope、
  AuthzPort / ChatScopePort / KnowledgeScopePort）。
- 路由：`/auth/*`、`/workspaces*`（members、knowledge-bases/{kb_id}/grants）。
- 端口实现经 `app/container.py` 注入。

## 测试

```powershell
uv run pytest src/pyknora/modules/identity
```

跨模块的租户隔离回归在 `integration-tests/scenarios/s01_tenant_isolation/`。
