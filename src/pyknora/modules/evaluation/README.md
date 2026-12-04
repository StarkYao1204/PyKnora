# evaluation · M8 离线评测（占位）

> 本轮按计划只交付**结构、入口与 501 响应**，不计算任何指标；这是有意为之，不是待开工。

## 内容

- `schemas.py`：评测集（用例、期望行为、事实、金标文档）与运行报告结构。
- `loader.py`：读取并校验 JSON 评测集。
- `runner.py`：占位运行入口，状态固定 `NOT_IMPLEMENTED`，不调用模型、不访问数据库。
- `api.py`：管理员触发 `POST /workspaces/{w}/evaluation/runs`，固定返回 501。
- `__main__.py`：命令行只做结构与校验。

真实指标（Recall@K、引用准确率、拒答准确率、首 Token 延迟等）属于后续评测轮。

## 测试

```powershell
uv run --frozen pytest src/pyknora/modules/evaluation
```
