from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    service_name: str = "cutx-ai-service"
    environment: str = "development"
    log_level: str = "INFO"

    # Django CMS + Identity backend
    cms_base_url: str = "http://localhost:8000"
    jwks_url: str = "http://localhost:8000/api/v1/core/.well-known/jwks.json"
    jwt_issuer: str = "aegischain-core"
    jwt_audience: str = "aegischain-services"
    jwt_public_key_pem: str = ""

    # Tiered LLM Gateway
    gemini_api_key: str = ""
    gemini_flash_model: str = "gemini-2.5-flash"
    gemini_pro_model: str = "gemini-2.5-pro"
    disable_gemini: bool = False

    llm_base_url: str = "http://localhost:11434"
    llm_model: str = "qwen2.5:7b"
    disable_ollama: bool = False

    # Timeouts
    cms_http_timeout_seconds: float = 8.0
    gemini_timeout_seconds: float = 12.0
    ollama_timeout_seconds: float = 3.0

    # CORS
    cors_allow_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_allow_origins.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
