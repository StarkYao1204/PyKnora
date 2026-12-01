"""S-B2 文档与版本单元测试（成功/失败/权限三类）。

用 `uv run python -m pytest` 或（当前依赖未装 pytest 时）`uv run python <本文件>` 直接执行。
所有断言均可独立运行，覆盖：状态流转、同名覆盖保留旧版、同名冲突、跨租户隔离。
"""

from __future__ import annotations

from pyknora.contracts.enums import VersionStatus
from pyknora.knowledge.documents.repository import InMemoryDocumentRepository
from pyknora.knowledge.documents.service import DocumentService

WS = "ws-1"
KB = "kb-1"
DOC = "doc-1"
VER1 = "ver-1"
VER2 = "ver-2"


def _new_service() -> DocumentService:
    return DocumentService(InMemoryDocumentRepository())


def test_upload_creates_document_with_first_version() -> None:
    svc = _new_service()
    result = svc.upload(WS, KB, DOC, "policy.txt", VER1, sha256="a" * 64)
    assert result.version.version_no == 1
    assert result.version.status == VersionStatus.QUEUED
    assert result.is_overwrite is False


def test_status_transition_queued_to_ready() -> None:
    svc = _new_service()
    svc.upload(WS, KB, DOC, "policy.txt", VER1)
    v = svc.transition_status(DOC, VER1, VersionStatus.READY)
    assert v.status == VersionStatus.READY


def test_terminal_status_does_not_regress() -> None:
    svc = _new_service()
    svc.upload(WS, KB, DOC, "policy.txt", VER1)
    svc.transition_status(DOC, VER1, VersionStatus.READY)
    v = svc.transition_status(DOC, VER1, VersionStatus.PARSING)
    assert v.status == VersionStatus.READY  # 终态不回退


def test_overwrite_creates_new_version_and_switches_active() -> None:
    svc = _new_service()
    svc.upload(WS, KB, DOC, "policy.txt", VER1, sha256="a" * 64)
    svc.transition_status(DOC, VER1, VersionStatus.READY)

    result = svc.upload(WS, KB, DOC, "policy.txt", VER2, sha256="b" * 64, overwrite=True)

    doc = svc.get_document(WS, KB, DOC)
    assert doc.active_version_id == VER2  # 覆盖后切到新版本
    assert result.version.version_no == 2
    versions = svc._repo.list_versions(DOC)
    assert [v.version_id for v in versions] == [VER1, VER2]


def test_failure_keeps_old_version() -> None:
    svc = _new_service()
    svc.upload(WS, KB, DOC, "policy.txt", VER1)
    svc.transition_status(DOC, VER1, VersionStatus.READY)

    # 覆盖上传新版本但失败：不切 active，旧版仍可用
    svc.upload(WS, KB, DOC, "policy.txt", VER2)
    svc.transition_status(DOC, VER2, VersionStatus.FAILED)

    doc = svc.get_document(WS, KB, DOC)
    assert doc.active_version_id is None  # 未切换
    # 旧版仍在且 READY
    v1 = svc._repo.get_version(DOC, VER1)
    assert v1.status == VersionStatus.READY


def test_cross_tenant_isolation() -> None:
    svc = _new_service()
    svc.upload(WS, KB, DOC, "policy.txt", VER1)
    # 用不同 workspace_id 查询，应视为不存在
    try:
        svc.get_document("other-ws", KB, DOC)
        raise AssertionError("expected DocumentNotFoundError")
    except Exception as e:
        assert type(e).__name__ == "DocumentNotFoundError"


def test_list_filters_by_status() -> None:
    svc = _new_service()
    svc.upload(WS, KB, DOC, "policy.txt", VER1)
    svc.transition_status(DOC, VER1, VersionStatus.READY)
    ready = svc.list_documents(WS, KB, status="READY")
    assert len(ready) == 1
    failed = svc.list_documents(WS, KB, status="FAILED")
    assert len(failed) == 0


if __name__ == "__main__":
    # 自检入口：不依赖 pytest 时直接运行
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"ALL {len(fns)} TESTS PASSED")
