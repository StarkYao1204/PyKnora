"""Deterministic Mock Embedding HTTP/ASGI service."""

from __future__ import annotations

from mocks.embeddings.app import app, create_mock_embeddings_app

__all__ = ["app", "create_mock_embeddings_app"]
