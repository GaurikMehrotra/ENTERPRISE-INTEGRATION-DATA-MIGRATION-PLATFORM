"""Application settings (environment variables prefixed with EIP_)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EIP_", env_file=".env", extra="ignore")

    environment: str = "development"
    # App connects as a non-owner role so PostgreSQL row-level security applies.
    database_url: str = "postgresql+asyncpg://eip_app:eip_app_dev@localhost:5432/eip"
    migration_database_url: str = "postgresql+psycopg2://eip:eip_dev@localhost:5432/eip"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: SecretStr = SecretStr("dev-only-change-me-0123456789abcdef0123456789")
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    # Comma-separated Fernet keys; first encrypts, all decrypt (rotation).
    credential_keys: SecretStr = SecretStr("")

    cors_origins: list[str] = ["http://localhost:3000"]
    cookie_secure: bool = False

    storage_root: str = "./var/storage"
    sqlite_source_root: str = "../sample_data"
    max_upload_mb: int = 50

    # Narrow local-dev exception for SSRF policy: exact host:port pairs only.
    dev_allowed_hosts: list[str] = Field(default_factory=lambda: ["localhost:8100", "127.0.0.1:8100"])
    demo_systems_url: str = "http://localhost:8100"

    worker_concurrency: int = 4
    worker_poll_seconds: float = 1.0
    task_lease_seconds: int = 120
    default_max_concurrent_jobs_per_org: int = 3
    default_max_concurrent_jobs_per_connector: int = 1

    api_rate_limit_per_minute: int = 600
    auth_rate_limit_per_minute: int = 20
    metrics_token: SecretStr | None = None
    log_level: str = "INFO"

    @property
    def is_dev(self) -> bool:
        return self.environment in ("development", "local", "demo")


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if not s.is_dev:
        if "dev-only" in s.jwt_secret.get_secret_value() or not s.credential_keys.get_secret_value():
            raise RuntimeError("EIP_JWT_SECRET and EIP_CREDENTIAL_KEYS must be set outside development")
        if s.dev_allowed_hosts:
            raise RuntimeError("EIP_DEV_ALLOWED_HOSTS must be empty outside development")
    return s
