# evaluation · 离线评测（占位）

目前只提供数据结构、加载与校验入口，不计算任何指标；HTTP 接口固定返回 501。

## 内容

| 文件 | 说明 |
| --- | --- |
| `schemas.py` | 评测集（用例、期望行为 `answer / deny / abstain`、期望事实、金标文档）与运行报告的结构；用例 ID 必须唯一 |
| `loader.py` | 读取并校验 JSON 评测集，文件不存在或不合法时给出可直接展示的原因 |
| `runner.py` | 占位运行入口，状态固定为 `NOT_IMPLEMENTED`，不调用模型、不访问数据库 |
| `api.py` | `POST /workspaces/{w}/evaluation/runs`（管理员），固定返回 501 |
| `__main__.py` | 命令行：校验评测集文件并打印题量分布 |

```powershell
uv run python -m pyknora.modules.evaluation --set eval/rag_eval_set.json
```

## 测试

```powershell
uv run pytest src/pyknora/modules/evaluation
```
