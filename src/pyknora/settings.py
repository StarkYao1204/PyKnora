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
    run_max_steps: int = 8
    run_max_seconds: int = 120

    @property
    def url_import_allowlist_items(self) -> list[str]:
        return [
            item.strip()
            for item in self.url_import_allowlist.split(",")
            if item.strip()
        ]


def get_settings() -> Settings:
    return Settings()
