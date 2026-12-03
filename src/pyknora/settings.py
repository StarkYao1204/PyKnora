"""部署级配置模型（非业务规则）。"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    database_url: str = "postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora"
    session_cookie_name: str = "__Host-pyknora_session"
    session_cookie_secure: bool = True
    session_cookie_httponly: bool = True
    session_cookie_samesite: str = "Lax"
    session_cookie_path: str = "/"
    csrf_header_name: str = "X-CSRF-Token"
    session_ttl_seconds: int = 86400
    csrf_cookie_name: str = "__Host-pyknora_csrf"
    master_key_version: int = 1
    master_key: str = ""
    original_volume_path: str = "./var/originals"
    max_upload_bytes: int = 31_457_280
    url_import_allowlist: str = ""
    url_import_timeout_seconds: int = 15
    url_import_max_bytes: int = 5_242_880
    ocr_endpoint: str = ""
    ocr_model: str = ""
    vision_endpoint: str = ""
    vision_model: str = ""
    chat_timeout_ms: int = 60_000
    embedding_timeout_ms: int = 30_000
    rerank_timeout_ms: int = 30_000

    # 环境变量注入的默认模型配置（开箱即用；未配置时可由管理员在前端手动配置）
    chat_provider: str = ""
    chat_base_url: str = ""
    chat_api_key: str = ""
    chat_model: str = ""
    chat_temperature: float = 0.2

    embedding_provider: str = ""
    embedding_base_url: str = ""
    embedding_api_key: str = ""
    embedding_model: str = ""
    embedding_dimension: int = 768

    rerank_provider: str = ""
    rerank_base_url: str = ""
    rerank_api_key: str = ""
    rerank_model: str = ""
    # 百炼/DashScope 通用凭据：RERANK_API_KEY 为空时回退使用
    dashscope_api_key: str = ""

    # 检索默认参数（管理员可按工作区覆盖）
    retrieval_top_k: int = 10
    # 精排模式下的证据阈值，量纲 0~1；0 表示不过滤
    retrieval_min_score: float = 0.0
    # 降级模式下的证据阈值，量纲为 RRF 的 1/(k+rank)；0 表示不过滤
    retrieval_rrf_min_score: float = 0.0

    # 混合检索：融合与精排
    retrieval_rrf_k: int = 60
    retrieval_candidate_pool: int = 30
    retrieval_rerank_top_n: int = 20
    # 检索链路给精排的总预算；与 RERANK_TIMEOUT_MS（HTTP 客户端超时）独立，实际取两者较小值
    retrieval_rerank_timeout_ms: int = 3_000
    # 精排分数的相对下限：以本次 top1 为基准的比例，0 表示不启用。
    # 官方说明精排分数不可跨请求比较，绝对阈值只适合分数分布稳定的模型。
    retrieval_rerank_relative_floor: float = 0.0

    run_max_steps: int = 8
    run_max_seconds: int = 120

    @property
    def url_import_allowlist_items(self) -> list[str]:
        return [item.strip() for item in self.url_import_allowlist.split(",") if item.strip()]


def get_settings() -> Settings:
    return Settings()
