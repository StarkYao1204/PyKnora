# identity · 账号、会话与工作区

## 职责

**accounts/** 账号与会话

- 登录、登出、服务端会话：Cookie 只存随机令牌，数据库存 SHA-256 摘要；登录成功轮换 CSRF；改口令后其它会话全部失效。
- 登录限流（`rate_limit.py`）：按来源地址与账号两个维度计数，计数存数据库（`login_rate_buckets`），跨进程共享；任一维度被锁即 429。
- 自助注册与管理员审核（`registration.py`）：注册后为 `PENDING`，被拒绝过可重新提交；通过后加入审核人所在的工作区。凭部署验证码（`ADMIN_REGISTER_CODE`）可新建工作区并直接成为管理员，验证码未配置时接口关闭。
- 口令策略 15–64 个字符；用户名 3–64 个字符，入库前去空白并转小写。

**tenancy/** 工作区与成员

- 一个账号只属于一个工作区（`workspace_members.user_id` 唯一）。
- 管理员直接建号、改角色、启用 / 停用、重置口令、移除（等价于停用）；工作区始终至少保留一位启用的管理员。
- 所有成员变更先锁工作区行，再复核操作者仍是启用的管理员。

**adapters/authz.py** 权限判定

- `AuthzAdapter` 实现 `AuthzPort`：`resolve`（从会话推导授权上下文）、`require_kbs`（库级动作鉴权）、`recheck_actor`（Worker 侧零信任复核）、`require_can_create_knowledge_base`。
- 判定口径：跨工作区 403；库不存在或已删除 404；普通用户访问他人的个人库按 404；未激活或被停用的账号 403。被拒绝的访问写入审计（尽力而为）。

**ops.py** 运维命令

- `pyknora ops create-user` / `create-workspace`：带外初始化账号与工作区，建好即可登录。

## 权限口径

| 情形 | 结果 |
| --- | --- |
| 未登录、会话过期或已注销 | 401 `SESSION_REQUIRED` |
| 跨工作区访问 | 403 `FORBIDDEN` |
| 同工作区内不存在或他人的资源 | 404 `NOT_FOUND` |
| 账号待审核 / 被拒绝 / 成员被停用 | 403 `ACCOUNT_PENDING` / `ACCOUNT_REJECTED` / `ACCOUNT_DISABLED`（仅口令正确时区分） |
| 请求缺少或伪造 CSRF | 403 `CSRF_INVALID` |
| 连续失败触发限流 | 429 `RATE_LIMITED`，`details.retry_after_ms` 给出等待时间 |

## 对外

- 类型与端口：`contracts/identity.py`。
- 路由（`/api/v1`）：

| 路径 | 说明 |
| --- | --- |
| `GET /auth/csrf`、`POST /auth/login`、`POST /auth/logout`、`GET /auth/me`、`POST /auth/change-password` | 会话 |
| `POST /auth/register`、`POST /auth/register-admin` | 自助注册 / 凭验证码建管理员 |
| `GET /workspaces`、`GET /workspaces/{w}` | 工作区 |
| `GET /workspaces/{w}/members` 及其下的建号、改角色、启停、重置口令、移除 | 成员管理（管理员） |
| `GET /workspaces/{w}/registrations` 及 `approve` / `reject` | 注册审核（管理员） |

## 测试

```powershell
uv run pytest src/pyknora/modules/identity
```

跨工作区隔离与越权回归见 `integration-tests/scenarios/s01_tenant_isolation/`、`s09_authz_regression/`。
