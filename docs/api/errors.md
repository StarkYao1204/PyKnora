# 错误码与可重试性

> 定义位置：`contracts/errors.py`。REST 返回 `ApiError`，SSE 在 `error` 事件中返回相同 `code`。
> `retryable` 表示客户端/Worker 是否应自动重试；不代表"多试一定成功"。

## 1. 通用

| code | HTTP | retryable | 说明 |
| --- | --- | --- | --- |
| `bad_request` | 400 | 否 | 参数不合法 |
| `unauthorized` | 401 | 否 | 未登录或会话失效 |
| `forbidden` | 403 | 否 | 无权限；**直接读取异工作区资源按 AC-01.3 返回 403**，文案不泄露资源详情 |
| `csrf_invalid` | 403 | 否 | CSRF 缺失或错误 |
| `not_found` | 404 | 否 | 本租户内不存在 |
| `conflict` | 409 | 否 | 状态冲突 |
| `payload_too_large` | 413 | 否 | 超过 30MB |
| `unsupported_media_type` | 415 | 否 | 格式不支持 |
| `rate_limited` | 429 | 是 | 触发限流 |
| `internal_error` | 500 | 是（有限） | 未预期错误 |
| `dependency_unavailable` | 503 | 是 | 依赖暂不可用 |

## 2. 业务

| code | HTTP | retryable | 说明 |
| --- | --- | --- | --- |
| `auth_failed` | 401 | 否 | 登录失败（不区分原因） |
| `kb_name_conflict` | 409 | 否 | 同租户知识库重名 |
| `document_duplicate` | 409 | 否 | 同内容重复上传 |
| `document_state_invalid` | 409 | 否 | 状态不允许该操作 |
| `ingest_failed` | 422 | 视原因 | 入库失败，详情见 `details.reason` |
| `url_not_allowed` | 403 | 否 | 白名单/robots/许可拒绝 |
| `url_ssrf_blocked` | 400 | 否 | 内网/环回/保留地址或重定向拦截 |
| `url_duplicate` | 409 | 否 | 已存在同规范化 URL 记录 |
| `citation_gone` | 410 | 否 | 引用资源已删除/覆盖/失效 |
| `model_probe_failed` | 422 | 视原因 | 探测失败（超时/鉴权/维度/评分） |
| `model_config_not_probed` | 409 | 否 | 未探测不可启用 |
| `run_limit_exceeded` | 429 | 否 | 超限额（步数/Token/时长） |
| `run_already_terminal` | 409 | 否 | 运行已终结（幂等返回当前终态） |
| `run_timeout` | 504 | 否 | 运行超时，终态 `TIMEOUT` |

## 3. 结构

```json
{
  "code": "ingest_failed",
  "message": "文档解析失败",
  "retryable": true,
  "details": {"reason": "parse_error", "attempt": 2, "page": 7, "run_id": "..."},
  "request_id": "..."
}
```

## 4. 约定

- `code` 稳定，前端按它分支；`message` 可本地化。
- `details` 不含正文、密钥、Cookie、完整模型请求体。
- 异工作区直读返回 `forbidden`（403）；本租户内不存在返回 `not_found`（404），两者文案均不泄露资源详情。
- 审计采用字段白名单并对错误摘要二次脱敏。
- 新增错误码需在 `contracts/errors.py` 登记并更新本文件。
