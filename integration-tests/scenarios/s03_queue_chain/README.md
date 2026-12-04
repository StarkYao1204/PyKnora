# s03 · 真实队列链路（PG + Redis + Celery Worker）

验证「API 只投递、Worker 在另一个进程里执行」这条真实链路。默认跳过，需要同时打开两个门控变量：

```powershell
docker compose -f docker/docker-compose.test.yml up -d      # pgvector + redis
$env:PYKNORA_PG_INTEGRATION="1"
$env:PYKNORA_CELERY_INTEGRATION="1"
$env:PYKNORA_TEST_DATABASE_URL="postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora_test"
$env:PYKNORA_TEST_REDIS_URL="redis://localhost:6379/1"       # 与开发用的 0 号库分开
uv run --frozen pytest integration-tests/scenarios/s03_queue_chain -v
```

| 用例 | 验证 |
| --- | --- |
| `test_upload_is_handled_by_background_worker` | 上传立即返回 201；独立 Worker 进程把任务跑完；内容可检索；同内容重传返回 200 + SKIPPED |
| `test_concurrent_uploads_are_all_accepted_immediately` | 三个上传同时到达：都立即拿到 201、互不阻塞，最终都成功 |
| `test_upload_returns_503_when_broker_is_down` | broker 不可用时上传返回 503（可重试，2 秒内），任务置为 FAILED |
| `test_transient_failure_is_retried_by_worker_and_succeeds` | 模型网关第一笔 503：Worker 判为瞬时错误，任务带着新尝试号回到队列，Celery 退避后重投，第二次成功 |

Worker 以子进程方式启动（Windows 用 solo 进程池），等待它向 broker 注册后才开始断言；测试结束会终止该进程。
除最后一个用例外模型都走进程内的离线替身；最后一个用例在测试内起一个 OpenAI 兼容的网关替身
（第一笔真实嵌入请求返回 503），并把退避起始时间调到 3 秒，整个用例约 30 秒。
