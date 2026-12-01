"""Standalone Uvicorn/Compose entry point forwarding to pyknora.devtools.mocks.embeddings."""

from __future__ import annotations

from pyknora.devtools.mocks.embeddings import (
    MockEmbeddingsState,
    MockEmbedRequest,
    MockProbeRequest,
    app,
    create_mock_embeddings_app,
)

__all__ = [
    "MockEmbedRequest",
    "MockEmbeddingsState",
    "MockProbeRequest",
    "app",
    "create_mock_embeddings_app",
]
