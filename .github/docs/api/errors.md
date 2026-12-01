# 错误码与可重试性

> **唯一依据：** `01-统一接口契约.md` §1.1。定义位置：`contracts/errors.py`。
> 错误包络：`{"error": {"code", "message", "retryable", "details"?}, "request_id": "<uuid>"}`。
> `code` 用于分支，`message` 用于展示；`details` 只允许各错误约定的字段；审计只保留脱敏摘要。

## 1. 错误码总表

| HTTP | 错误码 | 使用场景与公开细节 |
| --- | --- | --- |
| 400/422 | `INVALID_REQUEST`、`INVALID_CURSOR`、`URL_INVALID` | 格式、游标、无效 URL；422 可返回 `field_errors[{field, message}]` |
| 401 | `SESSION_REQUIRED`、`INVALID_CREDENTIALS` | 会话缺失/过期；登录失败 |
| 403 | `FORBIDDEN`、`CSRF_INVALID`、`URL_POLICY_BLOCKED` | 权限（含跨租户统一文案）、CSRF、来源或出站策略；URL 可用 `reason_code` |
| 404/410 | `NOT_FOUND`、`VERSION_UNAVAILABLE` | 同授权范围缺失；已知引用指向失效版本（先判权再 410） |
| 409 | `KB_NAME_CONFLICT`、`CONFIRMATION_REQUIRED`、`CONFIRMATION_STALE`、`INVALID_STATE`、`IDEMPOTENCY_CONFLICT`、`STREAM_ALREADY_EXISTS`、`MODEL_PROBE_REQUIRED`、`MODEL_MIGRATION_REQUIRED` | 需要确认时返回 `confirmation_token`、`expires_at`；重复流只对原提交者返回 `run_id` |
| 413/415 | `FILE_TOO_LARGE`、`UNSUPPORTED_FILE_TYPE` | 超过 30,000,000 字节；不支持或不匹配的文件内容 |
| 429/502/503/504 | `RATE_LIMITED`、`UPSTREAM_BAD_RESPONSE`、`UPSTREAM_UNAVAILABLE`、`UPSTREAM_TIMEOUT` | 依 `retryable` 重试；可给 `retry_after_ms`；上游原始错误不进入响应 |

## 2. 可重试性

| 类别 | `retryable` | 说明 |
| --- | --- | --- |
| 参数/权限/CSRF/状态冲突/确认失效 | `false` | 需修正请求或重新确认 |
| `RATE_LIMITED`、`UPSTREAM_UNAVAILABLE`、`UPSTREAM_TIMEOUT` | `true` | 按预算有界重试 |
| `UPSTREAM_BAD_RESPONSE` | 视情况 | 协议异常，有限重试后终止 |
| `SESSION_REQUIRED` | `false` | 需重新登录 |
| `VERSION_UNAVAILABLE` | `false` | 引用已失效，不可恢复 |

## 3. 异步任务的失败

异步审核/入库失败通常不体现在 HTTP 错误码，而在任务详情的 `failure: FailureView` 中；任务详情接口仍返回 200。

`FailureView = {code, message, retryable, details?, page_no?}`；常见原因码：

`OCR_CALL_FAILED`、`OCR_LOW_VALUE`、`BLANK_CONFIRMED`、`TEXT_UNREADABLE`、`SOURCE_MISMATCH`、`UNSUPPORTED_ADDITION`、`REVIEW_REJECTED`、`VISION_CALL_FAILED`、`BUDGET_EXCEEDED`、`EGRESS_DENIED`。

## 4. 约定

- `code` 稳定，前端按它分支；`message` 可本地化。
- `details` 不含正文、密钥、Cookie、完整模型请求体；审计使用字段白名单 + 二次脱敏。
- 跨租户资源统一 `403 FORBIDDEN`，文案不泄露资源详情；同租户缺失 `404`。
- 新增错误码需在 `contracts/errors.py` 登记并更新本文件。
