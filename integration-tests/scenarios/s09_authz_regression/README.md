# s09 · 越权回归（AUTH-01～12）

对照两角色 + 文档归属的权限模型做越权回归，两层各测一遍：

- `test_authz_regression.py`：权限判定层与检索 / 引用的 Fake 层，直接调用端口实现。
- `test_authz_http.py`：真实装配的应用（路由、Cookie 会话、CSRF、鉴权、知识库、文档、上传、检索、引用），数据存临时 SQLite。检索用例用固定的召回候选替换向量召回，其余（权限检查、候选过滤、原文读取）都是真实代码；上传用例把队列换成只记录不执行的替身，只验证「谁能上传、任务记在谁名下」。

无外部依赖。

## 用例

| 编号 | 验证 |
| --- | --- |
| AUTH-01 | 未登录返回 401 |
| AUTH-02 | 请求体里夹带角色字段无法变更权限（多余字段 422），角色由服务端推导 |
| AUTH-03～04 | 别的工作区对本账号不可达：列表、详情、成员一律 403 |
| AUTH-05 | 改库仅管理员：本工作区与他人工作区的库都返回 403 |
| AUTH-06 | 检索范围 = 授权的库 ∩ 本人的生效文档；他人的切片不进入候选；一批里混入外工作区的库整批 403，混入不存在的库才是 404 |
| AUTH-07 | 引用：跨工作区 403；同工作区但不是本人的库 404 |
| AUTH-08 | 普通用户可以上传；往他人的库上传 403，往不存在的库上传 404 |
| AUTH-09 | 建库、删库、成员管理仅管理员 |
| AUTH-10 | 停用成员后，同一个会话的检索与引用请求立即 403 |
| AUTH-11 | 删除文档后旧引用读取原文返回 410 `VERSION_UNAVAILABLE`，文档本身按不存在处理（404） |
| AUTH-12 | 回滚到旧代次不恢复已删除的文档，也不恢复已停用成员的权限；回滚仅管理员可做 |

补充用例：

| 用例 | 验证 |
| --- | --- |
| `test_forged_admin_role_in_context_is_ignored` | 上下文里伪造的管理员角色被忽略 |
| `test_last_admin_cannot_be_removed` / `test_admin_can_hand_over_the_role` | 最后一位管理员的保护与角色交接 |
| `test_chat_model_is_switched_by_admins_only` | 普通用户能看 Chat 模型可选项，但切换、读取配置版本、修改检索参数都被拒 |
| `test_upload_new_version_http_and_history_dedupe` | 显式 `document_id` 上传新版本；他人文档 404；管理员代传时归属不变；重传历史版本幂等跳过、不再入队 |
| `test_queue_failure_marks_version_failed` | 投递失败返回 503，任务与版本置为失败，原生效版本保持不变 |

## 运行

```powershell
uv run pytest integration-tests/scenarios/s09_authz_regression -q
```
