# A 域交付说明（平台底座）

> 范围口径：**精简范围（P0 · 知识库与索引）**。本文档反映 A 域 S-A1~S-A6 已实际交付的代码，供 B / C / D 三人联调对齐。
> 分支：`wang`。提交链：`173c803`(S-A1) → `11bd39e`(S-A2+S-A3) → `47fae7b`(审查修复) → `82bb491`(S-A5+S-A4) → `a30a1b4`(S-A6)。
> 测试基线：A 域全量 `pytest` 122 绿，`ruff check` / `ruff format` 全绿，`lint-imports` 2 KEPT（四域隔离 + 分层未破坏）。

---

## 1. A 域负责什么

A 是**平台底座**，四人中唯一"只被依赖、不依赖别人"的角色。负责：

| 能力 | 对应任务 | 落点 |
| --- | --- | --- |
| 登录 / 会话 / CSRF | S-A2 | `platform/identity/` |
| 工作区 / 成员 / 三角色 / 库级授权 | S-A2 + S-A3 | `platform/tenancy/` |
| 最小 Embedding 配置（草稿/探测/激活） | S-A5 | `platform/model_config/` |
| 运行终态 / 审计（脱敏） | S-A4 | `platform/runtime_control/` |
| 对外三端口 + 应用装配 | S-A1 | `platform/adapters/`、`app/` |
| 受控运维入口 + 证据导出 | S-A1 + S-A6 | `platform/ops.py` |

**不负责**：文档解析入库（B）、检索生成（C）、识别质量评测（D）。

---

## 2. 三个对外端口（重点）

端口签名定义在 `src/pyknora/contracts/ports.py`，实现分别在 `platform/adapters/{authz,model_config,run}.py`。装配层在 `app/container.py` 统一注入。

### 2.1 `AuthzPort` —— 身份解析与库级授权

实现：`platform/adapters/authz.py::AuthzAdapter`。**调用方：B、C。**

```python
class AuthzPort(Protocol):
    def resolve(
        self, principal: AuthPrincipal, workspace_id: uuid.UUID, request_id: uuid.UUID
    ) -> Awaitable[AuthContext]: ...

    def require_kbs(
        self, ctx: AuthContext, kb_ids: Sequence[uuid.UUID], action: GrantLevel
    ) -> Awaitable[AuthorizedScope]: ...

    def recheck_actor(
        self,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        kb_ids: Sequence[uuid.UUID],
        action: GrantLevel,
        tx: object | None = None,
    ) -> Awaitable[AuthorizedScope]: ...

    def grant_creator(
        self, ctx: AuthContext, kb_id: uuid.UUID, tx: object | None = None
    ) -> Awaitable[KbGrantView]: ...
```

**各方法语义：**

| 方法 | 语义 | 失败行为 |
| --- | --- | --- |
| `resolve` | 校验会话有效性 + 工作区存在 + 成员关系，返回带 `role` 的 `AuthContext` | 会话失效 / 工作区不存在 / 非成员 → `403 FORBIDDEN`（**不泄露存在性**） |
| `require_kbs` | 对 `kb_ids` 逐个做库级授权校验，通过则返回 `AuthorizedScope` | 任一库未满足 → `403 FORBIDDEN` |
| `recheck_actor` | 与 `require_kbs` 等价，但**不依赖会话**，供异步任务 / Worker 做二次鉴权（撤权即时生效） | 同上 |
| `grant_creator` | 给知识库创建者授予 `MANAGE` 级授权（B 建库后回调） | — |

**授权矩阵（`_effective_level`，架构 §9.1）：**

| 角色 | 有效权限推导 |
| --- | --- |
| `WORKSPACE_ADMIN` | 恒 `MANAGE`（无需 kb_access 记录） |
| `CONTRIBUTOR` | 取 `kb_access` 里的授权层级，未授权则无权限 |
| `KNOWLEDGE_USER` | 有授权时**封顶 `READ`**，无授权则无权限 |

`MANAGE ⊇ WRITE ⊇ READ`（`_satisfies`）。**跨租户访问一律 403**。

> B/C 调用要点：校验"某个用户能否读/写某批库"，直接用 `require_kbs(ctx, kb_ids, GrantLevel.READ/WRITE)`；异步任务里要用 `recheck_actor` 而非 `resolve`（后者要求有效会话，任务里没有）。

