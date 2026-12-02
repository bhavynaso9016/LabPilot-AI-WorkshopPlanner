"""Application configuration loaded from environment variables / .env."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "LabPilot"
    environment: str = "development"

    # Database: SQLite by default, PostgreSQL in docker-compose / cloud.
    database_url: str = "sqlite:///./labpilot.db"

    # Identity management (JWT access tokens).
    jwt_secret: str = Field(default="change-me-in-production-please-32b", min_length=16)
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60

    # Bootstrap admin created on first start (only if no users exist).
    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: str | None = None

    # LLM provider: "offline" (deterministic, no key needed) or "openai" (any OpenAI-compatible API).
    llm_provider: str = "offline"
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"

    # Microsoft Graph integration: "mock" keeps everything local, "live" calls Graph.
    graph_mode: str = "mock"
    graph_tenant_id: str | None = None
    graph_client_id: str | None = None
    graph_client_secret: str | None = None
    graph_calendar_user: str | None = None

    # Optional outbound webhook (e.g. Teams/Slack incoming webhook) for workshop notifications.
    notification_webhook_url: str | None = None

    # Working hours used by the scheduler.
    workday_start_hour: int = 9
    workday_end_hour: int = 17


@lru_cache
def get_settings() -> Settings:
    return Settings()
