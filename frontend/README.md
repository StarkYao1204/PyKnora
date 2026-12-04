# PyKnora 前端（Vue 3 + Vite）

对接 `src/pyknora` 后端的 REST / SSE 接口，提供问答、知识库、模型配置、检索运维、成员审核与审计页面。
按登录角色显示不同入口：普通用户只有问答、知识库与个人中心；管理员额外拥有成员、模型、检索与审计。

## 本地开发

```powershell
cd frontend
npm install
npm run dev
```

- 开发地址：`http://localhost:5173`（已配置 `host: 0.0.0.0`，局域网可访问）。
- `/api` 代理默认指向 `http://127.0.0.1:80`（局域网 nginx）；若后端直接跑在 8000：
  `$env:VITE_PROXY_TARGET="http://127.0.0.1:8000"; npm run dev`。
- 登录使用后端已有账号；局域网演示默认管理员 `lan_admin`（口令见 `scripts/lan-smoke.ps1`）。

## 构建并接入局域网 nginx

```powershell
cd frontend
npm run build
docker compose -f docker/docker-compose.lan.yml up -d nginx
```

`docker/docker-compose.lan.yml` 会把 `frontend/dist` 只读挂载到 nginx 的 `/usr/share/nginx/html`，
访问 `http://<局域网IP>/` 即为前端；`/api/v1`、`/docs` 仍由 nginx 反代到 API。

## 页面与接口

| 页面 | 主要接口 |
| --- | --- |
| 登录 / 注册 / 开通管理员 | `/auth/csrf`、`/auth/login`、`/auth/register`、`/auth/register-admin` |
| 可信问答（SSE + 引用原文） | `/qa/ask`、`/qa/conversations/*`、`/qa/runs/*/cancel`、`/retrieval/excerpts` |
| 知识库与文档 | `/knowledge-bases*`、`/documents/upload`、`/ingestion-jobs/*`、`/retrieval/search` |
| 模型配置（管理员） | `/model-configs/*`（新建、探测、启用、切换） |
| 检索与索引（管理员） | `/retrieval/settings`、`/generations/*`、`/embedding-migrations*` |
| 成员与审核（管理员） | `/members*`、`/registrations/*` |
| 运行审计（管理员） | `/audit-events`、`/runs/{id}` |
| 个人中心 | `/auth/me`、`/auth/change-password`、`/auth/logout` |

## 说明

- 会话使用 HttpOnly Cookie；变更请求自动带 `X-CSRF-Token`，遇到 `CSRF_INVALID` 会自动刷新一次并重试。
- SSE 用 `fetch` + `ReadableStream` 解析（`EventSource` 不支持 POST）；增量文本按 `requestAnimationFrame` 合并刷新。
- 对话历史保存在浏览器 `localStorage`（按用户 + 工作区分组）；后端提供按会话读取消息的接口。
- OCR 使用后端本地 RapidOCR；多模态通过模型配置中的 `VISION` 槽位接入。
