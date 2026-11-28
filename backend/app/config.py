"""Environment configuration and validated runtime settings."""

from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Validated settings loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = Field(default="development")
    app_timezone: str = Field(default="Asia/Bangkok")
    log_level: str = Field(default="INFO")

    database_url: str = Field(
        ...,
        min_length=12,
        description="PostgreSQL connection string (Supabase Transaction Pooler compatible).",
    )
    telegram_bot_token: str = Field(
        ...,
        min_length=10,
        description="Telegram Bot API token from @BotFather.",
    )
    telegram_webhook_secret: str = Field(
        ...,
        min_length=16,
        description="Secret verified against X-Telegram-Bot-Api-Secret-Token header.",
    )
    allowed_telegram_chat_id: int = Field(
        ...,
        description="Single authorized Telegram Chat ID allowed to interact with Mark 1.",
    )
    telegram_dry_run: bool = Field(
        default=False,
        description="If true, logs outbound Telegram payloads instead of calling api.telegram.org.",
    )
    enable_web_sandbox: bool = Field(
        default=True,
        description="Serve interactive Step 1 Web Sandbox UI at `/` for browser testing.",
    )
    gemini_api_key: str = Field(
        default="",
        description="Optional Gemini API key enabling Gemini 2.5 Flash structured parsing.",
    )
    gemini_model: str = Field(
        default="gemini-2.5-flash",
        description="Gemini model used for structured multi-intent parsing.",
    )

    @field_validator("app_timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Invalid IANA timezone: {value}") from exc
        return value

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        allowed_prefixes = ("postgresql://", "postgres://", "sqlite:///")
        if not value.startswith(allowed_prefixes):
            raise ValueError(
                "DATABASE_URL must start with postgresql://, postgres://, or sqlite:///"
            )
        return value

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite:///")

    @property
    def tzinfo(self) -> ZoneInfo:
        return ZoneInfo(self.app_timezone)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime settings instance."""
    return Settings()
