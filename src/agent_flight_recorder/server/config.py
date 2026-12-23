"""Settings, read from environment variables that start with AFR_."""

from decimal import Decimal
from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_KEY_LENGTH = 16


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AFR_")

    database_url: str
    ingest_key: SecretStr
    read_key: SecretStr
    signature_key: SecretStr

    database_pool_size: int = Field(default=8, ge=1, le=100)
    database_timeout_s: float = Field(default=5, gt=0)
    max_body_bytes: int = Field(default=4_000_000, ge=1024)
    max_concurrent_ingest: int = Field(default=16, ge=0)
    retention_days: int = Field(default=30, ge=1)

    budget_cost_usd: Decimal = Field(default=Decimal("0.50"), gt=0)
    budget_tokens: int = Field(default=100_000, gt=0)
    budget_steps: int = Field(default=50, gt=0)

    price_table: Path | None = None
    web_dir: Path | None = None

    @field_validator("ingest_key", "read_key", "signature_key")
    @classmethod
    def _long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < MIN_KEY_LENGTH:
            raise ValueError(f"key must have at least {MIN_KEY_LENGTH} characters")
        return value

    @model_validator(mode="after")
    def _separate_keys(self) -> "Settings":
        if self.ingest_key.get_secret_value() == self.read_key.get_secret_value():
            raise ValueError("ingest_key and read_key must differ")
        return self