### 2.2 `ModelConfigPort` —— 生效模型配置与解密

实现：`platform/adapters/model_config.py::ModelConfigAdapter`。**调用方：B、C。**

```python
class ModelConfigPort(Protocol):
    def get_runtime(
        self,
        workspace_id: uuid.UUID,
        model_type: ModelType,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> Awaitable[ModelRuntime]: ...
```

**语义：** 查该工作区 `model_type` 下 `ACTIVE` 的配置，解密 `api_key` 返回短生命周期 `ModelRuntime`（`api_key` 用 `SecretStr`，`embedding_dimension` 从探测结果取）。无 `ACTIVE` 配置 → `404 NOT_FOUND`。

> **本期仅 `EMBEDDING`**。`migration_plan` 参数保留签名，S-A5（索引迁移）细化。B 做 Embedding 时调用 `get_runtime(ws_id, ModelType.EMBEDDING)` 即可拿到 endpoint + 解密后的 key + 维度。

### 2.3 `RunPort` —— 运行唯一终态与脱敏审计

实现：`platform/adapters/run.py::RunAdapter`。**调用方：C（B 可选）。**

```python
class RunPort(Protocol):
    def start(
        self, spec: RunStartSpec, tx: object | None = None
    ) -> Awaitable[RunView]: ...

    def finish(
        self,
        ctx: AuthContext,
        run_id: uuid.UUID,
        outcome: RunOutcome,
        tx: object | None = None,
    ) -> Awaitable[RunView]: ...

    def cancel_requested(
        self, ctx: AuthContext, run_id: uuid.UUID
    ) -> Awaitable[bool]: ...

    def audit(
        self, event: AuditEventInput, tx: object | None = None
    ) -> Awaitable[None]: ...
```

**各方法语义：**

| 方法 | 语义 |
| --- | --- |
| `start` | 建一条 `RUNNING` 运行记录，返回 `RunView` |
| `finish` | 条件更新 `WHERE status=RUNNING`，**并发下只有一次终结生效**；无匹配（已终结/不存在）→ `409 INVALID_STATE` |
| `cancel_requested` | 只记录取消**意图**（`cancel_requested_at`），不改终态，返回是否命中 |
| `audit` | 落一条审计事件；`action` 按 **`^[A-Z][A-Z0-9_]{1,63}$`（UPPER_SNAKE_CASE）** 校验，不合规 → `400 INVALID_REQUEST` |

> C 做问答/生成时：`start` 开运行 → 结束 `finish(ctx, run_id, RunOutcome(status=...))`；终止生成时 `cancel_requested` 记意图，真正的停止逻辑由 C 自己消费该信号。

---

## 3. HTTP API 清单

统一前缀 `/api/v1`（`app/routers.py`）。所有响应包 `ApiResponse`（`{data, request_id}`），错误包 `{error, request_id}`。

鉴权缩写：**公开** = 无需登录；**已登录** = 需有效会话；**ADM** = `WORKSPACE_ADMIN`；**本人** = 运行发起者本人。变更请求需 `X-CSRF-Token` 头。

### 3.1 身份 `/auth/*`

| 方法 | 路径 | 鉴权 | 说明 |
| --- | --- | --- | --- |
| GET | `/auth/csrf` | 公开 | 下发 CSRF Cookie，返回 `{csrf_token}` |
| POST | `/auth/login` | 公开 + CSRF | 登录，下发会话 Cookie + 轮换 CSRF Cookie，返回 `SessionView` |
| POST | `/auth/logout` | 已登录 + CSRF | 注销，服务端会话失效 + 清 Cookie |
| GET | `/auth/me` | 已登录 | 返回当前 `UserView` |

### 3.2 工作区 `/workspaces/*`

