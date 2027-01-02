"""Feature Storage: versioned Parquet + metadata + DuckDB query."""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from btc_quant.data.schema import DatasetType, canonical_frequency, normalize_symbol
from btc_quant.data.storage import DataStorage
from btc_quant.data.types import ensure_utc, now_utc, parse_utc
from btc_quant.features.errors import FeatureStorageError
from btc_quant.features.models import FeatureMetadata, FeatureResult
from btc_quant.features.schema import FEATURE_COLUMNS, feature_arrow_schema

_VERSION_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _atomic_parquet_write(path: Path, table: pa.Table) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        pq.write_table(table, temporary, compression="zstd")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


def _coerce_time(value: datetime | str | None, *, name: str) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return parse_utc(value)
        except Exception as exc:
            raise FeatureStorageError(f"{name} must be a timezone-aware UTC time") from exc
    try:
        return ensure_utc(value)
    except Exception as exc:
        raise FeatureStorageError(f"{name} must be a timezone-aware UTC time") from exc


class FeatureStorage:
    """Filesystem and DuckDB access for feature-set versions."""

    def __init__(
        self,
        data_root: str | Path,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.root = Path(data_root).expanduser().resolve()
        self.data_storage = DataStorage(self.root)
        self._clock = clock or now_utc

    def feature_dir(self, symbol: str, frequency: str, feature_set_version: str) -> Path:
        symbol = normalize_symbol(symbol)
        frequency = canonical_frequency(DatasetType.BARS, frequency)
        self._validate_version(feature_set_version)
        return self.root / "research" / "features" / symbol / frequency / feature_set_version

    def parquet_path(self, symbol: str, frequency: str, feature_set_version: str) -> Path:
        return self.feature_dir(symbol, frequency, feature_set_version) / "features.parquet"

    def metadata_path(self, symbol: str, frequency: str, feature_set_version: str) -> Path:
        return self.feature_dir(symbol, frequency, feature_set_version) / "metadata.json"

    @staticmethod
    def _validate_version(feature_set_version: str) -> None:
        if not _VERSION_PATTERN.fullmatch(feature_set_version):
            raise FeatureStorageError(
                f"invalid feature_set_version for a filesystem path: {feature_set_version!r}"
            )

    def write(self, result: FeatureResult) -> FeatureMetadata:
        """Persist a feature result and return its sidecar metadata."""
        if result.frame.empty:
            raise FeatureStorageError("refusing to write an empty feature table")
        symbol = normalize_symbol(result.symbol)
        frequency = canonical_frequency(DatasetType.BARS, result.frequency)
        self._validate_version(result.feature_set_version)
        now = ensure_utc(self._clock())
        parquet_path = self.parquet_path(symbol, frequency, result.feature_set_version)
        metadata_path = self.metadata_path(symbol, frequency, result.feature_set_version)
        created_at = now
        if metadata_path.exists():
            existing = self.load_metadata(symbol, frequency, result.feature_set_version)
            created_at = existing.created_at

        table = pa.Table.from_pandas(
            result.frame[FEATURE_COLUMNS],
            schema=feature_arrow_schema(),
            preserve_index=False,
        )
        parquet_path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_parquet_write(parquet_path, table)

        metadata = FeatureMetadata(
            feature_set_version=result.feature_set_version,
            symbol=symbol,
            frequency=frequency,
            feature_names=list(result.feature_names),
            feature_versions=dict(result.feature_versions),
            parameters=result.parameters,
            input_datasets=result.input_datasets,
            start_time=result.frame["event_time"].min().to_pydatetime(),
            end_time=result.frame["event_time"].max().to_pydatetime(),
            record_count=len(result.frame),
            checksum=self._checksum(result.frame),
            created_at=created_at,
            updated_at=now,
            file_paths=[parquet_path.relative_to(self.root).as_posix()],
        )
        self.data_storage.write_json(metadata_path, metadata.model_dump(mode="json"))
        return metadata

    @staticmethod
    def _checksum(frame: pd.DataFrame) -> str:
        columns = [column for column in FEATURE_COLUMNS if column != "recorded_time"]
        content = (
            frame.sort_values(["event_time", "feature_name"], kind="mergesort")[columns]
            .to_csv(index=False, lineterminator="\n")
            .encode("utf-8")
        )
        return hashlib.sha256(content).hexdigest()

    def _read_metadata_file(self, path: Path) -> FeatureMetadata:
        try:
            payload = self.data_storage.read_json(path)
            return FeatureMetadata.model_validate(payload)
        except Exception as exc:
            raise FeatureStorageError(f"cannot read feature metadata {path}: {exc}") from exc

    def load_metadata(
        self,
        symbol: str,
        frequency: str,
        feature_set_version: str | None = None,
    ) -> FeatureMetadata:
        version = feature_set_version or self.latest_version(symbol, frequency)
        if version is None:
            raise FeatureStorageError(f"no persisted feature set found for {symbol} {frequency}")
        metadata_path = self.metadata_path(symbol, frequency, version)
        if not metadata_path.exists():
            raise FeatureStorageError(f"feature metadata not found: {metadata_path}")
        return self._read_metadata_file(metadata_path)

    def latest_version(self, symbol: str, frequency: str) -> str | None:
        symbol = normalize_symbol(symbol)
        frequency = canonical_frequency(DatasetType.BARS, frequency)
        base = self.root / "research" / "features" / symbol / frequency
        if not base.exists():
            return None
        candidates: list[FeatureMetadata] = []
        for metadata_path in base.glob("*/metadata.json"):
            candidates.append(self._read_metadata_file(metadata_path))
        if not candidates:
            return None
        latest = max(candidates, key=lambda item: (item.updated_at, item.feature_set_version))
        return latest.feature_set_version

    def read_features(
        self,
        symbol: str,
        frequency: str,
        feature_set_version: str | None = None,
    ) -> pd.DataFrame:
        metadata = self.load_metadata(symbol, frequency, feature_set_version)
        path = self.parquet_path(symbol, frequency, metadata.feature_set_version)
        if not path.exists():
            raise FeatureStorageError(f"feature file not found: {path}")
        return pd.read_parquet(path)

    def query(
        self,
        *,
        symbol: str,
        frequency: str,
        feature_set_version: str | None = None,
        feature_names: list[str] | None = None,
        start: datetime | str | None = None,
        end: datetime | str | None = None,
        as_of: datetime | str | None = None,
        limit: int | None = None,
    ) -> pd.DataFrame:
        """Query persisted features with DuckDB.

        ``start`` / ``end`` filter by ``event_time`` (the bar open time), while
        ``as_of`` enforces the point-in-time rule ``available_time <= as_of``.
        """
        symbol = normalize_symbol(symbol)
        frequency = canonical_frequency(DatasetType.BARS, frequency)
        metadata = self.load_metadata(symbol, frequency, feature_set_version)
        parquet_path = self.parquet_path(symbol, frequency, metadata.feature_set_version)
        if not parquet_path.exists():
            raise FeatureStorageError(f"feature file not found: {parquet_path}")
        if limit is not None and limit < 0:
            raise FeatureStorageError("limit must be non-negative")
        start_utc = _coerce_time(start, name="start")
        end_utc = _coerce_time(end, name="end")
        as_of_utc = _coerce_time(as_of, name="as_of")
        if start_utc is not None and end_utc is not None and end_utc <= start_utc:
            raise FeatureStorageError("end must be later than start")

        selected = ", ".join(f'"{column}"' for column in FEATURE_COLUMNS)
        sql = f"SELECT {selected} FROM read_parquet(?) WHERE symbol = ? AND frequency = ?"
        params: list[object] = [str(parquet_path), symbol, frequency]
        if feature_names:
            placeholders = ", ".join("?" for _ in feature_names)
            sql += f" AND feature_name IN ({placeholders})"
            params.extend(feature_names)
        if start_utc is not None:
            sql += " AND event_time >= ?"
            params.append(start_utc)
        if end_utc is not None:
            sql += " AND event_time < ?"
            params.append(end_utc)
        if as_of_utc is not None:
            sql += " AND available_time <= ?"
            params.append(as_of_utc)
        sql += " ORDER BY event_time, feature_name"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)

        connection = duckdb.connect()
        try:
            connection.execute("SET TimeZone = 'UTC'")
            frame = connection.execute(sql, params).df()
        finally:
            connection.close()
        for column in ("event_time", "available_time", "recorded_time"):
            if column in frame.columns:
                frame[column] = pd.to_datetime(frame[column], utc=True)
        return frame[FEATURE_COLUMNS]
