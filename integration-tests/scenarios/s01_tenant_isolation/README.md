# s01 · 租户隔离与权限回归

> 验收：`AC-01.1`（登录隔离）、`AC-01.2`（检索越权拦截）、`AC-01.3`（接口越权 403）、
> `AC-02`（撤权即时生效）、S-A6（同人跨租户角色不同）。

覆盖（`test_tenant_isolation.py`）：

- 同一用户在租户 A 为 `WORKSPACE_ADMIN`、在租户 B 为 `KNOWLEDGE_USER`；
- 非成员访问工作区 → 403；跨租户知识库整批失败；
- 库授权矩阵（READ/WRITE/MANAGE）与撤权即时生效；
- 运行与审计的租户隔离。

运行（进程内 SQLite + ASGI，无外部依赖）：

```powershell
uv run pytest integration-tests/scenarios/s01_tenant_isolation -q
```
