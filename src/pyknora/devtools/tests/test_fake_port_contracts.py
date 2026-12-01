"""Contract signature tests ensuring all 7 fakes match their Protocol ports verbatim."""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any

import pytest

from pyknora.devtools.compat.loader import get_resolution_report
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


def compare_port_and_fake(
    port_cls: type[Any], fake_cls: type[Any]
) -> list[PortSignatureDiff]:
    """Compare Protocol methods, coroutine status, parameter names, and defaults against Fake."""
    diffs: list[PortSignatureDiff] = []
    port_name = port_cls.__name__
    for method_name, port_fn in _protocol_methods(port_cls).items():
        fake_fn = getattr(fake_cls, method_name, None)
        if fake_fn is None or not callable(fake_fn):
            diffs.append(
                PortSignatureDiff(
                    port_name, method_name, "missing method on fake class"
                )
            )
            continue

        if inspect.iscoroutinefunction(port_fn) != inspect.iscoroutinefunction(fake_fn):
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
        async def resolve(
            self, wrong_param: Any, workspace_id: Any, request_id: Any
        ) -> Any:
            return None

    diffs = compare_port_and_fake(AuthzPort, _BrokenAuthzFake)
    assert len(diffs) >= 2
    assert any("wrong_param" in d.reason for d in diffs)
    assert any(d.method_name == "require_kbs" for d in diffs)


def test_contract_resolution_report_tracks_sources() -> None:
    report = get_resolution_report()
    assert "ports.AuthzPort" in report
    assert report["ports.AuthzPort"].source in {"REAL", "FALLBACK"}
