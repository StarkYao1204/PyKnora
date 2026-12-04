"""Validate probe requests and classify responses without external credentials."""

import json
import uuid

import httpx
import pytest
from pydantic import SecretStr

from pyknora.contracts.enums import ActorType, ModelType, Role
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.models import ModelConfigInput, ModelRuntime
from pyknora.modules.models.config.probe import ModelProbe
from pyknora.modules.models.config.service import ModelConfigService
from pyknora.shared.security.envelope import derive_master_key


def _runtime(model_type, provider, endpoint="https://models.example.invalid/v1"):
    return ModelRuntime(
        workspace_id=uuid.uuid4(),
        model_config_id=uuid.uuid4(),
        model_type=model_type,
        config_version=1,
        provider=provider,
        endpoint=endpoint,
        model_name="example-model",
        api_key=SecretStr("probe-key"),
        timeout_ms=1000,
    )


@pytest.mark.parametrize(
    ("model_type", "provider", "suffix", "payload", "dimension"),
    [
        (
            ModelType.EMBEDDING,
            "openai_compatible",
            "/embeddings",
            {"data": [{"embedding": [0.1, 0.2, 0.3]}]},
            3,
        ),
        (
            ModelType.CHAT,
            "deepseek",
            "/chat/completions",
            {"choices": [{"message": {"role": "assistant", "content": "O"}}]},
            None,
        ),
        (
            ModelType.RERANK,
            "jina",
            "/rerank",
            {"results": [{"index": 0, "relevance_score": 0.8}]},
            None,
        ),
        (
            ModelType.RERANK,
            "dashscope",
            "/reranks",
            {"output": {"results": [{"index": 0, "score": 0.9}]}},
            None,
        ),
    ],
)
async def test_probe_requests(model_type, provider, suffix, payload, dimension) -> None:
    async def reply(request):
        assert request.method == "POST"
        assert request.url.path == "/v1" + suffix
        assert request.headers["Authorization"] == "Bearer probe-key"
        body = json.loads(request.content)
        assert body["model"] == "example-model"
        if model_type == ModelType.CHAT:
            assert body["max_tokens"] == 1 and body["stream"] is False
        elif model_type == ModelType.EMBEDDING:
            assert body["input"] == ["probe"]
        else:
            assert body["top_n"] == 1 and len(body["documents"]) == 1
        return httpx.Response(200, json=payload)

    runtime = _runtime(model_type, provider)
    result = await ModelProbe(httpx.MockTransport(reply))(runtime)
    assert result.ok is True
    assert result.embedding_dimension == dimension


async def test_probe_rejects_timeout_redirect_and_invalid_response() -> None:
    calls = []

    async def reply(request):
        calls.append(request.url)
        if len(calls) == 1:
            raise httpx.ReadTimeout("private upstream details", request=request)
        if len(calls) == 2:
            return httpx.Response(302, headers={"Location": "https://other.example.invalid/"})
        return httpx.Response(200, json={"data": [{"embedding": [True]}]})

    runtime = _runtime(
        ModelType.EMBEDDING, "openai", "https://models.example.invalid/v1/embeddings"
    )
    probe = ModelProbe(httpx.MockTransport(reply))
    for code in ("UPSTREAM_TIMEOUT", "UPSTREAM_BAD_RESPONSE", "UPSTREAM_BAD_RESPONSE"):
        result = await probe(runtime)
        assert not result.ok and result.failure.code == code
        assert "private upstream details" not in result.model_dump_json()
    assert [url.path for url in calls] == ["/v1/embeddings"] * 3


async def test_probe_persists_provider_dimension_and_blocks_failed_activation(
    session_factory, workspace
) -> None:
    async def reply(request):
        if json.loads(request.content)["model"] == "invalid-model":
            return httpx.Response(401, json={"error": "secret data from upstream"})
        return httpx.Response(200, json={"data": [{"embedding": [0.5, 0.4]}]})

    service = ModelConfigService(
        session_factory,
        derive_master_key("test-master-key"),
        key_version=1,
        probe=ModelProbe(httpx.MockTransport(reply)),
    )
    administrator, workspace_id = await workspace()
    ctx = AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=administrator,
        workspace_id=workspace_id,
        role=Role.WORKSPACE_ADMIN,
    )
    draft = ModelConfigInput(
        provider="openai",
        endpoint="https://models.example.invalid/v1",
        model_name="valid-model",
        api_key=SecretStr("probe-key"),
        timeout_ms=1000,
    )
    good = await service.create_draft(ctx, ModelType.EMBEDDING, draft)
    bad = await service.create_draft(
        ctx, ModelType.EMBEDDING, draft.model_copy(update={"model_name": "invalid-model"})
    )
    await service.probe(ctx, ModelType.EMBEDDING, good.model_config_id)
    result = await service.probe(ctx, ModelType.EMBEDDING, bad.model_config_id)
    assert not result.ok
    assert "secret data from upstream" not in result.model_dump_json()
    stored_result = (
        await service.get_version(ctx, ModelType.EMBEDDING, bad.model_config_id)
    ).last_probe
    assert stored_result.model_dump(mode="json") == result.model_dump(mode="json")
    with pytest.raises(DomainError) as error:
        await service.activate(ctx, ModelType.EMBEDDING, bad.model_config_id)
    assert error.value.code == "MODEL_PROBE_REQUIRED"
    active = await service.activate(ctx, ModelType.EMBEDDING, good.model_config_id)
    assert active.last_probe.embedding_dimension == 2
