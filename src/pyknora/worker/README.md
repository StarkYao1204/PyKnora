# worker · 异步 Worker 入口

Worker 是独立的 Celery 进程，负责入库、删除清理、索引迁移、全量重建与卡死巡检。业务状态全部在 PostgreSQL，Redis 只做消息通道。

## 结构

- `__main__.py`：命令行入口（`pyknora worker` 或 `python -m pyknora.worker`）。并发数取自配置 `WORKER_CONCURRENCY`，命令行的 `--concurrency` 可以覆盖；是否内置 beat 只取自配置 `WORKER_BEAT`（默认开启）。Windows 宿主机默认使用 solo 进程池。
- `app.py`：`discover_task_modules` / `collect_handlers`：扫描 `modules/<m>/tasks.py`，汇总各模块导出的 `TASK_HANDLERS`（键为 `job_type` 字符串），不维护中央登记文件。
- Celery 应用与任务定义在装配层：`app/celery_app.py`、`app/celery_tasks.py`；任务按类型分发在 `app/jobs.py`。

每个任务执行时构建一次装配容器、结束即释放连接；任务体是异步的，每次执行用新的事件循环。

## 任务类型

| 任务 | 说明 |
| --- | --- |
| `INGEST_FILE` | 上传入库：解析 → 切片 → 嵌入 → 写索引 → 发布 |
| `CLEANUP_DOCUMENT` / `CLEANUP_KB` | 删除后的分批回收 |
| `MIGRATE_EMBEDDING` | 换 Embedding 配置：把生效切片重新嵌入到候选代次 |
| `REBUILD_INDEX` | 切片参数变化后的全量重建 |
| `sweep_stuck_jobs` | beat 定时巡检：重投卡死或丢失消息的任务，重试耗尽的判失败 |

所有任务都带执行时限（`JOB_TIME_LIMIT_SECONDS`）：进程内超时先触发，把任务登记为 `TIMEOUT`；Celery 的软 / 硬超时只作最后兜底。

## 启动

```powershell
# 宿主机（Windows 自动使用 solo 池）
uv run pyknora worker
uv run pyknora worker --concurrency 4

# 关闭内置巡检：只能用配置，Celery 的 worker 命令没有对应的命令行开关
$env:WORKER_BEAT="false"; uv run pyknora worker        # 等价：scripts\dev-worker.ps1 -NoBeat

# 容器内
docker compose -f docker/docker-compose.yml up -d      # 或局域网形态 docker-compose.lan.yml
```

API 进程只把 Celery 当客户端用（`send_task` 投递），不注册也不执行任务；API 与 Worker 必须使用同一份配置里的 broker 地址。
