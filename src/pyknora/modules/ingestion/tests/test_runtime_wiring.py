"""装配层轻量单测：验证 container 挂上了真实运行时、9 个零件装对，不连数据库。"""

from uuid import uuid4

from sqlalchemy.orm import sessionmaker

from pyknora.app.container import build_container
from pyknora.app.ingest_runtime import IngestionRuntime
from pyknora.contracts.enums import ActorType, JobType
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.modules.ingestion.chunk_store import ChunkStore
from pyknora.modules.ingestion.postgres import (
    PostgresGenerationResolver,
    PostgresJobControl,
    PostgresPublisher,
    PostgresSourceBytes,
)
from pyknora.modules.ingestion.queue import InlineQueue
from pyknora.modules.knowledge.versioning import KnowledgeVersionStatus
from pyknora.modules.retrieval.adapters.index_write import PostgresIndexWriter
from pyknora.modules.retrieval.keyword import tokenize_keywords
from pyknora.settings import Settings
from pyknora.shared.security.envelope import derive_master_key

MASTER_KEY_RAW = "wiring-test-key"


def _payload() -> JobPayloadV1:
    return JobPayloadV1(
        job_type=JobType.INGEST_FILE,
        workspace_id=uuid4(),
        job_id=uuid4(),
        request_id=uuid4(),
        actor_id=uuid4(),
        actor_type=ActorType.SERVICE,
        expected_attempt_no=1,
        target_id=uuid4(),
        kb_id=uuid4(),
        document_id=uuid4(),
        version_id=uuid4(),
    )


def test_container_exposes_ingestion_runtime():
    """共享装配层新增字段，且原有服务照旧构造，不触发任何数据库连接。"""
    settings = Settings(
        _env_file=None,
        database_url="sqlite+aiosqlite:///:memory:",
        master_key=MASTER_KEY_RAW,
        ingest_queue="inline",
    )
    container = build_container(settings)
    assert isinstance(container.ingestion, IngestionRuntime)
    # 队列是显式接线：测试选 inline，容器必须带上对应的队列而不是运行时兜底。
    assert isinstance(container.ingestion_queue, InlineQueue)
    assert container.session_factory is not None


def test_build_deps_wires_real_ports_and_shared_tokenizer():
    """A 的模块不 import 别的实现，跨模块装配由 app 层完成。"""
    runtime = IngestionRuntime(sessionmaker(), derive_master_key(MASTER_KEY_RAW))
    deps = runtime.build_deps(_payload())

    assert isinstance(deps.index_writer, PostgresIndexWriter)
    assert isinstance(deps.job_control, PostgresJobControl)
    assert isinstance(deps.generation_resolver, PostgresGenerationResolver)
    assert isinstance(deps.source_bytes, PostgresSourceBytes)
    assert isinstance(deps.publisher, PostgresPublisher)
    # 版本状态与切片正文存储是跨模块实现，同样由装配层注入。
    assert isinstance(deps.version_status, KnowledgeVersionStatus)
    assert isinstance(deps.chunk_store, ChunkStore)
    # 索引与查询的分词必须同一套；由装配层注入，A 模块内部不 import retrieval。
    assert deps.tokenize is tokenize_keywords
