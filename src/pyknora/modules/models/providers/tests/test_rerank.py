"""校验 Rerank 适配的端点拼接、返回解析与未配置判定。"""

from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from pydantic import SecretStr

from pyknora.contracts.errors import DomainError
from pyknora.modules.models.providers.rerank import (
    RerankProvider,
    _parse_scores,
    _rerank_url,
)

DASHSCOPE_BASE = "https://x.cn-beijing.maas.aliyuncs.com/compatible-api/v1"


class RerankUrlTests(TestCase):
    def test_dashscope_appends_plural_path(self):
        self.assertEqual(_rerank_url(DASHSCOPE_BASE, "/reranks"), f"{DASHSCOPE_BASE}/reranks")

    def test_vllm_appends_singular_path(self):
        self.assertEqual(
            _rerank_url("http://localhost:8000/v1", "/rerank"),
            "http://localhost:8000/v1/rerank",
        )

    def test_complete_path_is_kept(self):
        for url in ("https://api.jina.ai/v1/rerank", f"{DASHSCOPE_BASE}/reranks"):
            with self.subTest(url=url):
                self.assertEqual(_rerank_url(f"{url}/", "/reranks"), url)

    def test_native_dashscope_endpoint_is_rejected(self):
        endpoint = "https://x/api/v1/services/rerank/text-rerank/text-rerank"
        with self.assertRaisesRegex(ValueError, "原生"):
            _rerank_url(endpoint, "/reranks")

    def test_placeholder_endpoint_is_rejected(self):
        for endpoint in ("", "env://rerank"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                _rerank_url(endpoint, "/rerank")


class ParseScoreTests(TestCase):
    def test_accepts_standard_and_wrapped_payloads(self):
        self.assertEqual(
            _parse_scores({"results": [{"index": 0, "relevance_score": 0.9}]}, 1), [0.9]
        )
        self.assertEqual(
            _parse_scores({"data": [{"index": 0, "score": 0.7}]}, 1), [0.7]
        )
        self.assertEqual(
            _parse_scores({"output": {"results": [{"index": 1, "relevance_score": 0.3}]}}, 2),
            [0.0, 0.3],
        )
        self.assertEqual(_parse_scores([{"index": 0, "score": 0.5}], 1), [0.5])

    def test_missing_indices_are_filled_with_zero(self):
        payload = {"results": [{"index": 2, "relevance_score": 0.4}]}
        self.assertEqual(_parse_scores(payload, 3), [0.0, 0.0, 0.4])

    def test_unknown_shape_is_rejected(self):
        with self.assertRaises(ValueError):
            _parse_scores({"oops": 1}, 1)


class RerankProviderTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.workspace_id = uuid4()
        self.runtime = SimpleNamespace(
            workspace_id=self.workspace_id,
            model_type="RERANK",
            provider="mock",
            endpoint="env://rerank",
            model_name="qwen3-rerank",
            api_key=None,
            timeout_ms=3_000,
        )

    async def test_mock_scores_are_bounded_and_follow_overlap(self):
        provider = RerankProvider(AsyncMock(return_value=self.runtime))
        scores = await provider(self.workspace_id, "差旅 住宿", ["差旅住宿标准", "服务器运维"])

        self.assertEqual(len(scores), 2)
        self.assertTrue(all(0.0 <= score <= 1.0 for score in scores))
        self.assertGreater(scores[0], scores[1])

    async def test_missing_configuration_returns_none(self):
        provider = RerankProvider(
            AsyncMock(side_effect=DomainError("NOT_FOUND", "该工作区暂无生效的模型配置"))
        )
        self.assertIsNone(await provider(self.workspace_id, "差旅", ["文本"]))

    async def test_dashscope_without_base_url_is_treated_as_unconfigured(self):
        self.runtime.provider = "dashscope"
        provider = RerankProvider(AsyncMock(return_value=self.runtime))

        self.assertIsNone(await provider(self.workspace_id, "差旅", ["文本"]))

    async def test_dashscope_posts_to_compatible_reranks(self):
        self.runtime.provider = "dashscope"
        self.runtime.endpoint = DASHSCOPE_BASE
        self.runtime.api_key = SecretStr("sk-test")
        captured: dict[str, object] = {}

        class FakeResponse:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict[str, object]:
                return {"results": [{"index": 0, "relevance_score": 0.8}]}

        class FakeClient:
            def __init__(self, timeout: float | None = None) -> None:
                captured["timeout"] = timeout

            async def __aenter__(self) -> "FakeClient":
                return self

            async def __aexit__(self, *args: object) -> bool:
                return False

            async def post(self, url: str, *, json: dict, headers: dict) -> FakeResponse:
                captured["url"] = url
                captured["body"] = json
                captured["headers"] = headers
                return FakeResponse()

        with patch(
            "pyknora.modules.models.providers.rerank.httpx.AsyncClient", FakeClient
        ):
            provider = RerankProvider(AsyncMock(return_value=self.runtime))
            scores = await provider(self.workspace_id, "差旅", ["文本"])

        self.assertEqual(captured["url"], f"{DASHSCOPE_BASE}/reranks")
        self.assertEqual(captured["body"]["model"], "qwen3-rerank")
        self.assertEqual(captured["body"]["documents"], ["文本"])
        self.assertEqual(captured["body"]["top_n"], 1)
        self.assertEqual(captured["headers"]["Authorization"], "Bearer sk-test")
        self.assertEqual(scores, [0.8])

    async def test_other_workspace_runtime_is_rejected(self):
        self.runtime.workspace_id = uuid4()
        provider = RerankProvider(AsyncMock(return_value=self.runtime))

        with self.assertRaisesRegex(ValueError, "工作区"):
            await provider(self.workspace_id, "差旅", ["文本"])
