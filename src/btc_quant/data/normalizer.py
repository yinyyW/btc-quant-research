"""Canonical record construction, merging and checksums.

Adapters are responsible for understanding exchange payloads; this module owns
the canonical shape, deduplication rules and deterministic checksums.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import pandas as pd
import pyarrow as pa

from btc_quant.data.errors import NormalizationError
from btc_quant.data.schema import (
    KEY_COLUMNS,
    TIME_COLUMN,
    DatasetType,
    columns_for,
    schema_for,
)
from btc_quant.data.types import ensure_utc

_NUMERIC_COLUMNS = {
    "open",
    "high",
    "low",
    "close",
    "volume",
    "quote_volume",
    "trade_count",
    "taker_buy_base_volume",
    "taker_buy_quote_volume",
    "funding_rate",
    "mark_price",
}


def _clean_number(value: Any, column: str) -> float | int | None:
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        if column == "trade_count":
            return int(float(value))
        return float(value)
    except (TypeError, ValueError) as exc:
        raise NormalizationError(f"invalid numeric value {value!r} for column {column!r}") from exc


def build_ohlcv_record(
    *,
    venue: str,
    market_type: str,
    symbol: str,
    frequency: str,
    open_time: datetime,
    close_time: datetime,
    open_price: Any,
    high: Any,
    low: Any,
    close: Any,
    volume: Any,
    quote_volume: Any,
    trade_count: Any,
    taker_buy_base_volume: Any,
    taker_buy_quote_volume: Any,
    recorded_time: datetime,
    event_time: datetime | None = None,
    available_time: datetime | None = None,
) -> dict[str, Any]:
    open_utc = ensure_utc(open_time)
    close_utc = ensure_utc(close_time)
    return {
        "venue": venue,
        "market_type": market_type,
        "symbol": symbol,
        "frequency": frequency,
        "open_time": open_utc,
        "close_time": close_utc,
        "open": _clean_number(open_price, "open"),
        "high": _clean_number(high, "high"),
        "low": _clean_number(low, "low"),
        "close": _clean_number(close, "close"),
        "volume": _clean_number(volume, "volume"),
        "quote_volume": _clean_number(quote_volume, "quote_volume"),
        "trade_count": _clean_number(trade_count, "trade_count"),
        "taker_buy_base_volume": _clean_number(taker_buy_base_volume, "taker_buy_base_volume"),
        "taker_buy_quote_volume": _clean_number(taker_buy_quote_volume, "taker_buy_quote_volume"),
        # A bar's canonical event time is the start of its interval; the final
        # OHLC values become available only when the bar closes.
        "event_time": ensure_utc(event_time) if event_time is not None else open_utc,
        "available_time": ensure_utc(available_time) if available_time is not None else close_utc,
        "recorded_time": ensure_utc(recorded_time),
    }


def build_price_bar_record(
    *,
    venue: str,
    market_type: str,
    symbol: str,
    frequency: str,
    open_time: datetime,
    close_time: datetime,
    open_price: Any,
    high: Any,
    low: Any,
    close: Any,
    recorded_time: datetime,
    event_time: datetime | None = None,
    available_time: datetime | None = None,
) -> dict[str, Any]:
    open_utc = ensure_utc(open_time)
    close_utc = ensure_utc(close_time)
    return {
        "venue": venue,
        "market_type": market_type,
        "symbol": symbol,
        "frequency": frequency,
        "open_time": open_utc,
        "close_time": close_utc,
        "open": _clean_number(open_price, "open"),
        "high": _clean_number(high, "high"),
        "low": _clean_number(low, "low"),
        "close": _clean_number(close, "close"),
        "event_time": ensure_utc(event_time) if event_time is not None else open_utc,
        "available_time": ensure_utc(available_time) if available_time is not None else close_utc,
        "recorded_time": ensure_utc(recorded_time),
    }


def build_funding_record(
    *,
    venue: str,
    market_type: str,
    symbol: str,
    funding_time: datetime,
    funding_rate: Any,
    mark_price: Any,
    recorded_time: datetime,
    event_time: datetime | None = None,
    available_time: datetime | None = None,
) -> dict[str, Any]:
    funding_utc = ensure_utc(funding_time)
    return {
        "venue": venue,
        "market_type": market_type,
        "symbol": symbol,
        "funding_time": funding_utc,
        "funding_rate": _clean_number(funding_rate, "funding_rate"),
        "mark_price": _clean_number(mark_price, "mark_price"),
        "event_time": ensure_utc(event_time) if event_time is not None else funding_utc,
        "available_time": ensure_utc(available_time) if available_time is not None else funding_utc,
        "recorded_time": ensure_utc(recorded_time),
    }


def empty_frame(dataset_type: DatasetType) -> pd.DataFrame:
    table = pa.Table.from_pylist([], schema=schema_for(dataset_type))
    return table.to_pandas()


def records_to_frame(records: list[dict[str, Any]], dataset_type: DatasetType) -> pd.DataFrame:
    """Build a canonical, typed DataFrame from normalized record dicts."""
    if not records:
        return empty_frame(dataset_type)
    table = pa.Table.from_pylist(records, schema=schema_for(dataset_type))
    return table.to_pandas()


@dataclass
class MergeResult:
    frame: pd.DataFrame
    added: int
    duplicates: int
    internal_duplicates: int
    existing_duplicates: int
    conflicts: int
    conflict_examples: list[dict[str, Any]] = field(default_factory=list)


def _frame_with_columns(frame: pd.DataFrame, dataset_type: DatasetType) -> pd.DataFrame:
    expected = columns_for(dataset_type)
    if list(frame.columns) == expected:
        return frame
    missing = [column for column in expected if column not in frame.columns]
    if missing:
        raise NormalizationError(
            f"frame is missing canonical columns for {dataset_type.value}: {missing}"
        )
    return frame[expected]


def _json_safe(value: Any) -> Any:
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, float) and pd.isna(value):
        return None
    return value


def _differing_columns(joined: pd.DataFrame, semantic_columns: list[str]) -> pd.Series:
    different = pd.Series(False, index=joined.index)
    for column in semantic_columns:
        old = joined[f"{column}_old"]
        new = joined[f"{column}_new"]
        both_missing = old.isna() & new.isna()
        differs = ~((old == new) | both_missing)
        different = different | differs
    return different


def merge_frames(
    existing: pd.DataFrame | None,
    new: pd.DataFrame,
    dataset_type: DatasetType,
) -> MergeResult:
    """Merge new canonical records into existing ones.

    Duplicate rule: the first stored version of a key wins. New records for an
    existing key are not written into Processed; if their values differ from the
    stored version the mismatch is counted as a conflict and the raw layer keeps
    both versions. This makes repeat downloads deterministic and never silently
    rewrites previously published data.
    """
    columns = columns_for(dataset_type)
    keys = KEY_COLUMNS[dataset_type]
    existing_frame = (
        empty_frame(dataset_type)
        if existing is None
        else _frame_with_columns(existing, dataset_type)
    )
    new_frame = _frame_with_columns(new, dataset_type)

    existing_duplicates = int(existing_frame.duplicated(subset=keys).sum())
    existing_unique = existing_frame.drop_duplicates(subset=keys, keep="first")
    internal_duplicates = int(new_frame.duplicated(subset=keys).sum())
    new_unique = new_frame.drop_duplicates(subset=keys, keep="first")

    if new_unique.empty:
        merged = existing_unique.sort_values(keys).reset_index(drop=True)
        return MergeResult(
            frame=merged[columns],
            added=0,
            duplicates=0,
            internal_duplicates=internal_duplicates,
            existing_duplicates=existing_duplicates,
            conflicts=0,
        )

    if existing_unique.empty:
        merged = new_unique.sort_values(keys).reset_index(drop=True)
        return MergeResult(
            frame=merged[columns],
            added=len(new_unique),
            duplicates=0,
            internal_duplicates=internal_duplicates,
            existing_duplicates=existing_duplicates,
            conflicts=0,
        )

    old = existing_unique.set_index(keys)
    current = new_unique.set_index(keys)
    new_in_existing = current.index.isin(old.index)
    duplicate_count = int(new_in_existing.sum())
    added_count = len(new_unique) - duplicate_count

    conflicts = 0
    examples: list[dict[str, Any]] = []
    if duplicate_count:
        joined = pd.merge(
            old,
            current[new_in_existing],
            left_index=True,
            right_index=True,
            how="inner",
            suffixes=("_old", "_new"),
        )
        semantic_columns = [c for c in columns if c not in keys and c != "recorded_time"]
        different = _differing_columns(joined, semantic_columns)
        conflicts = int(different.sum())
        for key in list(joined.index[different])[:5]:
            row = joined.loc[key]
            example_columns = [
                column
                for column in semantic_columns
                if not (
                    (pd.isna(row[f"{column}_old"]) and pd.isna(row[f"{column}_new"]))
                    or row[f"{column}_old"] == row[f"{column}_new"]
                )
            ]
            key_dict = {name: _json_safe(value) for name, value in zip(keys, key, strict=True)}
            examples.append({"key": key_dict, "columns": example_columns})

    to_add = new_unique[~new_in_existing]
    merged = pd.concat([existing_unique, to_add], ignore_index=True)
    merged = merged.sort_values(keys).reset_index(drop=True)
    return MergeResult(
        frame=merged[columns],
        added=added_count,
        duplicates=duplicate_count,
        internal_duplicates=internal_duplicates,
        existing_duplicates=existing_duplicates,
        conflicts=conflicts,
        conflict_examples=examples,
    )


def canonical_checksum(frame: pd.DataFrame, dataset_type: DatasetType) -> str:
    """SHA-256 of the canonical rows, sorted by key, in a stable CSV form."""
    keys = KEY_COLUMNS[dataset_type]
    columns = columns_for(dataset_type)
    ordered = frame.sort_values(keys)[columns]
    payload = ordered.to_csv(index=False, lineterminator="\n")
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def time_bounds(frame: pd.DataFrame, dataset_type: DatasetType) -> tuple[datetime, datetime]:
    """Return the first and last primary timestamps (open_time / funding_time)."""
    column = TIME_COLUMN[dataset_type]
    if frame.empty:
        raise NormalizationError("cannot compute time bounds of an empty dataset")
    first = pd.Timestamp(frame[column].min())
    last = pd.Timestamp(frame[column].max())
    return first.to_pydatetime(), last.to_pydatetime()
