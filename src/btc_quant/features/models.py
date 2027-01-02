"""Feature calculation result and persistence metadata models."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pandas as pd
from pydantic import BaseModel, Field, field_validator

from btc_quant.features.schema import FEATURE_SCHEMA_VERSION


class FeatureMetadata(BaseModel):
    """Sidecar metadata for one persisted feature-set version."""

    feature_set_version: str
    symbol: str
    frequency: str
    feature_names: list[str]
    feature_versions: dict[str, str]
    parameters: dict[str, dict[str, Any]]
    input_datasets: list[dict[str, Any]]
    start_time: datetime
    end_time: datetime
    record_count: int = Field(ge=0)
    schema_version: str = FEATURE_SCHEMA_VERSION
    checksum: str
    created_at: datetime
    updated_at: datetime
    file_paths: list[str]

    @field_validator("start_time", "end_time", "created_at", "updated_at")
    @classmethod
    def _require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("feature metadata timestamps must be timezone-aware")
        return value


@dataclass
class FeatureResult:
    """Calculated features plus enough provenance to persist them."""

    symbol: str
    frequency: str
    feature_set_version: str
    frame: pd.DataFrame
    feature_names: list[str]
    feature_versions: dict[str, str]
    parameters: dict[str, dict[str, Any]]
    input_datasets: list[dict[str, Any]]
    metadata: FeatureMetadata | None = None
