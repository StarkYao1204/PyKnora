"""Contract signature tests ensuring all 7 fakes match their Protocol ports verbatim."""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any

import pytest

from pyknora.devtools.compat.ports import (
    AuthzPort,
    ContentReader,
    IndexWritePort,
    ModelConfigPort,
    ModelProviderPort,
    RetrievalPort,
    RunPort,
)
from pyknora.devtools.fakes import (
    FakeAuthzPort,
    FakeContentReader,
    FakeIndexWritePort,
    FakeModelConfigPort,
    FakeModelProviderPort,
    FakeRetrievalPort,
    FakeRunPort,
)


@dataclass(frozen=True, slots=True)
class PortSignatureDiff:
    port_name: str
    method_name: str
    reason: str


def _protocol_methods(port_cls: type[Any]) -> dict[str, Any]:
    methods: dict[str, Any] = {}
    for name, value in port_cls.__dict__.items():
        if name.startswith("_"):
            continue
        if callable(value):
            methods[name] = value
    return methods


def _declares_async(fn: Any) -> bool:
    """真实端口以 ``def -> Awaitable[T]`` 声明异步，与 Fake 的 ``async def`` 等价。"""
    if inspect.iscoroutinefunction(fn):
        return True
    annotation = inspect.signature(fn).return_annotation
    return isinstance(annotation, str) and annotation.split("[")[0].strip() in {
        "Awaitable",
        "AsyncIterator",
        "AsyncIterable",
        "Coroutine",
    }


def compare_port_and_fake(port_cls: type[Any], fake_cls: type[Any]) -> list[PortSignatureDiff]:
    """Compare Protocol methods, coroutine status, parameter names, and defaults against Fake."""
    diffs: list[PortSignatureDiff] = []
    port_name = port_cls.__name__
    for method_name, port_fn in _protocol_methods(port_cls).items():
        fake_fn = getattr(fake_cls, method_name, None)
        if fake_fn is None or not callable(fake_fn):
            diffs.append(PortSignatureDiff(port_name, method_name, "missing method on fake class"))
            continue

        if _declares_async(port_fn) != _declares_async(fake_fn):
            diffs.append(
                PortSignatureDiff(
                    port_name,
                    method_name,
                    "async/sync mismatch between Protocol and Fake",
                )
            )

        port_params = list(inspect.signature(port_fn).parameters.values())[1:]
        fake_params = list(inspect.signature(fake_fn).parameters.values())[1:]
        port_names = [p.name for p in port_params]
        fake_names = [p.name for p in fake_params]
        if port_names != fake_names:
            diffs.append(
                PortSignatureDiff(
                    port_name,
                    method_name,
                    f"parameter names mismatch: expected {port_names}, got {fake_names}",
                )
            )
            continue

        for p_port, p_fake in zip(port_params, fake_params, strict=True):
            has_default_port = p_port.default is not inspect.Parameter.empty
            has_default_fake = p_fake.default is not inspect.Parameter.empty
            if has_default_port != has_default_fake:
                diffs.append(
                    PortSignatureDiff(
                        port_name,
                        method_name,
                        f"default mismatch on parameter '{p_port.name}'",
                    )
                )
    return diffs


PORT_FAKE_PAIRS: list[tuple[type[Any], type[Any]]] = [
    (AuthzPort, FakeAuthzPort),
    (ModelConfigPort, FakeModelConfigPort),
    (RunPort, FakeRunPort),
    (ContentReader, FakeContentReader),
    (IndexWritePort, FakeIndexWritePort),
    (ModelProviderPort, FakeModelProviderPort),
    (RetrievalPort, FakeRetrievalPort),
]


@pytest.mark.parametrize(("port_cls", "fake_cls"), PORT_FAKE_PAIRS)
def test_fake_matches_port_signature(port_cls: type[Any], fake_cls: type[Any]) -> None:
    diffs = compare_port_and_fake(port_cls, fake_cls)
    assert diffs == [], f"Signature drift detected: {diffs}"


def test_compare_port_and_fake_catches_tampered_signature() -> None:
    class _BrokenAuthzFake:
        async def resolve(self, wrong_param: Any, workspace_id: Any, request_id: Any) -> Any:
            return None

    diffs = compare_port_and_fake(AuthzPort, _BrokenAuthzFake)
    assert len(diffs) >= 2
    assert any("wrong_param" in d.reason for d in diffs)
    assert any(d.method_name == "require_kbs" for d in diffs)


def test_compat_facade_reexports_real_contracts() -> None:
    import pyknora.contracts.identity as real_identity
    import pyknora.contracts.knowledge as real_knowledge
    import pyknora.contracts.retrieval as real_retrieval
    from pyknora.devtools.compat import ports as compat_ports

    assert compat_ports.AuthzPort is real_identity.AuthzPort
    assert compat_ports.ContentReader is real_knowledge.ContentReader
    assert compat_ports.IndexWritePort is real_retrieval.IndexWritePort
    assert compat_ports.RetrievalPort is real_retrieval.RetrievalPort
