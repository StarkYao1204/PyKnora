# 模块索引

每个域的 `MODULE.md` 是边界、端口、任务与测试命令的权威说明；本页只做索引。

| 域 | 模块清单 | 负责模块 | 场景 |
| --- | --- | --- | --- |
| A · 平台 | [platform/MODULE.md](../../src/pyknora/platform/MODULE.md) | M1 身份租户、M2 模型配置、M7 运行控制 | s01、s06、s07 |
| B · 入库 | [knowledge/MODULE.md](../../src/pyknora/knowledge/MODULE.md) | M3 知识资产、M4 入库、M8 迁移 | s02、s03、s04、s08 |
| C · 问答 | [rag/MODULE.md](../../src/pyknora/rag/MODULE.md) | M2 推理、M5 检索、M6 问答 | s05、s06 |
| D · 质量 | [quality/MODULE.md](../../src/pyknora/quality/MODULE.md) | M4 识别质量、M8 评测 | s03、s08 |

## 切片 README

| 域 | 切片 |
| --- | --- |
| A | [identity](../../src/pyknora/platform/identity/README.md)、[tenancy](../../src/pyknora/platform/tenancy/README.md)、[model_config](../../src/pyknora/platform/model_config/README.md)、[runtime_control](../../src/pyknora/platform/runtime_control/README.md)、[ops](../../src/pyknora/platform/ops/README.md) |
| B | [catalog](../../src/pyknora/knowledge/catalog/README.md)、[documents](../../src/pyknora/knowledge/documents/README.md)、[ingestion](../../src/pyknora/knowledge/ingestion/README.md)、[url_import](../../src/pyknora/knowledge/url_import/README.md)、[migration](../../src/pyknora/knowledge/migration/README.md) |
| C | [providers](../../src/pyknora/rag/providers/README.md)、[retrieval](../../src/pyknora/rag/retrieval/README.md)、[qa](../../src/pyknora/rag/qa/README.md)、[citations](../../src/pyknora/rag/citations/README.md) |
| D | [vision](../../src/pyknora/quality/vision/README.md)、[review](../../src/pyknora/quality/review/README.md)、[evaluation](../../src/pyknora/quality/evaluation/README.md) |

## 共享与装配

- [contracts](../../src/pyknora/contracts/README.md)
- [shared](../../src/pyknora/shared/README.md)
- [devtools](../../src/pyknora/devtools/README.md)

## 横切文档

- [架构总览](../architecture/overview.md)
- [模块映射](../architecture/module-map.md)
- [数据归属](../architecture/data-ownership.md)
- [REST 总表](../api/rest.md)、[SSE](../api/sse.md)、[错误码](../api/errors.md)
