# s04 · URL 导入合规

> 主要域：B · 复核：B、D

## 目标

验证单 URL 导入的白名单、robots、SSRF、归档、去重与管理员确认留痕。

## 前置

- 样本：许可网页、robots 禁止路径、重定向到内网、环回地址。
- 本地 mock HTTP 服务可提供重定向链。

## 步骤

1. `POST K/url-imports` 提交白名单内 URL → `PENDING_CONFIRMATION`。
2. 提交白名单外 URL、robots 禁止路径。
3. 提交内网/环回地址，以及重定向到内网的 URL。
4. 重复提交同一规范化 URL。
5. `POST K/url-imports/{id}/confirmation`（仅 ADM），检查入队与留痕。

## 验收编号

| 编号 | 验收点 |
| --- | --- |
| S04-1 | 白名单外/robots 禁止 → `403 URL_POLICY_BLOCKED`，带 `reason_code` |
| S04-2 | 内网/环回/保留地址/重定向到内网 → 拒绝（逐跳复核） |
| S04-3 | 未确认不入队；非 ADM 确认 403 |
| S04-4 | 同规范化 URL 且内容未变 → `DEDUPED` 复用；变化走新版本；重导仍需确认 |
| S04-5 | 确认记录 `confirmed_by`、`confirmed_at`、`authorization_note` 与许可依据 |
| S04-6 | 归档记录标题、原始/最终 URL、抓取时间、`sha256` |

## 运行

```powershell
uv run pytest integration-tests/scenarios/s04_url_import_compliance
```
