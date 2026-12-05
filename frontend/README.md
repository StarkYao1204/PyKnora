# PyKnora 前端（Vue 3 + Vite）

调用后端 `/api/v1` 的 REST / SSE 接口，提供问答、知识库、模型配置、检索运维、成员审核与审计页面。按登录角色显示不同入口：普通用户只有问答、知识库与个人中心；管理员额外拥有成员与审核、模型配置、检索与索引、运行审计。

## 本地开发

```powershell
cd frontend
npm install
npm run dev
```

- 开发地址：`http://localhost:5173`（监听 `0.0.0.0`，局域网可访问）。
- `/api` 代理到后端，目标由 `VITE_PROXY_TARGET` 环境变量指定（见 `vite.config.ts`），后端直跑在别的端口时覆盖它：

  ```powershell
  $env:VITE_PROXY_TARGET="http://127.0.0.1:8000"; npm run dev
  ```

- 登录使用后端已有账号；局域网演示的默认管理员是 `lan_admin`（口令见 `scripts/lan-smoke.ps1`）。

## 构建与部署

```powershell
cd frontend
npm run build      # 产物在 dist/
```

两份部署形态都把 `frontend/dist` 只读挂载到 nginx，访问 `http://<主机>/` 即为前端页面：

- 局域网（HTTP）：`docker/docker-compose.lan.yml`，用 `scripts/lan-up.ps1` 启动。
- HTTPS：`docker/docker-compose.yml`。

带 hash 的构建资产长缓存，`index.html` 不缓存，改版后刷新即为新页面。接口文档 `/docs` 仅在局域网形态下由 nginx 反代。

## 页面

| 路由 | 页面 | 权限 |
| --- | --- | --- |
| `/login` | 登录、自助注册、凭验证码开通管理员 | 公开 |
| `/chat` | 可信问答：选知识库、流式回答、引用核验原文、会话历史 | 登录 |
| `/knowledge` | 知识库与文档：上传、版本、删除、检索调试 | 登录 |
| `/profile` | 个人中心：改口令、退出 | 登录 |
| `/members` | 成员与审核：建号、改角色、启停、重置口令、注册审核 | 管理员 |
| `/models` | 模型配置：新建、探测、启用、切换 | 管理员 |
| `/retrieval` | 检索与索引：检索参数、索引代次、Embedding 迁移、全量重建 | 管理员 |
| `/audit` | 运行审计：审计事件查询、运行记录查询 | 管理员 |

## 结构

```text
src/
├── main.ts / App.vue      入口与全局提示（toast）
├── router.ts              路由与登录 / 管理员守卫
├── api/http.ts            fetch 封装：CSRF 头、错误包络解析、文件上传、SSE 解析
├── api/index.ts           按页面分组的接口调用
├── stores/                auth（登录态与工作区）、chat（会话列表）、toast
├── components/            AppLayout（侧边栏与会话列表）、UploadModal、Modal、Icon
└── views/                 各页面
```

## 行为要点

- **会话与 CSRF**：使用 HttpOnly Cookie；变更请求自动带 `X-CSRF-Token`，遇到 `CSRF_INVALID` 会重新取一次令牌并重试一次。会话列表与消息都保存在服务端，浏览器只在 `localStorage` 里记住上次选择的工作区。
- **流式问答**：用 `fetch` + `ReadableStream` 解析 SSE（`EventSource` 不支持 POST）；增量文本按 `requestAnimationFrame` 合并刷新。上一条回答还在生成时不允许再发第二条，可用「停止生成」取消。
- **引用**：点击回答里的 `[n]` 打开原文抽屉，带 `quote_hash` 调用 `/retrieval/excerpts` 复核；内容已变化或无权访问时给出提示。
- **上传**：上传后轮询任务状态；成功时如果任务带有提示（例如 PDF 有若干页没有可提取的文字）会显示出来；重复上传会展示服务端返回的说明。
- **个人知识库**：普通用户进入知识库页或发起问答时自动确保自己的个人库存在。
- **检索与索引**：迁移到 `READY` 只是重建完成，页面上要点「校验并激活」才生效；全量重建完成后自动切换。
- **模型配置**：Embedding 不能直接启用，走「重建并切换」；Chat 模型可由管理员切换为工作区默认。
- OCR 使用后端本地 RapidOCR，不需要在前端配置；多模态通过 `VISION` 类型的模型配置接入。
