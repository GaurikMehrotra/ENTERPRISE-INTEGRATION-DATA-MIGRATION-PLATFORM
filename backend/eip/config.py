"""Application settings (environment variables prefixed with EIP_)."""

from __future__ import annotations

from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _with_driver(url: str, driver: str) -> str:
    """Accept a plain ``postgres://`` / ``postgresql://`` URL (as hosting providers such as Neon give it) and return
    it for the given SQLAlchemy driver. asyncpg spells TLS ``ssl=require`` and knows no ``channel_binding``."""
    parts = urlsplit(url)
    scheme = parts.scheme.split("+")[0]
    if scheme not in ("postgres", "postgresql"):
        return url
    query = dict(parse_qsl(parts.query))
    if driver == "asyncpg":
        if "sslmode" in query:
            query["ssl"] = query.pop("sslmode")
        query.pop("channel_binding", None)
    elif "ssl" in query and "sslmode" not in query:
        query["sslmode"] = query.pop("ssl")
    return urlunsplit((f"postgresql+{driver}", parts.netloc, parts.path, urlencode(query), parts.fragment))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EIP_", env_file=".env", extra="ignore")

    environment: str = "development"
    # App connects as a non-owner role so PostgreSQL row-level security applies.
    database_url: str = "postgresql+asyncpg://eip_app:eip_app_dev@localhost:5432/eip"
    migration_database_url: str = "postgresql+psycopg2://eip:eip_dev@localhost:5432/eip"
    redis_url: str = "redis://localhost:6379/0"
    db_pool_size: int = 10

    jwt_secret: SecretStr = SecretStr("dev-only-change-me-0123456789abcdef0123456789")
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    # Comma-separated Fernet keys; first encrypts, all decrypt (rotation).
    credential_keys: SecretStr = SecretStr("")

    cors_origins: list[str] = ["http://localhost:3000"]
    cookie_secure: bool = False

    # Uploaded files: "local" (directory below) or "database" (PostgreSQL, for hosts with temporary disks).
    storage_backend: str = "local"
    storage_root: str = "./var/storage"
    sqlite_source_root: str = "../sample_data"
    max_upload_mb: int = 50

    # Narrow local-dev exception for SSRF policy: exact host:port pairs only.
    dev_allowed_hosts: list[str] = Field(default_factory=lambda: ["localhost:8100", "127.0.0.1:8100"])
    demo_systems_url: str = "http://localhost:8100"

    worker_concurrency: int = 4
    worker_poll_seconds: float = 1.0
    # When idle, the worker backs off up to this many seconds between queue checks (so a hosted database can
    # sleep). New work in the same process wakes it at once. Equal to worker_poll_seconds = no back-off.
    worker_idle_max_seconds: float = 1.0
    # Hosting with one service: run the worker and the DEMO systems inside the API process.
    run_worker_in_api: bool = False
    embed_demo_systems: bool = False

    # Set to the same random value on the web app (Vercel) and here: only requests carrying it may state the
    # visitor's IP address (used for rate limits and audit); everything else uses the connecting address.
    proxy_secret: SecretStr | None = None
    task_lease_seconds: int = 120
    default_max_concurrent_jobs_per_org: int = 3
    default_max_concurrent_jobs_per_connector: int = 1

    api_rate_limit_per_minute: int = 600
    auth_rate_limit_per_minute: int = 20
    metrics_token: SecretStr | None = None
    log_level: str = "INFO"

    @field_validator("database_url")
    @classmethod
    def _async_url(cls, v: str) -> str:
        return _with_driver(v, "asyncpg")

    @field_validator("migration_database_url")
    @classmethod
    def _migration_url(cls, v: str) -> str:
        return _with_driver(v, "psycopg2")

    @property
    def sync_database_url(self) -> str:
        """The application-role URL for synchronous code (psycopg2)."""
        return _with_driver(self.database_url, "psycopg2")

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
