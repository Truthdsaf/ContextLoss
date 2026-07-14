"""Application configuration loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Validated runtime settings for the bot and its integrations."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    telegram_bot_token: SecretStr
    database_url: str = Field(min_length=1)

    openrouter_api_key: SecretStr
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_image_model: str = "google/gemini-3.1-flash-image"
    openrouter_answer_model: str = "google/gemini-3.1-flash-lite"
    image_resolution: str = "1K"
    image_aspect_ratio: str = "1:1"

    min_players: int = Field(default=4, ge=2)
    max_players: int = Field(default=12, ge=2)
    round_timeout_seconds: int = Field(default=90, ge=1)
    host_input_timeout_seconds: int = Field(default=300, ge=1)
    host_review_timeout_seconds: int = Field(default=30, ge=1)
    max_guesses_per_player: int = Field(default=10, ge=1)
    guess_cooldown_seconds: int = Field(default=2, ge=0)

    @field_validator("openrouter_base_url")
    @classmethod
    def normalize_openrouter_base_url(cls, value: str) -> str:
        """Keep endpoint construction independent of a trailing slash in .env."""
        return value.rstrip("/")

    @field_validator("max_players")
    @classmethod
    def validate_player_limits(cls, value: int, info: ValidationInfo) -> int:
        """Reject a configuration whose maximum is smaller than its minimum."""
        min_players = info.data.get("min_players")
        if min_players is not None and value < min_players:
            raise ValueError("MAX_PLAYERS must be greater than or equal to MIN_PLAYERS")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide, immutable settings instance."""
    return Settings()
