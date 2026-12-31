"""Unified DuckDB/Pandas query interface for canonical market datasets."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd

from btc_quant.data.catalog import Catalog
from btc_quant.data.errors import DatasetNotFoundError, StorageError
from btc_quant.data.schema import (
    FUNDING_FREQUENCY,
    MARKET_TYPE_USDM_PERPETUAL,
    TIME_COLUMN,
    VENUE_BINANCE,
    DatasetType,
    canonical_frequency,
    columns_for,
    normalize_symbol,
)
from btc_quant.data.storage import DataStorage
from btc_quant.data.types import ensure_utc, parse_utc


def _coerce_time(value: datetime | str | None, *, name: str) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        return parse_utc(value)
    try:
        return ensure_utc(value)
    except Exception as exc:
        raise ValueError(f"{name} must be a timezone-aware UTC datetime") from exc


class DataQuery:
    """Query stored Processed datasets through DuckDB and return canonical frames."""

    def __init__(self, storage: DataStorage, catalog: Catalog | None = None):
        self.storage = storage
        self.catalog = catalog or Catalog(storage)

    def query(
        self,
        *,
        symbol: str,
        dataset_type: DatasetType,
        frequency: str | None = None,
        start: datetime | str | None = None,
        end: datetime | str | None = None,
        as_of: datetime | str | None = None,
        venue: str = VENUE_BINANCE,
        market_type: str = MARKET_TYPE_USDM_PERPETUAL,
    ) -> pd.DataFrame:
        """Return canonical rows with primary timestamp in ``[start, end)``.

        ``start`` / ``end`` are event/primary-time filters, not decision-time
        bounds: a Kline whose ``open_time`` is before ``end`` may only become
        available at its ``close_time``. ``as_of`` enforces the point-in-time
        rule ``available_time <= as_of`` and must be supplied by research and
        backtest callers that are simulating a decision at a specific time.
        The returned DataFrame always has timezone-aware UTC columns.
        """
        dataset_type = DatasetType(dataset_type)
        canonical = canonical_frequency(dataset_type, frequency)
        symbol = normalize_symbol(symbol)
        paths = self.storage.dataset_paths(
            dataset_type=dataset_type,
            symbol=symbol,
            frequency=canonical,
            venue=venue,
            market_type=market_type,
        )
        metadata = self.catalog.load(paths.dataset_id)
        if metadata is None or not metadata.file_paths:
            raise DatasetNotFoundError(f"dataset {paths.dataset_id} has not been downloaded yet")
        files = [str(self.storage.resolve(relative)) for relative in metadata.file_paths]
        for file_path in files:
            if not Path(file_path).exists():
                raise StorageError(f"processed file is missing: {file_path}")

        start_utc = _coerce_time(start, name="start")
        end_utc = _coerce_time(end, name="end")
        as_of_utc = _coerce_time(as_of, name="as_of")
        if start_utc is not None and end_utc is not None and end_utc <= start_utc:
            raise ValueError("end must be later than start")

        columns = columns_for(dataset_type)
        selected = ", ".join(f'"{column}"' for column in columns)
        time_column = TIME_COLUMN[dataset_type]
        sql_parts = [
            f"SELECT {selected} FROM read_parquet(?)",
            "WHERE venue = ? AND market_type = ? AND symbol = ?",
        ]
        params: list[object] = [files, venue, market_type, symbol]
        if dataset_type != DatasetType.FUNDING and canonical != FUNDING_FREQUENCY:
            sql_parts.append("AND frequency = ?")
            params.append(canonical)
        if start_utc is not None:
            sql_parts.append(f"AND {time_column} >= ?")
            params.append(start_utc)
        if end_utc is not None:
            sql_parts.append(f"AND {time_column} < ?")
            params.append(end_utc)
        if as_of_utc is not None:
            sql_parts.append("AND available_time <= ?")
            params.append(as_of_utc)
        sql_parts.append(f"ORDER BY {time_column}")
        sql = " ".join(sql_parts)

        connection = duckdb.connect()
        try:
            connection.execute("SET TimeZone = 'UTC'")
            frame = connection.execute(sql, params).df()
        finally:
            connection.close()

        time_columns = [time_column, "event_time", "available_time", "recorded_time"]
        if dataset_type != DatasetType.FUNDING:
            time_columns.append("close_time")
        for column in time_columns:
            if column in frame.columns:
                frame[column] = pd.to_datetime(frame[column], utc=True)
        return frame[columns]
