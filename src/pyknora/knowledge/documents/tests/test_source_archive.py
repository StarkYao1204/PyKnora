"""S-B3 来源归档单元测试（不依赖 pytest，可直接运行）。

覆盖：
- 登记后按版本可查，字段与哈希一致；
- 强绑定 version_id：同一文档两个版本各自一条归档，互不串扰；
- 同一版本重复登记按 upsert 覆盖（保持「每版一条」）；
- 租户隔离：跨租户查询视为不存在；
- 不存在版本查询抛 SourceArchiveNotFoundError。
"""

from __future__ import annotations

from pyknora.knowledge.documents.api import SourceArchiveApi, to_source_archive_view
from pyknora.knowledge.documents.models import DocumentVersion
from pyknora.knowledge.documents.repository import InMemoryDocumentRepository
from pyknora.knowledge.documents.service import (
    SourceArchiveNotFoundError,
    SourceArchiveService,
    VersionNotFoundError,
)


def _mk_service():
    repo = InMemoryDocumentRepository()
    return SourceArchiveService(repo), SourceArchiveApi(SourceArchiveService(repo))


def test_register_and_get_returns_consistent_fields():
    service, api = _mk_service()
    service.register(
        workspace_id="w1",
        kb_id="k1",
        document_id="d1",
        version_id="v1",
        source_archive_id="sa1",
        storage_key="s3://bucket/w1/k1/v1.txt",
        filename="a.txt",
        media_type="text/plain",
        size_bytes=1024,
        sha256="a" * 64,
    )
    view = api.get_source("w1", "k1", "v1")
    assert view.version_id == "v1"
    assert view.source_archive_id == "sa1"
    assert view.filename == "a.txt"
    assert view.size_bytes == 1024
    assert view.sha256 == "a" * 64
    # storage_key 保留（内部不透明键），但不得返回主机路径
    assert "s3://" in view.storage_key


def test_each_version_has_own_archive():
    service, api = _mk_service()
    service.register("w1", "k1", "d1", "v1", "sa1", "k1", "a.txt", "text/plain", 100, "h1")
    service.register("w1", "k1", "d1", "v2", "sa2", "k2", "a.txt", "text/plain", 200, "h2")

    v1 = api.get_source("w1", "k1", "v1")
    v2 = api.get_source("w1", "k1", "v2")
    # 同一文档的两个版本各自独立
    assert v1.source_archive_id == "sa1"
    assert v2.source_archive_id == "sa2"
    assert v1.sha256 != v2.sha256
    assert v1.version_id != v2.version_id


def test_upsert_same_version_keeps_single_archive():
    service, api = _mk_service()
    service.register("w1", "k1", "d1", "v1", "sa1", "k1", "a.txt", "text/plain", 100, "h1")
    # 同一版本重复登记 -> 覆盖
    service.register("w1", "k1", "d1", "v1", "sa1-updated", "k1", "a.txt", "text/plain", 300, "h3")
    view = api.get_source("w1", "k1", "v1")
    assert view.source_archive_id == "sa1-updated"
    assert view.size_bytes == 300
    assert view.sha256 == "h3"


def test_tenant_isolation():
    service, api = _mk_service()
    service.register("w1", "k1", "d1", "v1", "sa1", "k1", "a.txt", "text/plain", 100, "h1")
    # 跨租户查询 -> 视为不存在
    try:
        api.get_source("w2", "k1", "v1")
        raise AssertionError("expected SourceArchiveNotFoundError")
    except SourceArchiveNotFoundError:
        pass


def test_missing_version_raises():
    service, api = _mk_service()
    try:
        api.get_source("w1", "k1", "missing")
        raise AssertionError("expected SourceArchiveNotFoundError")
    except SourceArchiveNotFoundError:
        pass


def test_to_view_mapping_shapes_match_contract():
    service, _ = _mk_service()
    archive = service.register("w1", "k1", "d1", "v1", "sa1", "k1", "a.txt", "text/plain", 100, "h1")
    view = to_source_archive_view(archive)
    # 字段形状对齐契约 SourceArchiveView 的必填字段
    for f in ("workspace_id", "kb_id", "document_id", "version_id", "source_archive_id", "storage_key", "filename"):
        assert hasattr(view, f)


def test_validate_version_enabled_accepts_existing_version():
    repo = InMemoryDocumentRepository()
    repo.add_version(
        DocumentVersion(
            workspace_id="w1",
            kb_id="k1",
            document_id="d1",
            version_id="v1",
            version_no=1,
        )
    )
    service = SourceArchiveService(repo, doc_repo=repo, validate_version=True)
    archive = service.register("w1", "k1", "d1", "v1", "sa1", "k1", "a.txt", "text/plain", 100, "h1")
    assert archive.version_id == "v1"


def test_validate_version_enabled_rejects_missing_version():
    repo = InMemoryDocumentRepository()
    service = SourceArchiveService(repo, doc_repo=repo, validate_version=True)
    try:
        service.register("w1", "k1", "d1", "v_missing", "sa1", "k1", "a.txt", "text/plain", 100, "h1")
        raise AssertionError("expected VersionNotFoundError")
    except VersionNotFoundError:
        pass


def test_validate_version_requires_doc_repo():
    repo = InMemoryDocumentRepository()
    service = SourceArchiveService(repo, validate_version=True)  # 未注入 doc_repo
    try:
        service.register("w1", "k1", "d1", "v1", "sa1", "k1", "a.txt", "text/plain", 100, "h1")
        raise AssertionError("expected RuntimeError")
    except RuntimeError:
        pass


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print(f"PASS {t.__name__}")
    print(f"ALL {len(tests)} TESTS PASSED")
