# s09 · 越权回归专项（AUTH-01~12）

> 验收：FR-S1-04 / FR-S1-05（验证侧）、PRD `AC-01.1/01.2/01.3`、`AC-02`、`AC-07.3`、
> 系统架构 §9.1 权限矩阵。D 线（组长）主责。
>
> 本套件覆盖 **M1 可落地层**：授权判定（真实 `AuthzAdapter` + `TenancyService`，内存 SQLite）
> 与检索/引用（`devtools` Fake，B/C 真实现前先行）。**HTTP API 层**端到端拦截在 M2 联调补；
> **AUTH-12** 回滚安全红线待 C 的索引代次（M3）。

## 覆盖矩阵

| 编号 | 用例 | 层 | 状态 | 依赖 |
| --- | --- | --- | --- | --- |
| AUTH-01 | 未登录/无效会话访问受保护资源被拒 | 端口 | ✅ | identity（已实现） |
| AUTH-02 | 角色由服务端按成员关系派生（零信任，客户端不可注入 role） | 端口 | ✅ | identity |
| AUTH-03 | 跨工作区**列表**（READ）拒绝 | 端口 | ✅ | identity |
| AUTH-04 | 非成员**查看详情**拒绝，不泄露存在性 | 端口 | ✅ | identity |
| AUTH-05 | 跨工作区**修改**（WRITE/MANAGE）拒绝 | 端口 | ✅ | identity |
| AUTH-06 | **检索**前置范围过滤，结果不含他租户切片 | Fake | ✅ | C 真实检索（M2 端到端） |
| AUTH-07 | 跨工作区**引用读原文**拒绝（二次鉴权） | Fake | ✅ | B `ContentReader`（M2） |
| AUTH-08 | 只读用户不可写（USE 封顶 READ） | 端口 | ✅ | A 上传 API（M2 HTTP） |
| AUTH-09 | 贡献者不可删库（MANAGE 限管理员） | 端口 | ✅ | B 删库 API（M2 HTTP） |
| AUTH-10 | 撤权即时生效 | 端口 | ✅ | identity |
| AUTH-11 | 删除/失效后旧引用读原文 → 410 | Fake | ✅ | B `ContentReader`（M2） |
| AUTH-12 | 回滚旧代次后不暴露已删/已撤权内容（回滚安全红线） | — | ⏭ skip | C 索引代次（M3） |

> 跨租户返回码沿用 README 口径：跨租户 403 `FORBIDDEN`、同租户缺失 404、失效引用 410 `VERSION_UNAVAILABLE`。

## 运行（进程内 SQLite + Fake，无外部依赖）

```powershell
uv run pytest integration-tests/scenarios/s09_authz_regression -q
```

预期：`11 passed, 1 skipped`（AUTH-12 占位跳过）。

## M2 待补（HTTP API 层）

AUTH-01 的 HTTP 401、AUTH-02 的伪造 body `role` 端到端、AUTH-03~09/11 走真实
知识库/上传/检索/引用路由的拦截断言——待 A/B/C 接口就绪后在本目录追加 `test_*_http.py`。