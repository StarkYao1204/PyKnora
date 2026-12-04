# s01 · 租户隔离与权限回归

> 验收：`AC-01.1`（登录隔离）、`AC-01.2`（检索越权拦截）、`AC-01.3`（接口越权 403）、
> `AC-02`（撤权即时生效）。

覆盖（`test_tenant_isolation.py`）：

- 单工作区、两角色（`WORKSPACE_ADMIN` / `USER`）；非成员访问工作区 → 403；
- 跨工作区知识库整批失败；同工作区他人文档按 404 处理；
- 管理员全量可见、普通用户只见自己上传的文档；撤权/停用即时生效；
- 运行与审计的租户隔离。

运行（进程内 SQLite + ASGI，无外部依赖）：

```powershell
uv run --frozen pytest integration-tests/scenarios/s01_tenant_isolation -q
```
