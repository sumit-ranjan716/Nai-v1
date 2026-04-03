from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    wa_access_token: str = Field(default="", alias="WA_ACCESS_TOKEN")
    wa_phone_number_id: str = Field(default="", alias="WA_PHONE_NUMBER_ID")
    wa_verify_token: str = Field(default="", alias="WA_VERIFY_TOKEN")
    wa_app_secret: str = Field(default="", alias="WA_APP_SECRET")

    together_api_key: str = Field(default="", alias="TOGETHER_API_KEY")
    together_model: str = Field(
        default="meta-llama/Llama-3.1-70B-Instruct",
        alias="TOGETHER_MODEL",
    )

    database_url: str = Field(
        default="postgresql+asyncpg://postgres:password@localhost:5432/nyayamitra",
        alias="DATABASE_URL",
    )

    redis_url: str = Field(default="redis://localhost:6379/0", alias="REDIS_URL")
    celery_broker_url: str = Field(
        default="redis://localhost:6379/1",
        alias="CELERY_BROKER_URL",
    )
    celery_result_backend: str = Field(
        default="redis://localhost:6379/2",
        alias="CELERY_RESULT_BACKEND",
    )

    session_ttl_seconds: int = Field(default=7 * 24 * 3600, alias="SESSION_TTL_SECONDS")
    dedup_ttl_seconds: int = Field(default=300, alias="DEDUP_TTL_SECONDS")

    ai_timeout_seconds: float = Field(default=15.0, alias="AI_TIMEOUT_SECONDS")
    rate_limit_messages_per_day: int = Field(default=20, alias="RATE_LIMIT_MESSAGES_PER_DAY")


@lru_cache
def get_settings() -> Settings:
    return Settings()
