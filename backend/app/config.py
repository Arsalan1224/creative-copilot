"""All settings, read from environment variables (see .env.example)."""

from datetime import date
from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Vercel refuses requests over 4.5 MB itself, without a message a user could read.
VERCEL_MAX_MB = 4


class Settings(BaseSettings):
    # Blank variables count as unset, so a half-filled .env still works.
    model_config = SettingsConfigDict(env_ignore_empty=True, extra="ignore")

    app_env: str = "local"
    # "Today" for periods such as last month. APP_TODAY fixes the date, for tests and demos.
    app_timezone: str = "Asia/Karachi"
    app_today: date | None = None
    cors_origins: str = "http://localhost:3000"

    database_url: str = "postgresql://copilot:copilot@db:5432/copilot"
    redis_url: str = "redis://redis:6379/0"
    # Job queue. Unset = Redis. On Vercel: vercel:// and vercel-runtime-cache://
    celery_broker_url: str | None = None
    celery_result_backend: str | None = None

    # Both providers can stay configured; this picks which one answers.
    llm_provider: Literal["gemini", "openai_compatible"] = "gemini"

    gemini_api_key: SecretStr | None = None
    gemini_chat_model: str = "gemini-3.5-flash-lite"
    gemini_judge_model: str = "gemini-3.5-flash-lite"
    # Watches uploaded videos, whichever provider answers.
    gemini_video_model: str = "gemini-3.5-flash-lite"
    thinking_level: Literal["minimal", "low", "medium", "high"] = "medium"

    openai_compatible_base_url: str | None = None
    openai_compatible_api_key: SecretStr | None = None
    openai_compatible_chat_model: str | None = None
    openai_compatible_judge_model: str | None = None

    embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = 768

    # Vercel accepts requests up to 4.5 MB, so set 4 there.
    max_upload_mb: int = 10
    max_video_mb: int = 50
    max_video_seconds: int = 180
    # Drops passages that are clearly unrelated. It can not prove that a topic is covered: in our
    # tests real answers scored from 0.65, but some uncovered questions reached 0.69.
    min_similarity: float = 0.61

    # All visitors together: they share one free AI quota.
    chat_turns_per_minute: int = 15
    # A question is 2 to 5 AI requests, and the free plan allows 500 a day. 0 = no limit.
    chat_turns_per_day: int = 150
    chat_turns_per_day_and_visitor: int = 40
    # Files that need processing; a file that is already known costs nothing.
    uploads_per_hour: int = 20
    max_files_per_chat: int = 10
    # All files of all visitors. Keeps a free database from filling up.
    max_stored_mb: int = 300

    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: str = "https://cloud.langfuse.com"

    # Set by Vercel itself.
    vercel: bool = False
    vercel_git_commit_sha: str | None = None

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def max_video_bytes(self) -> int:
        limit = min(self.max_video_mb, VERCEL_MAX_MB) if self.vercel else self.max_video_mb
        return limit * 1024 * 1024

    @property
    def psycopg_url(self) -> str:
        """Plain libpq URL. Some hosts hand out the older postgres:// scheme."""
        return self.database_url.replace("postgres://", "postgresql://", 1)

    @property
    def sqlalchemy_url(self) -> str:
        return self.psycopg_url.replace("postgresql://", "postgresql+psycopg://", 1)

    @property
    def broker_url(self) -> str:
        return self.celery_broker_url or self.redis_url

    @property
    def result_backend_url(self) -> str:
        return self.celery_result_backend or self.redis_url

    @property
    def uses_redis(self) -> bool:
        return self.broker_url.startswith(("redis://", "rediss://"))

    @property
    def chat_model(self) -> str | None:
        if self.llm_provider == "gemini":
            return self.gemini_chat_model
        return self.openai_compatible_chat_model

    @property
    def judge_model(self) -> str | None:
        if self.llm_provider == "gemini":
            return self.gemini_judge_model
        return self.openai_compatible_judge_model or self.openai_compatible_chat_model

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]

    @property
    def tracing_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