| 方法 | 路径 | 鉴权 | 说明 |
| --- | --- | --- | --- |
| GET | `/workspaces` | 已登录 | 已加入租户列表（分页），含本人角色与 `can_create_kb` |
| GET | `/workspaces/{workspace_id}` | 成员 | 租户详情（本人角色） |
| GET | `/workspaces/{workspace_id}/members` | ADM | 成员列表（分页） |
| POST | `/workspaces/{workspace_id}/members` | ADM + CSRF | 加成员（`MemberInput`） |
| PATCH | `/workspaces/{workspace_id}/members/{user_id}` | ADM + CSRF | 改角色 / `can_create_kb`（`RolePatch`） |
| DELETE | `/workspaces/{workspace_id}/members/{user_id}` | ADM + CSRF | 移除成员（最后一个管理员不可移除） |
| GET | `/workspaces/{workspace_id}/knowledge-bases/{kb_id}/grants` | ADM | 库授权列表（分页） |
| PUT | `/workspaces/{workspace_id}/knowledge-bases/{kb_id}/grants/{user_id}` | ADM + CSRF | 设置库授权（`KbGrantInput`） |
| DELETE | `/workspaces/{workspace_id}/knowledge-bases/{kb_id}/grants/{user_id}` | ADM + CSRF | 撤销库授权（即时生效） |

> **注意**：A 域**没有** `POST /workspaces`（创建工作区）。建租户 / 建号走受控运维 CLI（见 §6），不暴露 HTTP。

### 3.3 模型配置 `/workspaces/{workspace_id}/model-configs/*`

`model_type` 路径参数按枚举校验（本期只用到 `EMBEDDING`）。

| 方法 | 路径 | 鉴权 | 说明 |
| --- | --- | --- | --- |
| GET | `.../model-configs` | ADM | 按 `model_type` 分组的槽位列表 |
| GET | `.../model-configs/{model_type}/versions` | ADM | 版本列表（分页） |
| POST | `.../model-configs/{model_type}/versions` | ADM + CSRF | 建草稿（`ModelConfigInput`，`api_key` 落库为密文，响应返回掩码） |
| GET | `.../model-configs/{model_type}/versions/{model_config_id}` | ADM | 版本详情（含掩码 + 最近探测结果） |
| DELETE | `.../model-configs/{model_type}/versions/{model_config_id}` | ADM + CSRF | 删版本 |
| POST | `.../model-configs/{model_type}/versions/{model_config_id}/probe` | ADM + CSRF | 探测，返回 `ProbeResult`（含维度） |
| POST | `.../model-configs/{model_type}/versions/{model_config_id}/activation` | ADM + CSRF | 激活（未探测 → `409 MODEL_PROBE_REQUIRED`；激活后同类型旧 `ACTIVE` 自动 `RETIRED`） |

### 3.4 运行与审计 `/workspaces/{workspace_id}/*`

| 方法 | 路径 | 鉴权 | 说明 |
| --- | --- | --- | --- |
| GET | `/workspaces/{workspace_id}/runs/{run_id}` | ADM 或本人 | 运行详情；他人 403、跨租户/不存在 404 |
| GET | `/workspaces/{workspace_id}/audit-events` | ADM | 审计列表（分页）；筛选 `run_id` / `action` / `from_at`（含）/ `to_at`（不含） |

> **注意**：本期**没有** `POST /runs/{id}/cancel` HTTP 端点（取消意图目前仅通过 `RunPort.cancel_requested` 供 C 的会话路由消费）；`GET /runs` 列表也未开放，只有 `GET /runs/{run_id}` 单查。

---

## 4. 鉴权与会话模型

| 项 | 约定 |
| --- | --- |
| 角色 | `WORKSPACE_ADMIN` / `CONTRIBUTOR` / `KNOWLEDGE_USER`（`contracts/enums.py`） |
| 授权层级 | `READ` / `WRITE` / `MANAGE`（`MANAGE ⊇ WRITE ⊇ READ`） |
| 会话 Cookie | `__Host-pyknora_session`，`HttpOnly` / `Secure` / `SameSite=Lax` / `Path=/`；令牌**只存 SHA-256 摘要** |
| CSRF | double-submit：`X-CSRF-Token` 头 vs `__Host-pyknora_csrf` Cookie 比对；登录后轮换 |
| 跨租户 | 一律 `403 FORBIDDEN`（不泄露资源存在性）；本租户内不存在 → `404 NOT_FOUND` |
| 角色随请求重查 | 同一用户跨租户角色不同；切换租户时经 `resolve` 重新计算 |
| username | 规范化唯一（`strip + lower`） |
| `can_create_kb` | 输出层按角色覆盖：ADM 恒 `True`、USE 恒 `False`、CON 取存储标记 |

