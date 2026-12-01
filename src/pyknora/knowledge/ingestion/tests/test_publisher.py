"""S-B5 发布协调器单元测试（不依赖 pytest，可直接运行）。

覆盖：
- 双索引写成功后切换 active_version_id；
- 向量索引失败 -> 抛 PublishError，不切换，旧版保留；
- 关键词索引失败 -> 抛 PublishError，不切换，旧版保留；
- 发布后 Fake 双索引均含该版本条目（就绪）；
- 旧版在失败后仍保持 active。
"""

from __future__ import annotations

from pyknora.contracts.knowledge import DocumentChunk
from pyknora.knowledge.documents.models import DocumentVersion
from pyknora.knowledge.ingestion.publisher import Publisher, PublishError
from pyknora.knowledge.ingestion.tests.fake_index_port import (
    FakeAttempt,
    FakeIndexEntry,
    FakeIndexWritePort,
)


def _version(version_id: str = "v1", document_id: str = "d1") -> DocumentVersion:
    return DocumentVersion(
        workspace_id="w1",
        kb_id="k1",
        document_id=document_id,
        version_id=version_id,
        version_no=1,
    )


def _chunks(version_id: str = "v1", n: int = 2) -> list[DocumentChunk]:
    return [
        DocumentChunk(
            workspace_id="w1",
            kb_id="k1",
            document_id="d1",
            version_id=version_id,
            chunk_id=f"chunk-{version_id}-{i}",
            chunk_ordinal=i,
            text=f"text-{i}",
        )
        for i in range(1, n + 1)
    ]


def _make_publisher(port: FakeIndexWritePort) -> tuple[Publisher, dict]:
    state: dict = {"active": None}

    def switch_active(document_id: str, version_id: str) -> None:
        state["active"] = (document_id, version_id)

    return Publisher(port, switch_active), state


def test_publish_success_switches_active():
    port = FakeIndexWritePort()
    pub, state = _make_publisher(port)
    version = _version("v1")
    pub.publish(version, _chunks("v1"))
    assert state["active"] == ("d1", "v1")
    assert port.is_ready("v1")


def test_vector_failure_keeps_old_version():
    port = FakeIndexWritePort(fail_vector=True)
    pub, state = _make_publisher(port)
    try:
        pub.publish(_version("v2"), _chunks("v2"))
        raise AssertionError("expected PublishError")
    except PublishError:
        pass
    assert state["active"] is None  # 未切换，旧版保留


def test_keyword_failure_keeps_old_version():
    port = FakeIndexWritePort(fail_keyword=True)
    pub, state = _make_publisher(port)
    try:
        pub.publish(_version("v2"), _chunks("v2"))
        raise AssertionError("expected PublishError")
    except PublishError:
        pass
    assert state["active"] is None


def test_old_version_stays_active_on_failure():
    # 旧版 v1 已发布；新版本 v2 发布失败，active 仍是 v1
    port = FakeIndexWritePort()
    pub, state = _make_publisher(port)
    pub.publish(_version("v1"), _chunks("v1"))
    assert state["active"] == ("d1", "v1")

    port.fail_vector = True
    try:
        pub.publish(_version("v2"), _chunks("v2"))
    except PublishError:
        pass
    assert state["active"] == ("d1", "v1")  # 仍指向旧版


def test_publish_writes_both_indexes():
    port = FakeIndexWritePort()
    pub, _ = _make_publisher(port)
    pub.publish(_version("v1"), _chunks("v1", n=3))
    assert len(port.vector_entries) == 3
    assert len(port.keyword_entries) == 3
    assert all(e.version_id == "v1" for e in port.vector_entries)
    assert all(e.version_id == "v1" for e in port.keyword_entries)


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print(f"PASS {t.__name__}")
    print(f"ALL {len(tests)} TESTS PASSED")
