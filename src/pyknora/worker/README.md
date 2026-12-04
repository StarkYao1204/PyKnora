# worker · 异步 Worker 入口

Worker 是独立的 Celery 进程，负责入库、删除清理、索引迁移与卡死巡检；
业务状态全部在 PostgreSQL，Redis 只做消息通道。

## 结构

- `__main__.py`：命令行入口（`python -m pyknora.worker`，支持 `--pool=solo` 等参数）。
- `app.py`：`discover_task_modules` / `collect_handlers`：扫描 `modules/<m>/tasks.py`，
  汇总各模块导出的 `TASK_HANDLERS`（键为 `job_type` 字符串），不维护中央登记文件。
- Celery 应用与任务定义在装配层：`app/celery_app.py`、`app/celery_tasks.py`；
  业务分发在 `app/jobs.py`（入库/清理经 ingestion 运行时，迁移经 migration 运行时）。

## 任务类型

- `INGEST_FILE`：上传入库。
- `CLEANUP_DOCUMENT` / `CLEANUP_KB`：删除后的分批回收。
- `MIGRATE_EMBEDDING`：换 Embedding 配置的重建。
- `sweep_stuck_jobs`：beat 定时巡检（重投卡死/丢消息任务）。

## 启动

```powershell
# 宿主机（Windows 用 solo 池）
uv run python -m pyknora.worker --pool=solo

# 容器内
docker compose -f docker/docker-compose.test.yml up -d
```
