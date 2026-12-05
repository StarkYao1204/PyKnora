# test-fixtures · 共享测试数据

只读、合成、带版本与校验清单的测试数据，供单元测试与 `pyknora.devtools` 的种子工具使用。全部为人工构造的样本，不含任何真实客户数据。

## 1. 目录

| 目录 | 内容 | 状态 |
| --- | --- | --- |
| `documents/` | TXT / MD 样本与边界样本，附 `manifest.json` 校验清单 | 已有数据 |
| `tenants/` | `tenants_v1.json`：双工作区、两角色的账号 / 成员关系种子 | 已有数据 |
| `eval/` | 评测集 | 预留，空 |
| `migration/` | 存量数据迁移样本 | 预留，空 |
| `web/` | 网页快照 | 预留，空 |

### documents/

| 文件 | 用途 |
| --- | --- |
| `reimbursement_policy_v1.txt` | 差旅报销制度 v1，正常入库样本 |
| `reimbursement_policy_v2.txt` | 同一制度 v2（部分数值不同），版本覆盖样本 |
| `tech_manual_v1.md` | 技术手册，Markdown 标题结构样本 |
| `empty.txt` | 0 字节，空文件边界 |
| `invalid_utf8.txt` | 非法 UTF-8 字节序列，编码错误边界 |
| `manifest.json` | 清单：每个样本的路径、类型、SHA-256、大小与预期结果 |

### tenants/

`tenants_v1.json`（数据集版本 `v2`）描述两个工作区，以及各自的管理员、普通用户和被停用成员；一个账号只属于一个工作区。由 `pyknora.devtools.seeds.tenants` 载入并校验这些不变量。

## 2. 谁在用

- `src/pyknora/modules/ingestion/tests/`：解析与切片测试读取 `documents/`。
- `src/pyknora/devtools/seeds/fixtures.py`：读取 `documents/` 并按清单校验哈希。
- `src/pyknora/devtools/seeds/tenants.py`：读取 `tenants/`。

载入种子数据：

```powershell
uv run python -m pyknora.devtools.seeds.tenants --mode memory              # 校验并载入内存 Fake
uv run python -m pyknora.devtools.seeds.tenants --mode api --base-url http://127.0.0.1:8000   # 经 REST API 写入
```

## 3. 约定

- `.gitattributes` 把 `test-fixtures/**` 标记为不做换行转换：清单里的 SHA-256 依赖原始字节，任何平台检出都必须保持一致。
- 修改或新增样本后同步更新 `manifest.json` 的哈希与大小。
- 只放合成数据；需要大体积边界（如超过上传上限）时用脚本在测试内生成，不提交大文件。
