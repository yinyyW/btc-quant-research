from datetime import UTC, datetime, timedelta

import pytest

from btc_quant.data.schema import (
    DatasetType,
    canonical_frequency,
    make_dataset_id,
    normalize_symbol,
)
from btc_quant.data.types import (
    InvalidTimeError,
    ensure_utc,
    format_utc,
    ms_to_utc,
    parse_utc,
    step_datetime,
    utc_to_ms,
    validate_frequency,
)


def test_parse_utc_accepts_z_and_offsets():
    assert parse_utc("2024-01-01T00:00:00Z") == datetime(2024, 1, 1, tzinfo=UTC)
    assert parse_utc("2024-01-01T08:00:00+08:00") == datetime(2024, 1, 1, tzinfo=UTC)
    assert parse_utc("2024-01-01T00:00:00.123000+00:00") == datetime(
        2024, 1, 1, 0, 0, 0, 123000, tzinfo=UTC
    )


def test_naive_datetime_is_rejected():
    with pytest.raises(InvalidTimeError, match="timezone-aware"):
        parse_utc("2024-01-01T00:00:00")
    with pytest.raises(InvalidTimeError):
        ensure_utc(datetime(2024, 1, 1))


def test_ensure_utc_converts_other_offsets():
    value = ensure_utc(datetime(2024, 1, 1, 8, 0, tzinfo=UTC).astimezone())
    assert value.tzinfo == UTC
    assert format_utc(value).endswith("Z")


def test_millisecond_round_trip():
    moment = datetime(2024, 1, 1, 0, 0, 0, 123000, tzinfo=UTC)
    milliseconds = utc_to_ms(moment)
    assert ms_to_utc(milliseconds) == moment
    assert utc_to_ms(ms_to_utc(milliseconds)) == milliseconds


def test_step_datetime_fixed_and_calendar():
    start = datetime(2024, 1, 1, tzinfo=UTC)
    assert step_datetime(start, "1h") == start + timedelta(hours=1)
    assert step_datetime(start, "1d") == start + timedelta(days=1)
    assert step_datetime(start, "1w") == start + timedelta(days=7)
    january = datetime(2024, 1, 31, tzinfo=UTC)
    assert step_datetime(january, "1M") == datetime(2024, 2, 29, tzinfo=UTC)


def test_frequency_validation():
    assert validate_frequency("1h") == "1h"
    with pytest.raises(ValueError, match="unsupported interval"):
        validate_frequency("2m")


def test_canonical_frequency_rules():
    assert canonical_frequency(DatasetType.BARS, "1h") == "1h"
    assert canonical_frequency(DatasetType.FUNDING, None) == "event"
    assert canonical_frequency(DatasetType.FUNDING, "event") == "event"
    with pytest.raises(ValueError, match="interval is required"):
        canonical_frequency(DatasetType.BARS, None)
    with pytest.raises(ValueError, match="no Kline interval"):
        canonical_frequency(DatasetType.FUNDING, "1h")


def test_symbol_normalization_and_validation():
    assert normalize_symbol(" btcusdt ") == "BTCUSDT"
    with pytest.raises(ValueError, match="invalid symbol"):
        normalize_symbol("BTC-USDT")
    with pytest.raises(ValueError):
        normalize_symbol("")


def test_dataset_id_is_deterministic():
    dataset_id = make_dataset_id(
        venue="binance",
        market_type="usdm_perpetual",
        dataset_type=DatasetType.BARS,
        symbol="BTCUSDT",
        frequency="1h",
    )
    assert dataset_id == "binance.usdm_perpetual.bars.BTCUSDT.1h"
