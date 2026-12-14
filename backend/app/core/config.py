from functools import lru_cache
from typing import Literal, Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET = "development-only-secret-do-not-deploy"  # noqa: S105
DEV_VAPID_KEY = "ZGV2ZWxvcG1lbnQtb25seS12YXBpZC1rZXktMDAwMDA"  # noqa: S105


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

    # Check bounce reports posted to /api/v1/webhooks/email/{sendgrid,mailgun}. Empty switches off.
    sendgrid_public_key: str = ""
    mailgun_signing_key: SecretStr = SecretStr("")

    # Encrypt stored Workday credentials. Put a new key first to rotate; keep the old one after it.
    encryption_keys: list[SecretStr] = [SecretStr(DEV_SECRET)]
    workday_domains: list[str] = ["workday.com", "myworkday.com"]
    # Allowed over plain http outside production, for the mock server.
    workday_mock_hosts: list[str] = ["localhost", "127.0.0.1", "mock-workday"]

    # Identifies us to browser push services. Empty switches push off. Changing it ends every
    # existing push subscription. Create one with: python -m app.cli generate-keys
    vapid_private_key: SecretStr = SecretStr(DEV_VAPID_KEY)
    vapid_contact: str = "mailto:events@example.com"
    push_domains: list[str] = [
        "fcm.googleapis.com",
        "push.services.mozilla.com",
        "notify.windows.com",
        "push.apple.com",
    ]

    # The local model server. Empty switches AI off; everything else keeps working.
    ollama_url: str = "http://localhost:11434"
    ollama_embed_model: str = "nomic-embed-text"
    ollama_chat_model: str = "qwen3:4b"

    # Single sign-on providers on these hosts may use plain http outside production.
    oidc_dev_hosts: list[str] = ["localhost", "127.0.0.1"]

    # Sign-in attempts from one address in 15 minutes. A whole office can share one address.
    sign_in_limit_per_ip: int = 300
    log_format: Literal["text", "json"] = "text"
    # Lets a monitoring system read /api/v1/metrics. Empty switches it off.
    metrics_token: SecretStr = SecretStr("")

    access_token_minutes: int = 15
    session_days: int = 14

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @model_validator(mode="after")
    def check_secrets(self) -> Self:
        if not self.encryption_keys:
            raise ValueError("ENCRYPTION_KEYS must contain at least one key")
        named = [("SECRET_KEY", self.secret_key)]
        named += [("ENCRYPTION_KEYS", key) for key in self.encryption_keys]
        for name, key in named:
            value = key.get_secret_value()
            if len(value) < 32:
                raise ValueError(f"{name} must be at least 32 characters")
            if self.is_production and value == DEV_SECRET:
                raise ValueError(f"Set {name} to a private random value in production")
        if self.is_production and self.vapid_private_key.get_secret_value() == DEV_VAPID_KEY:
            raise ValueError("Set VAPID_PRIVATE_KEY, or leave it empty to switch push off")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
