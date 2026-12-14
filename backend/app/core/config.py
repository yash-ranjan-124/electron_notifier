from functools import lru_cache
from typing import Literal, Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET = "development-only-secret-do-not-deploy"  # noqa: S105


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    secret_key: SecretStr = SecretStr(DEV_SECRET)
    app_url: str = "http://localhost:5173"
    mongo_url: str = "mongodb://localhost:27017/?directConnection=true"
    mongo_database: str = "event_notifier"
    redis_url: str = "redis://localhost:6379/0"
    cors_origins: list[str] = ["http://localhost:5173"]

    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_tls: Literal["none", "starttls", "tls"] = "none"
    email_from: str = "Event Notifier <events@example.com>"

    access_token_minutes: int = 15
    session_days: int = 14

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @model_validator(mode="after")
    def check_secret(self) -> Self:
        secret = self.secret_key.get_secret_value()
        if len(secret) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters")
        if self.is_production and secret == DEV_SECRET:
            raise ValueError("Set SECRET_KEY to a private random value in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
