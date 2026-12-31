"""Canonical market-data schemas and dataset identifiers.

The canonical schemas are the contract between the data layer and all later
research modules. Exchange-specific payload layouts never leave the adapters.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any

import pyarrow as pa

from btc_quant.data.types import is_valid_frequency

#: 1.1: K-line event_time is open_time; available_time is close_time.
SCHEMA_VERSION = "1.1"

VENUE_BINANCE = "binance"
MARKET_TYPE_USDM_PERPETUAL = "usdm_perpetual"
FUNDING_FREQUENCY = "event"

_SYMBOL_PATTERN = re.compile(r"^[A-Z0-9]{3,30}$")


class DatasetType(StrEnum):
    BARS = "bars"
    MARK_PRICE = "mark_price"
    INDEX_PRICE = "index_price"
    FUNDING = "funding"


BAR_DATASETS: frozenset[DatasetType] = frozenset(
    {DatasetType.BARS, DatasetType.MARK_PRICE, DatasetType.INDEX_PRICE}
)

_BASE_BAR_COLUMNS = [
    "venue",
    "market_type",
    "symbol",
    "frequency",
    "open_time",
    "close_time",
    "open",
    "high",
    "low",
    "close",
    "event_time",
    "available_time",
    "recorded_time",
]

OHLCV_COLUMNS = [
    "venue",
    "market_type",
    "symbol",
    "frequency",
    "open_time",
    "close_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "quote_volume",
    "trade_count",
    "taker_buy_base_volume",
    "taker_buy_quote_volume",
    "event_time",
    "available_time",
    "recorded_time",
]

PRICE_BAR_COLUMNS = _BASE_BAR_COLUMNS

FUNDING_COLUMNS = [
    "venue",
    "market_type",
    "symbol",
    "funding_time",
    "funding_rate",
    "mark_price",
    "event_time",
    "available_time",
    "recorded_time",
]

COLUMNS_BY_TYPE: dict[DatasetType, list[str]] = {
    DatasetType.BARS: OHLCV_COLUMNS,
    DatasetType.MARK_PRICE: PRICE_BAR_COLUMNS,
    DatasetType.INDEX_PRICE: PRICE_BAR_COLUMNS,
    DatasetType.FUNDING: FUNDING_COLUMNS,
}

KEY_COLUMNS: dict[DatasetType, list[str]] = {
    DatasetType.BARS: ["venue", "market_type", "symbol", "frequency", "open_time"],
    DatasetType.MARK_PRICE: ["venue", "market_type", "symbol", "frequency", "open_time"],
    DatasetType.INDEX_PRICE: ["venue", "market_type", "symbol", "frequency", "open_time"],
    DatasetType.FUNDING: ["venue", "market_type", "symbol", "funding_time"],
}

TIME_COLUMN: dict[DatasetType, str] = {
    DatasetType.BARS: "open_time",
    DatasetType.MARK_PRICE: "open_time",
    DatasetType.INDEX_PRICE: "open_time",
    DatasetType.FUNDING: "funding_time",
}

RAW_COLUMNS = [
    "venue",
    "market_type",
    "dataset_type",
    "symbol",
    "frequency",
    "source",
    "endpoint",
    "request_params",
    "page_index",
    "fetched_at",
    "raw_record",
]


def normalize_symbol(symbol: str) -> str:
    """Canonicalise and validate a trading pair symbol."""
    value = (symbol or "").strip().upper()
    if not _SYMBOL_PATTERN.match(value):
        raise ValueError(
            f"invalid symbol {symbol!r}; expected an uppercase Binance-style pair such as BTCUSDT"
        )
    return value


def canonical_frequency(dataset_type: DatasetType, frequency: str | None) -> str:
    """Return the stored frequency, enforcing dataset-specific rules."""
    if dataset_type == DatasetType.FUNDING:
        if frequency not in (None, "", FUNDING_FREQUENCY):
            raise ValueError(
                "funding is an event dataset and has no Kline interval; omit --interval"
            )
        return FUNDING_FREQUENCY
    if not frequency:
        raise ValueError(f"interval is required for dataset {dataset_type.value!r}")
    if not is_valid_frequency(frequency):
        raise ValueError(f"unsupported interval {frequency!r}")
    return frequency


def make_dataset_id(
    *,
    venue: str,
    market_type: str,
    dataset_type: DatasetType,
    symbol: str,
    frequency: str,
) -> str:
    return f"{venue}.{market_type}.{dataset_type.value}.{symbol}.{frequency}"


def _field(name: str, data_type: pa.DataType, *, nullable: bool = False) -> pa.Field:
    return pa.field(name, data_type, nullable=nullable)


def _string(name: str, *, nullable: bool = False) -> pa.Field:
    return _field(name, pa.string(), nullable=nullable)


def _timestamp(name: str, *, nullable: bool = False) -> pa.Field:
    return _field(name, pa.timestamp("us", tz="UTC"), nullable=nullable)


def _float(name: str) -> pa.Field:
    return _field(name, pa.float64(), nullable=True)


def _int(name: str) -> pa.Field:
    return _field(name, pa.int64(), nullable=True)


def _bar_schema(include_volume: bool) -> pa.Schema:
    fields: list[pa.Field] = [
        _string("venue"),
        _string("market_type"),
        _string("symbol"),
        _string("frequency"),
        _timestamp("open_time"),
        _timestamp("close_time"),
        _float("open"),
        _float("high"),
        _float("low"),
        _float("close"),
    ]
    if include_volume:
        fields.extend(
            [
                _float("volume"),
                _float("quote_volume"),
                _int("trade_count"),
                _float("taker_buy_base_volume"),
                _float("taker_buy_quote_volume"),
            ]
        )
    fields.extend(
        [
            _timestamp("event_time"),
            _timestamp("available_time"),
            _timestamp("recorded_time"),
        ]
    )
    return pa.schema(fields)


_OHLCV_SCHEMA = _bar_schema(include_volume=True)
_PRICE_BAR_SCHEMA = _bar_schema(include_volume=False)
_FUNDING_SCHEMA = pa.schema(
    [
        _string("venue"),
        _string("market_type"),
        _string("symbol"),
        _timestamp("funding_time"),
        _float("funding_rate"),
        _float("mark_price"),
        _timestamp("event_time"),
        _timestamp("available_time"),
        _timestamp("recorded_time"),
    ]
)

PROCESSED_SCHEMAS: dict[DatasetType, pa.Schema] = {
    DatasetType.BARS: _OHLCV_SCHEMA,
    DatasetType.MARK_PRICE: _PRICE_BAR_SCHEMA,
    DatasetType.INDEX_PRICE: _PRICE_BAR_SCHEMA,
    DatasetType.FUNDING: _FUNDING_SCHEMA,
}

RAW_SCHEMA = pa.schema(
    [
        _string("venue"),
        _string("market_type"),
        _string("dataset_type"),
        _string("symbol"),
        _string("frequency"),
        _string("source"),
        _string("endpoint"),
        _string("request_params"),
        _int("page_index"),
        _timestamp("fetched_at"),
        _string("raw_record"),
    ]
)


def schema_for(dataset_type: DatasetType) -> pa.Schema:
    return PROCESSED_SCHEMAS[dataset_type]


def columns_for(dataset_type: DatasetType) -> list[str]:
    return list(COLUMNS_BY_TYPE[dataset_type])


def required_columns(dataset_type: DatasetType) -> list[str]:
    """Columns that must be present for a dataset to be queryable."""
    return columns_for(dataset_type)


def record_key(record: dict[str, Any], dataset_type: DatasetType) -> tuple[Any, ...]:
    return tuple(record[column] for column in KEY_COLUMNS[dataset_type])
