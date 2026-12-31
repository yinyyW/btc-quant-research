from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from btc_quant.data.errors import NormalizationError
from btc_quant.data.normalizer import (
    build_funding_record,
    build_ohlcv_record,
    build_price_bar_record,
    canonical_checksum,
    merge_frames,
    records_to_frame,
    time_bounds,
)
from btc_quant.data.schema import DatasetType, columns_for

BASE = datetime(2024, 1, 1, tzinfo=UTC)
RECORDED = datetime(2024, 2, 1, tzinfo=UTC)


def ohlcv_record(
    hour: int,
    *,
    close: float = 100.0,
    volume: float = 1000.0,
    recorded_time: datetime = RECORDED,
) -> dict:
    open_time = BASE + timedelta(hours=hour)
    return build_ohlcv_record(
        venue="binance",
        market_type="usdm_perpetual",
        symbol="BTCUSDT",
        frequency="1h",
        open_time=open_time,
        close_time=open_time + timedelta(hours=1),
        open_price=close - 1,
        high=close + 2,
        low=close - 3,
        close=close,
        volume=volume,
        quote_volume=volume * close,
        trade_count=10,
        taker_buy_base_volume=volume * 0.4,
        taker_buy_quote_volume=volume * 0.4 * close,
        recorded_time=recorded_time,
    )


def test_builders_set_time_semantics():
    bar = ohlcv_record(0)
    assert bar["open_time"] == BASE
    assert bar["close_time"] == BASE + timedelta(hours=1)
    assert bar["event_time"] == bar["open_time"]
    assert bar["available_time"] == bar["close_time"]
    assert bar["event_time"] != bar["available_time"]
    assert bar["recorded_time"] == RECORDED

    price_bar = build_price_bar_record(
        venue="binance",
        market_type="usdm_perpetual",
        symbol="BTCUSDT",
        frequency="1h",
        open_time=BASE,
        close_time=BASE + timedelta(hours=1),
        open_price=1,
        high=2,
        low=0.5,
        close=1.5,
        recorded_time=RECORDED,
    )
    assert "volume" not in price_bar
    assert price_bar["event_time"] == price_bar["open_time"]
    assert price_bar["available_time"] == price_bar["close_time"]

    funding = build_funding_record(
        venue="binance",
        market_type="usdm_perpetual",
        symbol="BTCUSDT",
        funding_time=BASE,
        funding_rate=0.0001,
        mark_price=40000,
        recorded_time=RECORDED,
    )
    assert funding["event_time"] == BASE
    assert funding["available_time"] == BASE
    assert funding["recorded_time"] == RECORDED
    assert funding["recorded_time"] > funding["available_time"]


def test_records_to_frame_is_typed_and_utc():
    frame = records_to_frame([ohlcv_record(0), ohlcv_record(1)], DatasetType.BARS)
    assert list(frame.columns) == columns_for(DatasetType.BARS)
    assert frame["open_time"].dt.tz is not None
    assert str(frame["open_time"].dt.tz) == "UTC"
    assert pd.api.types.is_float_dtype(frame["close"])
    assert pd.api.types.is_integer_dtype(frame["trade_count"])
    assert time_bounds(frame, DatasetType.BARS) == (
        BASE,
        BASE + timedelta(hours=1),
    )


def test_empty_records_produce_typed_empty_frame():
    frame = records_to_frame([], DatasetType.BARS)
    assert frame.empty
    assert list(frame.columns) == columns_for(DatasetType.BARS)


def test_merge_deduplicates_within_new_data_and_against_existing():
    existing = records_to_frame([ohlcv_record(0), ohlcv_record(1)], DatasetType.BARS)
    new = records_to_frame(
        [
            ohlcv_record(1, recorded_time=RECORDED + timedelta(hours=1)),
            ohlcv_record(2),
            ohlcv_record(2),
        ],
        DatasetType.BARS,
    )
    result = merge_frames(existing, new, DatasetType.BARS)
    assert result.added == 1
    assert result.duplicates == 1
    assert result.internal_duplicates == 1
    assert result.conflicts == 0
    assert len(result.frame) == 3
    assert list(result.frame["open_time"].sort_values()) == [
        BASE,
        BASE + timedelta(hours=1),
        BASE + timedelta(hours=2),
    ]


def test_existing_version_wins_on_conflict():
    existing = records_to_frame([ohlcv_record(0, close=100.0)], DatasetType.BARS)
    new = records_to_frame([ohlcv_record(0, close=999.0)], DatasetType.BARS)
    result = merge_frames(existing, new, DatasetType.BARS)
    assert result.added == 0
    assert result.duplicates == 1
    assert result.conflicts == 1
    assert result.frame.iloc[0]["close"] == 100.0
    assert result.conflict_examples[0]["key"]["open_time"].startswith("2024-01-01T00:00:00")


def test_existing_duplicate_rows_are_reported_and_collapsed():
    duplicated = pd.concat(
        [
            records_to_frame([ohlcv_record(0)], DatasetType.BARS),
            records_to_frame([ohlcv_record(0)], DatasetType.BARS),
        ],
        ignore_index=True,
    )
    result = merge_frames(duplicated, records_to_frame([], DatasetType.BARS), DatasetType.BARS)
    assert result.existing_duplicates == 1
    assert len(result.frame) == 1


def test_checksum_is_order_independent_and_content_sensitive():
    frame = records_to_frame([ohlcv_record(0), ohlcv_record(1)], DatasetType.BARS)
    reversed_frame = frame.iloc[::-1].reset_index(drop=True)
    assert canonical_checksum(frame, DatasetType.BARS) == canonical_checksum(
        reversed_frame, DatasetType.BARS
    )
    changed = records_to_frame([ohlcv_record(0), ohlcv_record(1, close=101.0)], DatasetType.BARS)
    assert canonical_checksum(frame, DatasetType.BARS) != canonical_checksum(
        changed, DatasetType.BARS
    )


def test_merge_rejects_frames_missing_canonical_columns():
    broken = pd.DataFrame({"open_time": [BASE]})
    with pytest.raises(NormalizationError, match="missing canonical columns"):
        merge_frames(
            broken, records_to_frame([ohlcv_record(0)], DatasetType.BARS), DatasetType.BARS
        )
