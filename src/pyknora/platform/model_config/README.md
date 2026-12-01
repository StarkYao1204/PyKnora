# model_config · 模型配置、探测与启用

> 所属：A 域 platform · 负责人 A

## 1. 职责

- 三类模型配置的版本化管理：聊天（LangChain / DeepSeek）、Embedding、Rerank。
- API Key 按**工作区 + 模型用途**独立加密落库与掩码展示，只向对应适配器解密。
- 真实探测：经 `ModelProviderPort`（C）验证；Embedding 校验维度，Rerank 校验候选标识与评分，聊天覆盖真实流式响应。
- 启用规则：探测通过且指纹匹配当前版本才可启用；失败配置禁止启用为默认模型。
- 已有数据时，新 Embedding 配置可测试并保存为**待启用**，由运维完成受控数据迁移后切换。

**不做：** 模型调用本身（C）、检索（C）。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/model-configs?model_type=chat|embedding|rerank` | 列表（密钥掩码） |
| `POST` | `/model-configs` | 创建新版本（写入密文） |
| `GET` | `/model-configs/{id}` | 详情（掩码） |
| `POST` | `/model-configs/{id}/probe` | 真实探测，返回结果与指纹 |
| `POST` | `/model-configs/{id}/activate` | 启用（校验探测与指纹） |

约定：

- 按 `(workspace_id, model_type)` 独立生效；每类保留版本、加密凭据与探测结果。
- 响应中 `api_key` 只返回 `sk-****abcd` 掩码；`GET` 永不返回密文。
- 修改配置 = 新建版本，不原地改密文。
- 探测超时/鉴权/限流/维度/评分异常返回稳定错误码，且不落密钥。

## 3. 依赖

- 表：`workspace_model_configs`。
- 共享：`shared/security/envelope.py`（AES-GCM + `key_version`，主密钥只读挂载）。
- 契约：`contracts/model_config.py`（`ModelConfig`、`ProbeResult`、`ModelRuntime`）。
- 端口：`ModelProviderPort`（C）用于探测。

## 4. 技术栈

- FastAPI + SQLAlchemy 2.x async；Pydantic v2 校验。
- 信封加密：`cryptography` AES-GCM；密文列带 `key_version`。
- 探测：调用 `ModelProviderPort`，带超时与预算；指纹 = 关键字段 + Endpoint + 维度/模型标识。
- 测试：pytest + Fake `ModelProviderPort`（成功/超时/鉴权失败/维度不符/评分越界）。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/platform/model_config/tests
```

- `test_config_versions.py`：版本创建、掩码、密文列不可明文读出、主密钥版本轮换后旧文可解。
- `test_probe_activation.py`：探测失败不可启用、指纹不匹配拦截、按 `(workspace, model_type)` 唯一启用、双租户隔离、维度与评分校验。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D08 | 配置版本与密文存储、掩码 |
| D09 | 三类探测接入与指纹 |
| D10 | 启用规则与唯一性约束；Embedding 待启用切换流程 |
| D12+ | s07 双租户探测隔离 |

## 7. 验收标准

- s07 通过：双租户各自探测互不干扰，配置不可交叉访问。
- 数据库、日志、API 响应均无法获得明文密钥。
- 未探测或探测失败的配置无法启用；启用后修改必须生成新版本。
- 新 Embedding 配置在受控迁移完成前不得替换线上向量口径。
- 探测超时有上限，失败不阻塞其他请求。
