# ADR-0005：异步任务改用 Celery + Redis

## 状态

已接受（2026-12-03 主人拍板 Q1 A；S1 落地）

## 背景

基线用 Procrastinate（PostgreSQL 队列）承载后台任务，代码就绪但生产未接线：
缺少独立 Worker 进程、重试与卡死巡检不完整。局域网演示需要「上传后立即返回、
后台可靠处理、宕机可恢复」。

## 决策

- 消息通道用 **Celery + Redis**；Redis 只做 broker，不持久化业务状态。
- 业务状态（任务、尝试、版本、索引）全部在 PostgreSQL；Celery 不使用结果后端。
- 任务领取与终态用条件更新（`job_id + expected_attempt_no`），重复投递幂等；
  瞬时错误退避重试（最多 `JOB_MAX_ATTEMPTS`），确定性错误直接终态失败。
- Worker 内置 beat 每 `JOB_SWEEP_INTERVAL_SECONDS` 巡检：
  RUNNING 无心跳判卡死/重排，QUEUED 无消息补投。
- 队列模式显式配置 `INGEST_QUEUE=celery|inline`：生产/演示用 celery，测试与本地开发
  可用 inline（投递即在进程内执行），不再静默兜底。
- 队列统一承载入库（`INGEST_FILE`）、删除清理（`CLEANUP_*`）与索引迁移
  （`MIGRATE_EMBEDDING`）。

## 备选方案

| 方案 | 优点 | 缺点 | 结论 |
| --- | --- | --- | --- |
| Procrastinate（PG 队列） | 少一个组件 | 生产未接线、运维与重试能力弱 | 否决 |
| Celery + Redis | 成熟、独立 Worker、beat | 多一个中间件 | 采纳 |
| 进程内同步执行 | 简单 | 上传阻塞、Worker 无隔离 | 仅测试/开发 |

## 影响

- 部署多一个 Redis 容器；Worker 镜像与命令独立。
- 任务正确性不依赖 Redis 持久化：Redis 丢消息由巡检补投。
- 取消仍是 API 进程内信号（API 固定单进程），与队列无关。

## 复核

S1 验收：上传 201、Worker 处理、轮询、检索、broker 宕机 503；S5/S6 复用同一通道。
