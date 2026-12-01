# identity · 登录、会话与 CSRF

> 所属：A 域 platform · 负责人 A

## 1. 职责

- 内置账号登录、登出；**服务端会话存 PostgreSQL**，会话只保存登录身份。
- 角色与权限不写入会话，按请求的当前租户重新计算（见 `AuthzPort`）。
- CSRF 令牌签发与轮换；登出使服务端会话立即失效。

**不做：** 成员与知识库授权（`tenancy`）、权限执行（`AuthzPort`）。

## 2. 接口规范

| 方法 | 路径 | 请求 | 响应 |
| --- | --- | --- | --- |
| `POST` | `/auth/login` | `LoginRequest{username, password}` | `LoginResponse{user, workspaces[]}` + 会话 Cookie + CSRF |
| `POST` | `/auth/logout` | 无 | `Ack` |
| `GET` | `/auth/me` | 无 | `AuthContext{user, workspace_id, role, scope}` |

约定：

- Cookie：`HttpOnly`、`Secure`（生产）、`SameSite`、`Path=/`。
- 变更类请求必须携带 `X-CSRF-Token`；缺失或错误一律 `403 csrf_invalid`。
- 登录失败统一 `401 auth_failed`，不区分"账号不存在"与"口令错误"。

## 3. 依赖

- 表：`users`、`auth_sessions`（迁移 `0001–0099`）。
- 共享：`shared/security/passwords.py`、`shared/security/csrf.py`。
- 契约：`contracts/auth.py`、`contracts/errors.py`。

## 4. 技术栈

- FastAPI + Pydantic v2；SQLAlchemy 2.x async。
- 口令加盐哈希（argon2）；会话令牌随机生成，入库只存哈希。
- 测试：pytest + 临时 schema。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/platform/identity/tests
```

- `test_login.py`：成功、口令错误、禁用账号、会话建立、限速。
- `test_session_csrf.py`：CSRF 轮换、过期、缺失/跨会话令牌拒绝、登出后旧会话失效。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D04 | 登录/登出/服务端会话 |
| D05 | CSRF 签发、轮换与校验 |
| D06 | 与 `app/` 装配、Cookie 安全属性联调 |
| D12+ | s01 中用真实登录夹具替代 Fake |

## 7. 验收标准

- 登录成功可拿到会话与 CSRF；登出后旧会话立即 401。
- 所有变更请求缺 CSRF 返回 403；令牌轮换后旧令牌失效。
- 密码与令牌不以明文入库、不入日志。
- 同一用户跨租户登录后，角色随所选租户重新计算。
