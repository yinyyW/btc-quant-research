"""Data-layer configuration."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class DataSettings(BaseSettings):
    """Settings for local market-data storage."""

    model_config = SettingsConfigDict(env_prefix="BTC_QUANT_", extra="ignore")

    data_dir: Path = Path("data")
