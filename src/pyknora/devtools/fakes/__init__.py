"""Deterministic fakes for the 7 streamlined internal ports."""

from __future__ import annotations

from pyknora.devtools.fakes.authz import FakeAuthzPort, MemberRecord
from pyknora.devtools.fakes.content_reader import FakeContentReader
from pyknora.devtools.fakes.faults import FaultInjector, FaultRule
from pyknora.devtools.fakes.index_write import FakeIndexWritePort
from pyknora.devtools.fakes.model_config import FakeModelConfigPort
from pyknora.devtools.fakes.model_provider import FakeModelProviderPort
from pyknora.devtools.fakes.retrieval import FakeRetrievalPort
from pyknora.devtools.fakes.runs import FakeRunPort
from pyknora.devtools.fakes.store import InMemoryIndexStore, StoredChunk
from pyknora.devtools.fakes.vectors import (
    cosine_similarity,
    deterministic_vector,
    vector_sample_sha256,
)

__all__ = [
    "FakeAuthzPort",
    "FakeContentReader",
    "FakeIndexWritePort",
    "FakeModelConfigPort",
    "FakeModelProviderPort",
    "FakeRetrievalPort",
    "FakeRunPort",
    "FaultInjector",
    "FaultRule",
    "InMemoryIndexStore",
    "MemberRecord",
    "StoredChunk",
    "cosine_similarity",
    "deterministic_vector",
    "vector_sample_sha256",
]
