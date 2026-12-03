"""校验 .env 模式下 Rerank 运行凭据的回退顺序。"""

from unittest import TestCase
from uuid import uuid4

from pyknora.contracts.enums import ModelType
from pyknora.modules.models.adapters.model_config import ModelConfigAdapter
from pyknora.settings import Settings

RERANK_ENV = {
    "rerank_provider": "dashscope",
    "rerank_model": "qwen3-rerank",
    "rerank_base_url": "https://x/compatible-api/v1",
}


def adapter(**kwargs) -> ModelConfigAdapter:
    return ModelConfigAdapter(None, b"", settings=Settings(_env_file=None, **kwargs))


class RerankKeyFallbackTests(TestCase):
    def runtime_key(self, **kwargs) -> str:
        adapter_ = adapter(**RERANK_ENV, **kwargs)
        runtime = adapter_._from_env(uuid4(), ModelType.RERANK)
        self.assertIsNotNone(runtime)
        return runtime.api_key.get_secret_value()

    def test_prefers_dedicated_rerank_key(self):
        self.assertEqual(
            self.runtime_key(rerank_api_key="sk-r", embedding_api_key="sk-e"),
            "sk-r",
        )

    def test_falls_back_to_embedding_key(self):
        self.assertEqual(self.runtime_key(embedding_api_key="sk-e"), "sk-e")

    def test_falls_back_to_dashscope_key(self):
        self.assertEqual(self.runtime_key(dashscope_api_key="sk-d"), "sk-d")

    def test_placeholder_when_nothing_configured(self):
        self.assertEqual(self.runtime_key(), "env-placeholder")

    def test_missing_rerank_configuration_returns_none(self):
        self.assertIsNone(adapter()._from_env(uuid4(), ModelType.RERANK))
