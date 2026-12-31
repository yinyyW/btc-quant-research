"""Paginated, resumable, incremental market-data download orchestration."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import pandas as pd
from loguru import logger

from btc_quant.data.adapters.base import FetchPage, FetchRequest, MarketDataAdapter
from btc_quant.data.catalog import Catalog, DatasetMetadata
from btc_quant.data.errors import (
    DatasetNotFoundError,
    DownloadError,
    NormalizationError,
    StorageError,
)
from btc_quant.data.normalizer import (
    canonical_checksum,
    merge_frames,
    records_to_frame,
    time_bounds,
)
from btc_quant.data.schema import (
    SCHEMA_VERSION,
    DatasetType,
    canonical_frequency,
    normalize_symbol,
)
from btc_quant.data.storage import DatasetPaths, DataStorage
from btc_quant.data.types import (
    ensure_utc,
    format_utc,
    now_utc,
    parse_utc,
    step_datetime,
)
from btc_quant.data.validator import DataValidator, ValidationReport

_CHECKPOINT_STATUS_IN_PROGRESS = "in_progress"
_CHECKPOINT_STATUS_COMPLETED = "completed"


@dataclass
class DownloadProgress:
    pages_fetched: int
    records_fetched: int
    cursor: datetime
    raw_file: str | None = None


@dataclass
class DownloadResult:
    dataset_id: str
    status: str
    pages_fetched: int = 0
    records_fetched: int = 0
    records_added: int = 0
    records_duplicated: int = 0
    records_internal_duplicates: int = 0
    conflicts: int = 0
    raw_files: list[str] = field(default_factory=list)
    processed_file: str | None = None
    metadata: DatasetMetadata | None = None
    validation: ValidationReport | None = None
    resumed: bool = False


@dataclass
class _SessionResult:
    pages_fetched: int = 0
    records_fetched: int = 0
    records_added: int = 0
    records_duplicated: int = 0
    records_internal_duplicates: int = 0
    conflicts: int = 0
    raw_files: list[str] = field(default_factory=list)
    validation: ValidationReport | None = None


def _extend_unique(existing: list[str], additions: list[str]) -> list[str]:
    result = list(existing)
    seen = set(existing)
    for item in additions:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


class MarketDataDownloader:
    """Downloads raw pages, checkpoints progress and rebuilds Processed data."""

    def __init__(
        self,
        *,
        adapter: MarketDataAdapter,
        storage: DataStorage,
        catalog: Catalog | None = None,
        validator: DataValidator | None = None,
        pages_per_chunk: int = 10,
        clock: Callable[[], datetime] = now_utc,
    ):
        if pages_per_chunk < 1:
            raise ValueError("pages_per_chunk must be at least 1")
        self.adapter = adapter
        self.storage = storage
        self.catalog = catalog or Catalog(storage)
        self.validator = validator or DataValidator(storage, self.catalog)
        self.pages_per_chunk = pages_per_chunk
        self.clock = clock

    # ------------------------------------------------------------------ public API
    def download(
        self,
        *,
        dataset_type: DatasetType,
        symbol: str,
        frequency: str | None = None,
        start: datetime,
        end: datetime,
        incremental: bool = True,
        progress: Callable[[DownloadProgress], None] | None = None,
    ) -> DownloadResult:
        dataset_type = DatasetType(dataset_type)
        canonical = canonical_frequency(dataset_type, frequency)
        symbol = normalize_symbol(symbol)
        start_utc = ensure_utc(start)
        end_utc = ensure_utc(end)
        if end_utc <= start_utc:
            raise ValueError("end must be later than start")
        paths = self.storage.dataset_paths(
            dataset_type=dataset_type,
            symbol=symbol,
            frequency=canonical,
            venue=self.adapter.venue,
            market_type=self.adapter.market_type,
        )

        existing_metadata = self.catalog.load(paths.dataset_id)
        if existing_metadata is not None and existing_metadata.schema_version != SCHEMA_VERSION:
            raise StorageError(
                f"dataset {paths.dataset_id} uses schema_version "
                f"{existing_metadata.schema_version}, but this code expects "
                f"{SCHEMA_VERSION}; rebuild Processed from Raw with "
                "`btc-quant data rebuild` before downloading"
            )

        sessions: list[_SessionResult] = []
        resumed = False
        in_progress = self.storage.find_in_progress_session(paths)
        if in_progress is not None:
            session_id, checkpoint = in_progress
            logger.info(
                "Resuming interrupted download {} session {} ({} page(s) already fetched)",
                paths.dataset_id,
                session_id,
                checkpoint.get("pages_fetched", 0),
            )
            sessions.append(self._execute_session(paths, checkpoint, progress))
            resumed = True

        metadata = self.catalog.load(paths.dataset_id)
        missing_ranges = self._missing_ranges(
            paths,
            metadata,
            start=start_utc,
            end=end_utc,
            incremental=incremental,
        )
        if missing_ranges:
            logger.info(
                "Downloading {} from {} to {} ({} missing range(s), incremental={})",
                paths.dataset_id,
                format_utc(start_utc),
                format_utc(end_utc),
                len(missing_ranges),
                incremental,
            )
            checkpoint = self._new_checkpoint(
                paths,
                dataset_type=dataset_type,
                symbol=symbol,
                frequency=canonical,
                missing_ranges=missing_ranges,
                request_start=start_utc,
                request_end=end_utc,
            )
            sessions.append(self._execute_session(paths, checkpoint, progress))
        else:
            logger.info("Dataset {} already covers the requested range", paths.dataset_id)

        metadata = self.catalog.load(paths.dataset_id)
        total_records_fetched = sum(session.records_fetched for session in sessions)
        if total_records_fetched > 0:
            status = "downloaded"
        elif metadata is not None:
            status = "up_to_date"
        else:
            status = "no_data"

        raw_files: list[str] = []
        for session in sessions:
            raw_files = _extend_unique(raw_files, session.raw_files)

        return DownloadResult(
            dataset_id=paths.dataset_id,
            status=status,
            pages_fetched=sum(session.pages_fetched for session in sessions),
            records_fetched=total_records_fetched,
            records_added=sum(session.records_added for session in sessions),
            records_duplicated=sum(session.records_duplicated for session in sessions),
            records_internal_duplicates=sum(
                session.records_internal_duplicates for session in sessions
            ),
            conflicts=sum(session.conflicts for session in sessions),
            raw_files=raw_files,
            processed_file=(metadata.file_paths[0] if metadata and metadata.file_paths else None),
            metadata=metadata,
            validation=sessions[-1].validation if sessions else None,
            resumed=resumed,
        )

    def rebuild(
        self,
        *,
        dataset_type: DatasetType,
        symbol: str,
        frequency: str | None = None,
    ) -> DownloadResult:
        """Rebuild Processed deterministically from stored Raw chunks.

        No network request is made and Raw is never modified. This is the
        migration path when normalization or schema semantics change.
        """
        dataset_type = DatasetType(dataset_type)
        canonical = canonical_frequency(dataset_type, frequency)
        symbol = normalize_symbol(symbol)
        paths = self.storage.dataset_paths(
            dataset_type=dataset_type,
            symbol=symbol,
            frequency=canonical,
            venue=self.adapter.venue,
            market_type=self.adapter.market_type,
        )
        metadata = self.catalog.load(paths.dataset_id)
        if metadata is None:
            raise DatasetNotFoundError(f"dataset {paths.dataset_id} has not been downloaded yet")
        if not metadata.raw_file_paths:
            raise StorageError(f"dataset {paths.dataset_id} has no raw files to rebuild from")

        new_frame, endpoints = self._normalize_raw_files(paths, metadata.raw_file_paths)
        if new_frame.empty:
            raise StorageError(f"raw files for {paths.dataset_id} produced no finalized records")
        merge = merge_frames(None, new_frame, paths.dataset_type)
        frame = merge.frame
        processed_path = self.storage.write_processed(paths, frame)
        checksum = canonical_checksum(frame, paths.dataset_type)
        start_time, end_time = time_bounds(frame, paths.dataset_type)
        now = ensure_utc(self.clock())
        rebuilt_metadata = DatasetMetadata(
            dataset_id=paths.dataset_id,
            dataset_type=paths.dataset_type,
            venue=metadata.venue,
            market_type=metadata.market_type,
            symbol=metadata.symbol,
            frequency=metadata.frequency,
            source=metadata.source,
            start_time=start_time,
            end_time=end_time,
            record_count=len(frame),
            data_version=checksum[:16],
            schema_version=SCHEMA_VERSION,
            checksum=checksum,
            created_at=metadata.created_at,
            updated_at=now,
            validation_status="not_validated",
            file_paths=[self.storage.relative(processed_path)],
            raw_file_paths=metadata.raw_file_paths,
            source_endpoints=_extend_unique(metadata.source_endpoints, sorted(endpoints)),
            session_ids=metadata.session_ids,
        )
        self.catalog.save(rebuilt_metadata)
        validation = self.validator.validate_dataset(
            dataset_type=paths.dataset_type,
            symbol=paths.symbol,
            frequency=paths.frequency,
            save_report=True,
            update_metadata=True,
            venue=paths.venue,
            market_type=paths.market_type,
        )
        final_metadata = self.catalog.load(paths.dataset_id)
        logger.info(
            "Rebuilt {} from {} raw file(s): {} record(s), schema_version {}, "
            "data_version {}, validation {}",
            paths.dataset_id,
            len(metadata.raw_file_paths),
            len(frame),
            SCHEMA_VERSION,
            checksum[:16],
            validation.status,
        )
        return DownloadResult(
            dataset_id=paths.dataset_id,
            status="rebuilt",
            records_fetched=len(new_frame),
            records_added=len(frame),
            records_duplicated=merge.internal_duplicates,
            records_internal_duplicates=merge.internal_duplicates,
            raw_files=list(metadata.raw_file_paths),
            processed_file=(
                final_metadata.file_paths[0]
                if final_metadata and final_metadata.file_paths
                else self.storage.relative(processed_path)
            ),
            metadata=final_metadata,
            validation=validation,
        )

    # ------------------------------------------------------------------ ranges
    def _missing_ranges(
        self,
        paths: DatasetPaths,
        metadata: DatasetMetadata | None,
        *,
        start: datetime,
        end: datetime,
        incremental: bool,
    ) -> list[tuple[datetime, datetime]]:
        if not incremental or metadata is None:
            return [(start, end)]
        coverage_start = ensure_utc(metadata.start_time)
        if paths.dataset_type == DatasetType.FUNDING:
            coverage_end = ensure_utc(metadata.end_time) + timedelta(milliseconds=1)
        else:
            coverage_end = step_datetime(ensure_utc(metadata.end_time), paths.frequency)
        ranges: list[tuple[datetime, datetime]] = []
        if start < coverage_start:
            left_end = min(end, coverage_start)
            if left_end > start:
                ranges.append((start, left_end))
        if end > coverage_end:
            right_start = max(start, coverage_end)
            if end > right_start:
                ranges.append((right_start, end))
        return ranges

    # ------------------------------------------------------------------ sessions
    def _new_session_id(self) -> str:
        now = ensure_utc(self.clock())
        return f"{now.strftime('%Y%m%dT%H%M%S')}Z-{uuid.uuid4().hex[:8]}"

    def _new_checkpoint(
        self,
        paths: DatasetPaths,
        *,
        dataset_type: DatasetType,
        symbol: str,
        frequency: str,
        missing_ranges: list[tuple[datetime, datetime]],
        request_start: datetime,
        request_end: datetime,
    ) -> dict[str, Any]:
        session_id = self._new_session_id()
        now = format_utc(self.clock())
        checkpoint: dict[str, Any] = {
            "dataset_id": paths.dataset_id,
            "session_id": session_id,
            "status": _CHECKPOINT_STATUS_IN_PROGRESS,
            "dataset_type": dataset_type.value,
            "venue": paths.venue,
            "market_type": paths.market_type,
            "symbol": symbol,
            "frequency": frequency,
            "request_start": format_utc(request_start),
            "request_end": format_utc(request_end),
            "pending_ranges": [
                [format_utc(range_start), format_utc(range_end)]
                for range_start, range_end in missing_ranges
            ],
            "raw_files": [],
            "pages_fetched": 0,
            "records_fetched": 0,
            "created_at": now,
            "updated_at": now,
        }
        self.storage.save_checkpoint(paths, session_id, checkpoint)
        return checkpoint

    def _save_checkpoint(
        self,
        paths: DatasetPaths,
        checkpoint: dict[str, Any],
        *,
        pending_ranges: list[tuple[datetime, datetime]],
        raw_files: list[str],
        pages_fetched: int,
        records_fetched: int,
    ) -> None:
        checkpoint = dict(checkpoint)
        checkpoint.update(
            {
                "pending_ranges": [
                    [format_utc(range_start), format_utc(range_end)]
                    for range_start, range_end in pending_ranges
                ],
                "raw_files": list(raw_files),
                "pages_fetched": pages_fetched,
                "records_fetched": records_fetched,
                "updated_at": format_utc(self.clock()),
            }
        )
        self.storage.save_checkpoint(paths, checkpoint["session_id"], checkpoint)

    def _raw_rows(self, paths: DatasetPaths, pages: list[FetchPage]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for page in pages:
            request_params = json.dumps(
                page.request_params, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            )
            fetched_at = ensure_utc(page.fetched_at)
            for record in page.records:
                rows.append(
                    {
                        "venue": paths.venue,
                        "market_type": paths.market_type,
                        "dataset_type": paths.dataset_type.value,
                        "symbol": paths.symbol,
                        "frequency": paths.frequency,
                        "source": self.adapter.source,
                        "endpoint": page.endpoint,
                        "request_params": request_params,
                        "page_index": page.page_index,
                        "fetched_at": fetched_at,
                        "raw_record": json.dumps(record, ensure_ascii=False, separators=(",", ":")),
                    }
                )
        return rows

    def _execute_session(
        self,
        paths: DatasetPaths,
        checkpoint: dict[str, Any],
        progress: Callable[[DownloadProgress], None] | None,
    ) -> _SessionResult:
        if checkpoint.get("dataset_id") != paths.dataset_id:
            recorded_id = checkpoint.get("dataset_id")
            raise StorageError(
                f"checkpoint dataset {recorded_id} does not match {paths.dataset_id}"
            )
        session_id = str(checkpoint["session_id"])
        dataset_type = DatasetType(checkpoint["dataset_type"])
        symbol = str(checkpoint["symbol"])
        frequency = str(checkpoint["frequency"])
        raw_files = list(checkpoint.get("raw_files", []))
        pages_fetched = int(checkpoint.get("pages_fetched", 0))
        records_fetched = int(checkpoint.get("records_fetched", 0))
        pending: list[tuple[datetime, datetime]] = [
            (parse_utc(item[0]), parse_utc(item[1]))
            for item in checkpoint.get("pending_ranges", [])
        ]

        buffer: list[FetchPage] = []
        # Raw chunks are immutable. Continue after the highest chunk number
        # already present on disk, including chunks left by a crash before the
        # checkpoint update.
        existing_chunk_numbers = [
            int(path.stem.rsplit("-", 1)[-1])
            for path in paths.session_dir(session_id).glob("part-*.parquet")
            if path.stem.rsplit("-", 1)[-1].isdigit()
        ]
        chunk_index = max(existing_chunk_numbers, default=-1) + 1
        while pending:
            range_start, range_end = pending[0]
            fetch_request = FetchRequest(
                dataset_type=dataset_type,
                venue=paths.venue,
                market_type=paths.market_type,
                symbol=symbol,
                frequency=frequency,
                start_time=range_start,
                end_time=range_end,
            )
            cursor = range_start
            while cursor < range_end:
                page = self.adapter.fetch_page(
                    fetch_request, cursor=cursor, page_index=pages_fetched
                )
                pages_fetched += 1
                records_fetched += len(page.records)
                buffer.append(page)

                if page.done or page.next_cursor is None:
                    next_cursor = range_end
                elif page.next_cursor >= range_end:
                    next_cursor = range_end
                else:
                    if page.next_cursor <= cursor:
                        raise DownloadError(
                            f"adapter returned a non-advancing cursor for {paths.dataset_id}: "
                            f"{format_utc(cursor)} -> {format_utc(page.next_cursor)}"
                        )
                    next_cursor = page.next_cursor
                cursor = next_cursor

                should_flush = (
                    len(buffer) >= self.pages_per_chunk or cursor >= range_end or page.done
                )
                if not should_flush:
                    continue

                rows = self._raw_rows(paths, buffer)
                last_raw_file: str | None = None
                if rows:
                    raw_path = self.storage.write_raw_chunk(paths, session_id, chunk_index, rows)
                    chunk_index += 1
                    last_raw_file = self.storage.relative(raw_path)
                    raw_files.append(last_raw_file)
                buffer.clear()
                pending[0] = (cursor, range_end)
                if cursor >= range_end:
                    pending.pop(0)
                self._save_checkpoint(
                    paths,
                    checkpoint,
                    pending_ranges=pending,
                    raw_files=raw_files,
                    pages_fetched=pages_fetched,
                    records_fetched=records_fetched,
                )
                logger.info(
                    "{}: {} page(s), {} raw record(s) fetched, cursor {}",
                    paths.dataset_id,
                    pages_fetched,
                    records_fetched,
                    format_utc(cursor),
                )
                if progress is not None:
                    progress(
                        DownloadProgress(
                            pages_fetched=pages_fetched,
                            records_fetched=records_fetched,
                            cursor=cursor,
                            raw_file=last_raw_file,
                        )
                    )

        checkpoint = dict(checkpoint)
        checkpoint.update(
            {
                "pending_ranges": [],
                "raw_files": raw_files,
                "pages_fetched": pages_fetched,
                "records_fetched": records_fetched,
                "updated_at": format_utc(self.clock()),
            }
        )
        result = self._finalize(paths, checkpoint)
        result.pages_fetched = pages_fetched
        result.records_fetched = records_fetched
        result.raw_files = raw_files
        return result

    # ------------------------------------------------------------------ finalize
    def _normalize_raw_files(
        self, paths: DatasetPaths, raw_files: list[str]
    ) -> tuple[pd.DataFrame, set[str]]:
        records: list[dict[str, Any]] = []
        endpoints: set[str] = set()
        for relative in raw_files:
            raw_path = self.storage.resolve(relative)
            if not raw_path.exists():
                raise StorageError(f"raw chunk referenced by checkpoint is missing: {raw_path}")
            raw_frame = self.storage.read_raw_chunk(raw_path)
            for row in raw_frame.to_dict("records"):
                if row["dataset_type"] != paths.dataset_type.value:
                    raise NormalizationError(
                        f"raw chunk {raw_path} contains dataset_type "
                        f"{row['dataset_type']!r}, expected {paths.dataset_type.value!r}"
                    )
                try:
                    payload = json.loads(row["raw_record"])
                except (TypeError, json.JSONDecodeError) as exc:
                    raise NormalizationError(f"raw chunk {raw_path} contains invalid JSON") from exc
                normalized = self.adapter.normalize_record(
                    payload,
                    dataset_type=paths.dataset_type,
                    symbol=str(row["symbol"]),
                    frequency=str(row["frequency"]),
                    recorded_time=ensure_utc(pd.Timestamp(row["fetched_at"]).to_pydatetime()),
                )
                if normalized is not None:
                    records.append(normalized)
                endpoints.add(str(row["endpoint"]))
        return records_to_frame(records, paths.dataset_type), endpoints

    def _mark_checkpoint_completed(self, paths: DatasetPaths, checkpoint: dict[str, Any]) -> None:
        completed = dict(checkpoint)
        completed.update(
            {
                "status": _CHECKPOINT_STATUS_COMPLETED,
                "pending_ranges": [],
                "updated_at": format_utc(self.clock()),
            }
        )
        self.storage.save_checkpoint(paths, completed["session_id"], completed)

    def _finalize(self, paths: DatasetPaths, checkpoint: dict[str, Any]) -> _SessionResult:
        session_id = str(checkpoint["session_id"])
        raw_files = list(checkpoint.get("raw_files", []))
        records_fetched = int(checkpoint.get("records_fetched", 0))
        result = _SessionResult()

        existing_metadata = self.catalog.load(paths.dataset_id)
        existing_frame = self.storage.read_processed(paths)
        if existing_metadata is not None and existing_frame is None:
            raise StorageError(
                f"metadata for {paths.dataset_id} exists but processed file is missing"
            )

        if records_fetched == 0 and not raw_files:
            self._mark_checkpoint_completed(paths, checkpoint)
            logger.info("{}: adapter returned no data for the requested range", paths.dataset_id)
            return result

        new_frame, endpoints = self._normalize_raw_files(paths, raw_files)
        if existing_frame is None and new_frame.empty:
            self._mark_checkpoint_completed(paths, checkpoint)
            logger.warning(
                "{}: fetched {} raw record(s) but no finalized records were usable",
                paths.dataset_id,
                records_fetched,
            )
            return result

        merge = merge_frames(existing_frame, new_frame, paths.dataset_type)
        merged = merge.frame
        if merged.empty:
            self._mark_checkpoint_completed(paths, checkpoint)
            return result

        result.records_added = merge.added
        result.records_duplicated = merge.duplicates
        result.records_internal_duplicates = merge.internal_duplicates
        result.conflicts = merge.conflicts

        if merge.existing_duplicates:
            logger.warning(
                "{}: removed {} duplicate row(s) from the existing processed dataset",
                paths.dataset_id,
                merge.existing_duplicates,
            )
        if merge.internal_duplicates:
            logger.warning(
                "{}: dropped {} duplicate record(s) inside this download",
                paths.dataset_id,
                merge.internal_duplicates,
            )
        if merge.conflicts:
            logger.warning(
                "{}: {} duplicate key(s) carry different values from the stored version; "
                "the existing Processed record is kept and both raw versions are preserved",
                paths.dataset_id,
                merge.conflicts,
            )
            if merge.conflict_examples:
                logger.warning("conflict examples: {}", merge.conflict_examples)

        processed_path = self.storage.write_processed(paths, merged)
        checksum = canonical_checksum(merged, paths.dataset_type)
        start_time, end_time = time_bounds(merged, paths.dataset_type)
        now = ensure_utc(self.clock())
        metadata = DatasetMetadata(
            dataset_id=paths.dataset_id,
            dataset_type=paths.dataset_type,
            venue=paths.venue,
            market_type=paths.market_type,
            symbol=paths.symbol,
            frequency=paths.frequency,
            source=self.adapter.source,
            start_time=start_time,
            end_time=end_time,
            record_count=len(merged),
            data_version=checksum[:16],
            schema_version=SCHEMA_VERSION,
            checksum=checksum,
            created_at=existing_metadata.created_at if existing_metadata else now,
            updated_at=now,
            validation_status="not_validated",
            file_paths=[self.storage.relative(processed_path)],
            raw_file_paths=_extend_unique(
                existing_metadata.raw_file_paths if existing_metadata else [],
                raw_files,
            ),
            source_endpoints=_extend_unique(
                existing_metadata.source_endpoints if existing_metadata else [],
                sorted(endpoints),
            ),
            session_ids=_extend_unique(
                existing_metadata.session_ids if existing_metadata else [],
                [session_id],
            ),
        )
        self.catalog.save(metadata)

        validation = self.validator.validate_dataset(
            dataset_type=paths.dataset_type,
            symbol=paths.symbol,
            frequency=paths.frequency,
            save_report=True,
            update_metadata=True,
            venue=paths.venue,
            market_type=paths.market_type,
        )
        result.validation = validation

        self._mark_checkpoint_completed(paths, checkpoint)
        logger.info(
            "Downloaded {}: {} raw record(s), {} added, {} duplicate, {} conflict(s), "
            "version {}, validation {}",
            paths.dataset_id,
            records_fetched,
            merge.added,
            merge.duplicates,
            merge.conflicts,
            checksum[:16],
            validation.status,
        )
        return result
