# s10 · 切片参数变化后的全量重建

索引期参数（切片大小、重叠、字符预算、Embedding 配置）变化后，按新参数重新解析、切片、嵌入全部生效文档，并切换到新的索引代次。走真实的 HTTP 路由、装配容器与任务控制，队列为 inline（投递即在进程内执行），Embedding 用进程内的离线替身。需要真实 PostgreSQL。

## test_rebuild.py

| 编号 | 验证 |
| --- | --- |
| S10-01 | 重建任务能被领取并执行完，计划到 `READY` |
| S10-02 | 候选代次自动激活，旧代次退役；指纹记录新的切片参数与 Embedding 配置 |
| S10-03 | 确实按新参数重切片（片数变化、单片不超预算） |
| S10-04 | Embedding 配置同事务切换；旧文档在新配置下照常检索 |
| S10-05 | 重建之后的新上传落在新代次 |
| S10-06 | 参数未变化时不重复重建（409） |
| S10-07 | 任务已结束却仍挂在 `RUNNING` 的孤儿计划会被关掉，再次发起得到新计划 |
| S10-08 | 重建任务不走通用的任务重试入口（409） |

## test_job_timeout.py

任务时限的兜底：流水线没来得及登记就被取消时，把仍是「运行中」的任务、尝试与版本收敛为超时失败；流水线已经登记过时一行都不改。

## 运行

```powershell
docker compose -f docker/docker-compose.test.yml up -d
$env:DATABASE_URL="postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora_test"
uv run alembic upgrade head
$env:PYKNORA_PG_INTEGRATION="1"
$env:PYKNORA_TEST_DATABASE_URL="postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora_test"
uv run pytest integration-tests/scenarios/s10_index_rebuild -v
```
