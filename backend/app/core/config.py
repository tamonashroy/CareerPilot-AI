"""Application settings, read from the environment (see .env.example)."""

from functools import lru_cache
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The value in .env.example and docker-compose.yml. Refused in production.
DEV_SECRET_KEY = "dev-only-insecure-secret-key-change-me-0000"  # noqa: S105
MIN_SECRET_KEY_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    database_url: SecretStr
    cors_allowed_origins: str = ""

    # Signs CSRF tokens and the Google sign-in cookie.
    secret_key: SecretStr = Field(min_length=MIN_SECRET_KEY_LENGTH)
    # Where the browser reaches the web app. Used for email links and the Google redirect.
    app_base_url: str = "http://localhost:5173"
    # None means: Secure cookies in production only.
    session_cookie_secure: bool | None = None

    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")

    worker_poll_interval_seconds: float = Field(default=1.0, gt=0)
    worker_lease_grace_seconds: int = Field(default=30, ge=0)
    worker_reclaim_interval_seconds: float = Field(default=30.0, gt=0)

    # Uploaded CVs and their extracted text. Shared by the API and the worker.
    storage_dir: str = "./storage"
    cv_max_bytes: int = Field(default=10 * 1024 * 1024, gt=0)
    cv_parse_timeout_seconds: float = Field(default=60.0, gt=0)

    # `mock` is only for tests, so development never shows invented data.
    llm_provider: Literal["ollama", "groq", "anthropic", "mock"] = "ollama"
    # A model on our own hardware. Small models read short parts of a CV more reliably.
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:3b"
    ollama_context_tokens: int = Field(default=8192, ge=4096)
    ollama_part_chars: int = Field(default=2200, ge=1000)
    groq_api_key: SecretStr = SecretStr("")
    groq_model: str = "openai/gpt-oss-120b"
    # The account's limit for that model. 8,000 is the free plan. Long CVs are split to fit it.
    groq_tokens_per_minute: int = Field(default=8000, ge=6000)
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_model: str = "claude-opus-5-5"

    @model_validator(mode="after")
    def _check_production(self) -> Self:
        if self.app_env == "production" and self.secret_key.get_secret_value() == DEV_SECRET_KEY:
            raise ValueError("SECRET_KEY must be changed from the development value in production")
        if self.llm_provider == "mock" and self.app_env != "test":
            raise ValueError("LLM_PROVIDER=mock is only allowed when APP_ENV=test")
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]

    @property
    def app_origin(self) -> str:
        parts = urlsplit(self.app_base_url)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def allowed_origins(self) -> set[str]:
        """Browser origins whose unsafe requests are accepted."""
        return {self.app_origin, *self.cors_origins}

    @property
    def cookies_secure(self) -> bool:
        if self.session_cookie_secure is not None:
            return self.session_cookie_secure
        return self.app_env == "production"

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret.get_secret_value())

    @property
    def google_redirect_uri(self) -> str:
        return f"{self.app_base_url.rstrip('/')}/api/v1/auth/google/callback"


@lru_cache
def get_settings() -> Settings:
    return Settings()
