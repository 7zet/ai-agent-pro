from functools import lru_cache
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    bot_token: SecretStr = Field(validation_alias=AliasChoices("BOT_TOKEN", "TG_BOT_TOKEN"))
    allowed_users: Annotated[list[int], NoDecode] = Field(default_factory=list)

    bot_mode: Literal["polling", "webhook"] = "polling"
    webhook_url: str = ""
    webhook_path: str = "/tg/webhook"
    webhook_secret: SecretStr = SecretStr("")
    webhook_host: str = "0.0.0.0"
    webhook_port: int = 8080

    database_url: str = "postgresql+asyncpg://taskpilot:taskpilot@localhost:5432/taskpilot"
    redis_url: str = "redis://localhost:6379/0"

    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str | None = None
    stt_provider: Literal["openai", "elevenlabs"] = "openai"
    openai_stt_model: str = "whisper-1"

    elevenlabs_api_key: SecretStr = SecretStr("")
    elevenlabs_voice_id: str = ""
    elevenlabs_model: str = "eleven_multilingual_v2"
    elevenlabs_stt_model: str = "scribe_v1"

    calls_enabled: bool = False
    userbot_api_id: int = Field(default=0, validation_alias=AliasChoices("USERBOT_API_ID", "API_ID"))
    userbot_api_hash: SecretStr = Field(
        default=SecretStr(""), validation_alias=AliasChoices("USERBOT_API_HASH", "API_HASH")
    )
    userbot_session: SecretStr = SecretStr("")
    userbot_phone: str = Field(default="", validation_alias=AliasChoices("USERBOT_PHONE", "PHONE"))
    userbot_username: str = ""
    call_retry_minutes: int = 5
    call_max_attempts: int = 3

    default_timezone: str = "Asia/Tashkent"
    default_language: Literal["uz", "ru", "en"] = "uz"

    llm_rate_per_minute: int = 10
    tts_rate_per_hour: int = 30
    agent_history_limit: int = 10
    agent_max_iterations: int = 5
    agent_timeout: float = 60.0

    scheduler_interval: int = 20
    audio_cache_dir: str = "cache/audio"
    log_level: str = "INFO"
    log_json: bool = True

    @field_validator("allowed_users", mode="before")
    @classmethod
    def _split_ids(cls, v: object) -> object:
        if isinstance(v, str):
            return [int(x) for x in v.replace(" ", "").split(",") if x]
        if isinstance(v, int):
            return [v]
        return v

    @property
    def agent_enabled(self) -> bool:
        return bool(self.openai_api_key.get_secret_value())

    @property
    def tts_enabled(self) -> bool:
        return bool(self.elevenlabs_api_key.get_secret_value() and self.elevenlabs_voice_id)


@lru_cache
def get_settings() -> Settings:
    return Settings()
