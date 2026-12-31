"""Parquet storage for the Raw and Processed layers.

Layout (relative to the configured data root)::

    raw/<venue>/<market_type>/<dataset_type>/<symbol>/<frequency>/<session_id>/part-0000.parquet
    raw/.../<session_id>/checkpoint.json
    processed/<venue>/<market_type>/<dataset_type>/<symbol>/<frequency>/data.parquet
    metadata/<dataset_id>.json
    metadata/validation/<dataset_id>.json

Raw files are immutable snapshots of API payloads. Processed files are rebuilt
atomically from the merged canonical records.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from btc_quant.data.errors import StorageError
from btc_quant.data.schema import (
    MARKET_TYPE_USDM_PERPETUAL,
    RAW_SCHEMA,
    VENUE_BINANCE,
    DatasetType,
    columns_for,
    make_dataset_id,
    schema_for,
)
from btc_quant.data.types import parse_utc

#: Metadata/checkpoint files are always read and written as UTF-8 JSON.
JSON_ENCODING = "utf-8"


@dataclass(frozen=True)
class DatasetPaths:
    root: Path
    dataset_type: DatasetType
    venue: str
    market_type: str
    symbol: str
    frequency: str
    dataset_id: str
    processed_file: Path
    raw_dir: Path
    metadata_file: Path
    validation_report_file: Path

    @property
    def processed_dir(self) -> Path:
        return self.processed_file.parent

    def session_dir(self, session_id: str) -> Path:
        return self.raw_dir / session_id

    def checkpoint_file(self, session_id: str) -> Path:
        return self.session_dir(session_id) / "checkpoint.json"


def _atomic_write_bytes(path: Path, writer: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        writer(temporary)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


class DataStorage:
    """Filesystem access for raw chunks, processed datasets and checkpoints."""

    def __init__(self, data_root: str | Path):
        self.root = Path(data_root).expanduser().resolve()

    def dataset_paths(
        self,
        *,
        dataset_type: DatasetType,
        symbol: str,
        frequency: str,
        venue: str = VENUE_BINANCE,
        market_type: str = MARKET_TYPE_USDM_PERPETUAL,
    ) -> DatasetPaths:
        dataset_id = make_dataset_id(
            venue=venue,
            market_type=market_type,
            dataset_type=dataset_type,
            symbol=symbol,
            frequency=frequency,
        )
        relative_dir = Path(venue) / market_type / dataset_type.value / symbol / frequency
        processed_file = self.root / "processed" / relative_dir / "data.parquet"
        raw_dir = self.root / "raw" / relative_dir
        metadata_file = self.root / "metadata" / f"{dataset_id}.json"
        validation_report_file = self.root / "metadata" / "validation" / f"{dataset_id}.json"
        return DatasetPaths(
            root=self.root,
            dataset_type=dataset_type,
            venue=venue,
            market_type=market_type,
            symbol=symbol,
            frequency=frequency,
            dataset_id=dataset_id,
            processed_file=processed_file,
            raw_dir=raw_dir,
            metadata_file=metadata_file,
            validation_report_file=validation_report_file,
        )

    def relative(self, path: Path) -> str:
        try:
            return Path(path).resolve().relative_to(self.root).as_posix()
        except ValueError as exc:
            raise StorageError(
                f"path {path} is outside the configured data root {self.root}"
            ) from exc

    def resolve(self, relative_path: str) -> Path:
        return (self.root / relative_path).resolve()

    # ------------------------------------------------------------------ processed
    def read_processed(self, paths: DatasetPaths) -> pd.DataFrame | None:
        if not paths.processed_file.exists():
            return None
        try:
            table = pq.read_table(paths.processed_file)
            frame = table.to_pandas()
        except Exception as exc:  # pragma: no cover - defensive path
            raise StorageError(
                f"cannot read processed dataset {paths.processed_file}: {exc}"
            ) from exc
        expected = columns_for(paths.dataset_type)
        missing = [column for column in expected if column not in frame.columns]
        if missing:
            raise StorageError(
                f"processed dataset {paths.processed_file} is missing columns: {missing}"
            )
        return frame[expected]

    def write_processed(self, paths: DatasetPaths, frame: pd.DataFrame) -> Path:
        columns = columns_for(paths.dataset_type)
        missing = [column for column in columns if column not in frame.columns]
        if missing:
            raise StorageError(f"refusing to write dataset without columns: {missing}")
        table = pa.Table.from_pandas(
            frame[columns], schema=schema_for(paths.dataset_type), preserve_index=False
        )

        def _write(target: Path) -> None:
            pq.write_table(table, target, compression="zstd")

        _atomic_write_bytes(paths.processed_file, _write)
        return paths.processed_file

    # ------------------------------------------------------------------ raw layer
    def write_raw_chunk(
        self,
        paths: DatasetPaths,
        session_id: str,
        chunk_index: int,
        rows: list[dict[str, Any]],
    ) -> Path:
        if not rows:
            raise StorageError("refusing to write an empty raw chunk")
        table = pa.Table.from_pylist(rows, schema=RAW_SCHEMA)
        target = paths.session_dir(session_id) / f"part-{chunk_index:04d}.parquet"
        if target.exists():
            raise StorageError(f"refusing to overwrite existing raw chunk: {target}")

        def _write(temporary: Path) -> None:
            pq.write_table(table, temporary, compression="zstd")

        _atomic_write_bytes(target, _write)
        return target

    def read_raw_chunk(self, path: Path) -> pd.DataFrame:
        return pq.read_table(Path(path)).to_pandas()

    # ------------------------------------------------------------------ checkpoints
    def write_json(self, path: Path, payload: dict[str, Any]) -> None:
        def _write(temporary: Path) -> None:
            temporary.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True),
                encoding=JSON_ENCODING,
            )

        _atomic_write_bytes(path, _write)

    def read_json(self, path: Path) -> dict[str, Any]:
        try:
            return json.loads(path.read_text(encoding=JSON_ENCODING))
        except (OSError, json.JSONDecodeError) as exc:
            raise StorageError(f"cannot read JSON file {path}: {exc}") from exc

    def save_checkpoint(
        self, paths: DatasetPaths, session_id: str, checkpoint: dict[str, Any]
    ) -> Path:
        path = paths.checkpoint_file(session_id)
        self.write_json(path, checkpoint)
        return path

    def find_in_progress_session(self, paths: DatasetPaths) -> tuple[str, dict[str, Any]] | None:
        if not paths.raw_dir.exists():
            return None
        candidates: list[tuple[datetime, str, dict[str, Any]]] = []
        for checkpoint_file in paths.raw_dir.glob("*/checkpoint.json"):
            try:
                checkpoint = self.read_json(checkpoint_file)
            except StorageError:
                continue
            if checkpoint.get("status") != "in_progress":
                continue
            if checkpoint.get("dataset_id") != paths.dataset_id:
                continue
            try:
                updated_at = parse_utc(str(checkpoint.get("updated_at", "")))
            except ValueError:
                updated_at = datetime.min.replace(tzinfo=UTC)
            candidates.append((updated_at, checkpoint_file.parent.name, checkpoint))
        if not candidates:
            return None
        _, session_id, checkpoint = max(candidates, key=lambda item: (item[0], item[1]))
        return session_id, checkpoint
