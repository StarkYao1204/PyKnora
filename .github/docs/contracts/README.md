# 契约文档（仓库内副本）

> 契约版本 `p0.1`。本目录是团队资料《01-统一接口契约》《02-统一数据与字段规范》的仓库内副本，便于 clone 后直接查阅。
> **权威顺序：** 本目录的 01/02 > `docs/api/*` 摘要 > `src/pyknora/contracts/README.md` 实现索引。
> **变更流程：** 先改 01/02（本目录与团队资料同步），再改 `contracts/` 实现、Fake、样例与 `docs/api/*`。

| 文件 | 内容 |
| --- | --- |
| [01-统一接口契约.md](01-统一接口契约.md) | HTTP 路径、错误码、SSE 事件、模块端口、Worker/迁移/评测入口 |
| [02-统一数据与字段规范.md](02-统一数据与字段规范.md) | 字段、枚举、状态、表结构与任务载荷 |

## 相关

- [contracts/README.md](../../src/pyknora/contracts/README.md) —— DTO、枚举、端口的实现索引
- [docs/api/rest.md](../api/rest.md) —— REST 路径与权限摘要
- [docs/api/sse.md](../api/sse.md) —— SSE 事件与取消语义
- [docs/api/errors.md](../api/errors.md) —— 错误码与可重试性

## 编号约定

- 成员 D 的任务号写作 `D-01`～`D-07`。
- PRD 决策编号写作 `PRD-D01`～`PRD-D16`，避免与任务号混淆。
