# worker · 异步 Worker 入口

ingestion（M4）开工时在这里创建 `app.py`（Procrastinate 应用）与任务注册。
约定与 API 侧相同：各模块在 `modules/<m>/tasks.py` 里定义任务，Worker 入口
自动发现并注册，不维护中央登记文件。

当前该目录为空：入库与清理任务属于 ingestion 模块，尚未开工。
