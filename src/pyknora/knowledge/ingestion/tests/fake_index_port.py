"""Fake IndexWritePort（仅 S-B5 自测用，不入 D 的 mocks/）。

模拟 C 域的索引写入端口，签名贴近精简计划 §3.2：
- upsert_pending(attempt, entries, tx)：写入双索引（向量 + 关键词）。
- delete_version(ref, tx)：删除某版本的全部索引条目。

本文件是 B 侧测试替身，不定义、不修改 C 的真实端口契约（`IndexWritePort`
由 C 在其任务中冻结）。后续 C 冻结真实端口后，S-B5 用真实实现替换本 Fake。

可注入失败开关，用于验证「任一索引失败则不切换 active_version_id」。

状态：dataclass 先行（可运行）。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class FakeIndexEntry:
    """一条待写入的索引条目（简化：仅承载版本与切片定位）。"""

    version_id: str
    chunk_id: str


@dataclass
class FakeAttempt:
    """简化尝试标识（真实 AttemptRef 由 C 冻结后替换）。"""

    attempt_id: str = "attempt-1"


@dataclass
class FakeIndexWritePort:
    """内存版双索引写入（向量 + 关键词两个集合）。"""

    fail_vector: bool = False
    fail_keyword: bool = False

    vector_entries: list[FakeIndexEntry] = field(default_factory=list)
    keyword_entries: list[FakeIndexEntry] = field(default_factory=list)

    def upsert_pending(self, attempt: object, entries: list[FakeIndexEntry], tx: object = None) -> None:
        """写入双索引；任一索引失败抛错（不落任何一条）。"""
        if self.fail_vector:
            raise RuntimeError("vector index write failed")
        if self.fail_keyword:
            raise RuntimeError("keyword index write failed")
        self.vector_entries.extend(entries)
        self.keyword_entries.extend(entries)

    def delete_version(self, ref: object, tx: object = None) -> None:
        """删除某版本的全部索引条目（按 version_id）。"""
        version_id = ref.version_id
        self.vector_entries = [e for e in self.vector_entries if e.version_id != version_id]
        self.keyword_entries = [e for e in self.keyword_entries if e.version_id != version_id]

    def is_ready(self, version_id: str) -> bool:
        """双索引是否都已就绪（含该版本的条目）。"""
        has_vector = any(e.version_id == version_id for e in self.vector_entries)
        has_keyword = any(e.version_id == version_id for e in self.keyword_entries)
        return has_vector and has_keyword
