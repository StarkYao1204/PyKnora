"""端口实现注入（真实/Fake）。

阶段 1 只装配基础设施；业务端口由后续任务注入。开发模式可装 Fake，生产模式
启动时核验真实配置，缺配置直接拒绝启动。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.app.ingest_runtime import IngestionRuntime
from pyknora.contracts.identity import AuthzPort
from pyknora.contracts.models import ModelConfigPort
from pyknora.contracts.runtime import RunPort
from pyknora.modules.identity.accounts.service import IdentityService
from pyknora.modules.identity.adapters.authz import AuthzAdapter
from pyknora.modules.identity.tenancy.service import TenancyService
from pyknora.modules.knowledge.content_reader import ContentReaderAdapter
from pyknora.modules.knowledge.service import DocumentService, KnowledgeService
from pyknora.modules.knowledge.versioning import KnowledgePublisher, KnowledgeVersionJudge
from pyknora.modules.models.adapters.model_config import ModelConfigAdapter
from pyknora.modules.models.config.service import ModelConfigService
from pyknora.modules.models.providers.embeddings import EmbeddingProvider
from pyknora.modules.runtime.adapters.run import RunAdapter
from pyknora.modules.runtime.service import RuntimeControlService
from pyknora.settings import Settings
from pyknora.shared.db.engine import make_engine, make_session_factory
from pyknora.shared.security.envelope import derive_master_key

# 开发环境主密钥缺失时的固定兜底，仅用于本地启动；生产由 _verify 强制非空。
_DEV_MASTER_KEY = "dev-insecure-master-key-not-for-production"


@dataclass
class Container:
    settings: Settings
    engine: AsyncEngine
    session_factory: sessionmaker[AsyncSession]
    authz: AuthzPort
    model_config: ModelConfigPort
    run: RunPort
    identity: IdentityService
    tenancy: TenancyService
    model_config_service: ModelConfigService
    runtime_control: RuntimeControlService
    knowledge: KnowledgeService
    documents: DocumentService
    content_reader: ContentReaderAdapter
    version_judge: KnowledgeVersionJudge
    publisher: KnowledgePublisher
    embedding_provider: EmbeddingProvider
    ingestion: IngestionRuntime


def _verify_production_settings(settings: Settings) -> None:
    """生产启动前拒绝不安全或不完整的配置。"""
    problems: list[str] = []
    if not settings.master_key:
        problems.append("MASTER_KEY 未配置（A-03 改为只读挂载路径读取）")
    if "localhost" in settings.database_url or "127.0.0.1" in settings.database_url:
        problems.append("DATABASE_URL 仍指向本机")
    if not settings.session_cookie_secure:
        problems.append("SESSION_COOKIE_SECURE 必须为 true")
    if not settings.session_cookie_name.startswith("__Host-"):
        problems.append("SESSION_COOKIE_NAME 必须以 __Host- 开头")
    if problems:
        raise RuntimeError("生产配置核验失败：" + "；".join(problems))


def build_container(settings: Settings) -> Container:
    if settings.app_env == "production":
        _verify_production_settings(settings)
    engine = make_engine(settings)
    session_factory = make_session_factory(engine)
    master_key_raw = settings.master_key or (
        _DEV_MASTER_KEY if settings.app_env != "production" else ""
    )
    master_key = derive_master_key(master_key_raw)
    authz = AuthzAdapter(session_factory)
    model_config = ModelConfigAdapter(session_factory, master_key)
    ingestion = IngestionRuntime(session_factory, master_key)
    return Container(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        authz=authz,
        model_config=model_config,
        run=RunAdapter(session_factory),
        identity=IdentityService(session_factory, settings.session_ttl_seconds),
        tenancy=TenancyService(session_factory, authz),
        model_config_service=ModelConfigService(
            session_factory, master_key, settings.master_key_version
        ),
        runtime_control=RuntimeControlService(session_factory),
        knowledge=KnowledgeService(session_factory, authz),
        documents=DocumentService(session_factory, authz),
        content_reader=ContentReaderAdapter(session_factory),
        version_judge=KnowledgeVersionJudge(),
        publisher=KnowledgePublisher(),
        embedding_provider=ingestion._embedding_provider(),
        ingestion=ingestion,
    )