---

## 5. 数据表（迁移 `0002_platform_baseline.py`）

A 号段 `0001–0099`。共 8 张表：

| 表 | 说明 | 跨域约定 |
| --- | --- | --- |
| `users` | 账号（`username` 规范化唯一、argon2 口令哈希） | — |
| `auth_sessions` | 服务端会话（`token_hash` 64 字符 SHA-256） | — |
| `workspaces` | 租户（软删 `deleted_at`） | — |
| `workspace_members` | 成员（`workspace_id + user_id` 复合主键，含角色） | — |
| `kb_access` | 库级授权（`workspace_id + kb_id + user_id`） | **`kb_id` 跨域只存 ID，不建外键** |
| `model_configs` | 模型配置版本（`api_key` 信封加密、`probe_result` JSONB） | — |
| `runs` | 运行记录（`cancel_requested_at`、唯一终态） | — |
| `audit_events` | 审计事件（脱敏，`action` 白名单校验） | — |

> `kb_id` 的归属校验：A 无法自己判断库归属（跨域只存 ID），本期望由 B 的 `KnowledgeScopePort.find_active_kbs` 提供；当前 A 侧做成**可注入端口 + 默认实现（信任传入 `kb_id`）**，等 B 就绪后替换（见 §7）。

---

## 6. 受控运维 CLI

`python -m pyknora.platform.ops <子命令>`（仅部署用，不暴露 HTTP）：

```bash
# 建号
python -m pyknora.platform.ops create-user --username alice --password secret [--display-name "Alice"]

# 建租户并指定管理员（需先建号）
python -m pyknora.platform.ops create-workspace --name ws1 --admin-username alice

# 导出 A 域运行/审计证据快照（仅 A 负责的 db_snapshot）
python -m pyknora.platform.ops evidence --run-id demo-01 --out dist/evidence
```

`evidence` 产出 `dist/evidence/<run_id>/db_snapshot.json`（`runs` / `audit_events` 的计数快照）。完整证据包（api_trace / index_snapshot / report / pytest.xml / runbook）由 D 的 devtools 汇总，A 不越界。

---

## 7. 给 B / C / D 的对接要点

### 7.1 你们要调用的（A 提供）

| 端口 | 谁用 | 何时 |
| --- | --- | --- |
| `AuthzPort.resolve / require_kbs / recheck_actor` | B、C | 任何"读/写某库"前做授权；异步任务用 `recheck_actor` |
| `ModelConfigPort.get_runtime` | B（Embedding）、C | 需要生效模型 endpoint + 解密 key + 维度时 |
| `RunPort.start / finish / cancel_requested / audit` | C（B 可选） | 问答/生成的生命周期 + 审计落库 |

### 7.2 A 依赖你们、但**当前用 Mock / 降级**的

| 依赖端口 | 归属 | A 当前处理 | 后续 |
| --- | --- | --- | --- |
| `KnowledgeScopePort.find_active_kbs` | B | 可注入端口，默认**信任传入 `kb_id`** | B 就绪后替换真实实现，补库归属校验 |
| `ModelProviderPort.probe` | C | 默认 Mock：EMBEDDING 返回固定维度 768 | C 就绪后替换为真实探测 |

> 这两处不影响 A 的授权链 / 配置链跑通，也不阻塞 B/C/D。

### 7.3 一个边界说明

「撤权后**原文/原件**不可访问」这条，A 侧只验到**授权层**（`require_kbs` / `recheck_actor` 撤权即 403）——原文/原件的实际返回是 B 的 `ContentReader` 职责，端到端拦截需 B 接入后联测。

---

## 8. 快速自测

```powershell
# A 域全量测试（122 绿）
uv run pytest src/pyknora/contracts src/pyknora/shared src/pyknora/platform src/pyknora/app

# 跨租户/角色权限矩阵专项回归（403 用例集）
uv run pytest src/pyknora/platform/tests/test_cross_slice_permissions.py

# 分层契约 + 代码风格
uv run lint-imports
uv run ruff check src/pyknora/platform src/pyknora/app
uv run ruff format --check src/pyknora/platform src/pyknora/app

# 迁移（需 docker pg）
uv run alembic upgrade head
```
