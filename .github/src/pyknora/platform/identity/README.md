# identity · 登录、会话与 CSRF

> 所属：A 域 platform · 负责人 A · 依据 01 §2.1、02 §2.1

## 1. 职责

- 内置账号登录、登出；**服务端会话存 PostgreSQL**，只保存登录身份。
- 角色与权限不写入会话，按请求的当前工作区重新计算。
- CSRF 令牌签发与轮换；登出使服务端会话立即失效。

**不做：** 成员与库授权（`tenancy`）、权限执行（`AuthzPort`）。

## 2. 接口规范

| 方法 | 路径 | 请求 | 响应 |
| --- | --- | --- | --- |
| GET | `/auth/csrf` | 无 | `CsrfView{csrf_token}`；分配或续用绑定 Cookie |
| POST | `/auth/login` | `LoginInput{username,password}` + CSRF | `SessionView{user,expires_at,csrf_token}` + 会话 Cookie |
| POST | `/auth/logout` | 无 | `Ack{ok}` |
| GET | `/auth/me` | 无 | `UserView{user_id,username,display_name}` |

约定：

- Cookie 名 `__Host-pyknora_session`；`HttpOnly; Secure; SameSite=Lax; Path=/`。
- 变更请求带 `X-CSRF-Token`；缺失/错误 → `403 CSRF_INVALID`。
- 登录失败 → `401 INVALID_CREDENTIALS`，不区分账号是否存在；会话缺失 → `401 SESSION_REQUIRED`。
- 登录成功轮换登录会话与 CSRF。

## 3. 依赖

- 表：`users`、`auth_sessions`（迁移 `0001–0099`）。
- 共享：`shared/security/passwords.py`、`shared/security/csrf.py`。
- 契约：`contracts/auth.py`、`contracts/common.py`、`contracts/errors.py`。

## 4. 技术栈

- FastAPI + Pydantic v2；SQLAlchemy 2.x async。
- 口令加盐哈希；会话令牌随机生成，入库只存 `token_hash`。
- 测试：pytest + 临时 schema。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/platform/identity/tests
```

- `test_login.py`：成功、错误口令、禁用账号、会话建立、CSRF 获取与轮换。
- `test_session_csrf.py`：过期、缺失/错误令牌、登出后旧会话失效。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 2 | 登录/登出/服务端会话 |
| 阶段 2 | CSRF 签发、轮换与校验 |
| 阶段 2 | 与 `app/` 装配、Cookie 安全属性 |
| 阶段 3 起 | s01 真实登录夹具 |

## 7. 验收标准

- 登录返回 `SessionView` 并设置 Cookie；登出后旧会话立即 401。
- 缺 CSRF 一律 403；令牌轮换后旧值失效。
- 密码与令牌不以明文入库、不入日志。
- 同人跨租户登录后角色按所选工作区重算。
