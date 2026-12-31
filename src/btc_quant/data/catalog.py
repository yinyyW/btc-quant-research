"""Dataset metadata and version catalog."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from btc_quant.data.errors import StorageError
from btc_quant.data.schema import SCHEMA_VERSION, DatasetType
from btc_quant.data.storage import DataStorage
from btc_quant.data.types import ensure_utc

VALIDATION_NOT_RUN = "not_validated"


class DatasetMetadata(BaseModel):
    """Metadata contract for one stored dataset partition."""

    dataset_id: str
    dataset_type: DatasetType
    venue: str
    market_type: str
    symbol: str
    frequency: str
    source: str
    start_time: datetime
    end_time: datetime
    record_count: int = Field(ge=0)
    data_version: str
    schema_version: str = SCHEMA_VERSION
    checksum: str
    created_at: datetime
    updated_at: datetime
    validation_status: str = VALIDATION_NOT_RUN
    file_paths: list[str] = Field(default_factory=list)
    raw_file_paths: list[str] = Field(default_factory=list)
    source_endpoints: list[str] = Field(default_factory=list)
    session_ids: list[str] = Field(default_factory=list)
    validation_errors: int = 0
    validation_warnings: int = 0
    validation_report_path: str | None = None

    @field_validator("start_time", "end_time", "created_at", "updated_at", mode="after")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class Catalog:
    """Reads and writes per-dataset metadata JSON files."""

    def __init__(self, storage: DataStorage):
        self.storage = storage
        self.metadata_dir = storage.root / "metadata"

    def metadata_path(self, dataset_id: str) -> Path:
        return self.metadata_dir / f"{dataset_id}.json"

    def load(self, dataset_id: str) -> DatasetMetadata | None:
        path = self.metadata_path(dataset_id)
        if not path.exists():
            return None
        try:
            return DatasetMetadata.model_validate(self.storage.read_json(path))
        except Exception as exc:
            raise StorageError(f"invalid dataset metadata in {path}: {exc}") from exc

    def save(self, metadata: DatasetMetadata) -> Path:
        path = self.metadata_path(metadata.dataset_id)
        self.storage.write_json(path, metadata.model_dump(mode="json"))
        return path

    def list(self) -> list[DatasetMetadata]:
        if not self.metadata_dir.exists():
            return []
        datasets: list[DatasetMetadata] = []
        for path in sorted(self.metadata_dir.glob("*.json")):
            try:
                datasets.append(DatasetMetadata.model_validate(self.storage.read_json(path)))
            except Exception as exc:
                raise StorageError(f"invalid dataset metadata in {path}: {exc}") from exc
        return datasets
