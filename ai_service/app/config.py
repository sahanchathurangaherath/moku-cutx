from __future__ import annotations

from functools import lru_cache
from urllib.parse import urlparse

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    service_name: str = "cutx-ai-service"
    environment: str = "development"
    log_level: str = "INFO"

    # Django CMS + Identity backend
    cms_base_url: str = "http://localhost:8000"
    jwks_url: str = "http://localhost:8000/api/v1/core/.well-known/jwks.json"
    jwt_issuer: str = "cutx-core"
    jwt_audience: str = "cutx-services"
    jwt_public_key_pem: str = ""

    # Gemini LLM Gateway
    gemini_api_key: str = ""
    gemini_flash_model: str = "gemini-2.5-flash"
    gemini_pro_model: str = "gemini-2.5-pro"
    disable_gemini: bool = False

    # Timeouts
    cms_http_timeout_seconds: float = 8.0
    gemini_timeout_seconds: float = 12.0

    # CORS
    cors_allow_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_allow_origins.split(",") if o.strip()]

    @model_validator(mode="after")
    def _validate_runtime_settings(self) -> "Settings":
        if self.cms_http_timeout_seconds <= 0 or self.gemini_timeout_seconds <= 0:
            raise ValueError("HTTP timeouts must be positive numbers.")

        if self.environment.strip().lower() == "production":
            origins = self.cors_origins_list
            if not origins or any(o == "*" for o in origins):
                raise ValueError(
                    "CORS_ALLOW_ORIGINS must be an explicit allowlist without '*' in production."
                )
            cms_host = (urlparse(self.cms_base_url).hostname or "").lower()
            if cms_host in {"localhost", "127.0.0.1"}:
                raise ValueError("CMS_BASE_URL cannot point to localhost in production.")
            if not self.jwt_public_key_pem.strip():
                jwks_host = (urlparse(self.jwks_url).hostname or "").lower()
                if jwks_host in {"localhost", "127.0.0.1"}:
                    raise ValueError(
                        "JWKS_URL cannot point to localhost in production unless JWT_PUBLIC_KEY_PEM is set."
                    )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
