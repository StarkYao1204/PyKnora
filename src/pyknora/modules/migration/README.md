# migration · M8 存量迁移（占位）

> 本目录是 **WeKnora 存量数据迁移**的占位，不在本轮 Bugfix 范围；
> 「换 Embedding 配置的索引迁移」是另一件事，已在 `modules/retrieval/migration.py` 实现。

## 规划范围（后续轮次）

- plan：只读源端清单与差异报告。
- apply：按映射键幂等导入（用户/角色映射、知识库、文档与版本）。
- verify：计数、哈希、角色与抽样问答核对。

当前目录不提供命令入口，也没有被应用装配引用。

## 测试

```powershell
uv run --frozen pytest src/pyknora/modules/migration
```
