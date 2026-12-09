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

    @model_validator(mode="after")
    def _check_production(self) -> Self:
        if self.app_env == "production" and self.secret_key.get_secret_value() == DEV_SECRET_KEY:
            raise ValueError("SECRET_KEY must be changed from the development value in production")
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
