from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class UserbotSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    api_id: int = Field(validation_alias=AliasChoices("USERBOT_API_ID", "API_ID"))
    api_hash: SecretStr = Field(validation_alias=AliasChoices("USERBOT_API_HASH", "API_HASH"))
    session: SecretStr = Field(default=SecretStr(""), validation_alias="USERBOT_SESSION")
    phone: str = Field(default="", validation_alias=AliasChoices("USERBOT_PHONE", "PHONE"))
    redis_url: str = "redis://localhost:6379/0"
    workdir: str = "data"
    answer_timeout: int = Field(default=30, validation_alias="CALL_ANSWER_TIMEOUT")
    max_call_seconds: int = Field(default=90, validation_alias="CALL_MAX_SECONDS")
    log_level: str = "INFO"
