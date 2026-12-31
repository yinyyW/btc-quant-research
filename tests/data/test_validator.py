from datetime import UTC, datetime, timedelta

import pandas as pd

from btc_quant.data.normalizer import (
    build_funding_record,
    build_ohlcv_record,
    build_price_bar_record,
    records_to_frame,
)
from btc_quant.data.schema import DatasetType
from btc_quant.data.types import step_datetime
from btc_quant.data.validator import check_alignment, evaluate_frame

BASE = datetime(2024, 1, 1, tzinfo=UTC)
RECORDED = datetime(2024, 2, 1, tzinfo=UTC)


def bar_frame(hours: int = 6) -> pd.DataFrame:
    records = []
    for index in range(hours):
        open_time = BASE + timedelta(hours=index)
        close = 100.0 + index
        records.append(
            build_ohlcv_record(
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
                volume=1000.0 + index * 10,
                quote_volume=(1000.0 + index * 10) * close,
                trade_count=10,
                taker_buy_base_volume=(1000.0 + index * 10) * 0.4,
                taker_buy_quote_volume=(1000.0 + index * 10) * 0.4 * close,
                recorded_time=RECORDED,
            )
        )
    return records_to_frame(records, DatasetType.BARS)


def price_frame(hours: int = 6) -> pd.DataFrame:
    records = []
    for index in range(hours):
        open_time = BASE + timedelta(hours=index)
        close = 500.0 + index
        records.append(
            build_price_bar_record(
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
                recorded_time=RECORDED,
            )
        )
    return records_to_frame(records, DatasetType.MARK_PRICE)


def funding_frame(hours: list[int]) -> pd.DataFrame:
    records = [
        build_funding_record(
            venue="binance",
            market_type="usdm_perpetual",
            symbol="BTCUSDT",
            funding_time=BASE + timedelta(hours=hour),
            funding_rate=0.0001,
            mark_price=40000.0,
            recorded_time=RECORDED,
        )
        for hour in hours
    ]
    return records_to_frame(records, DatasetType.FUNDING)


def evaluate(frame: pd.DataFrame, dataset_type: DatasetType = DatasetType.BARS, frequency="1h"):
    return evaluate_frame(
        frame,
        dataset_type=dataset_type,
        frequency=frequency,
        dataset_id="binance.usdm_perpetual.test",
    )


def test_monthly_bars_validate_against_calendar_grid():
    records = []
    open_time = BASE
    monthly_recorded = datetime(2024, 5, 1, tzinfo=UTC)
    for index in range(3):
        close = 100.0 + index
        records.append(
            build_ohlcv_record(
                venue="binance",
                market_type="usdm_perpetual",
                symbol="BTCUSDT",
                frequency="1M",
                open_time=open_time,
                close_time=step_datetime(open_time, "1M"),
                open_price=close - 1,
                high=close + 2,
                low=close - 3,
                close=close,
                volume=1000.0,
                quote_volume=1000.0 * close,
                trade_count=10,
                taker_buy_base_volume=400.0,
                taker_buy_quote_volume=400.0 * close,
                recorded_time=monthly_recorded,
            )
        )
        open_time = step_datetime(open_time, "1M")
    report = evaluate(records_to_frame(records, DatasetType.BARS), DatasetType.BARS, "1M")
    assert report.status == "passed"
    assert report.stats["missing_count"] == 0


def test_clean_bar_dataset_passes():
    report = evaluate(bar_frame())
    assert report.status == "passed"
    assert report.errors == []
    assert report.warnings == []
    assert report.record_count == 6
    assert report.stats["expected_count"] == 6
    assert report.stats["missing_count"] == 0
    assert report.start_time == BASE
    assert report.end_time == BASE + timedelta(hours=5)


def test_missing_bars_are_detected():
    frame = bar_frame().drop(index=2).reset_index(drop=True)
    report = evaluate(frame)
    assert report.status == "failed"
    assert [issue.code for issue in report.errors] == ["missing_bars"]
    assert report.errors[0].count == 1
    assert report.stats["missing_count"] == 1


def test_duplicate_timestamps_are_detected():
    frame = bar_frame()
    frame = pd.concat([frame, frame.iloc[[0]]], ignore_index=True)
    report = evaluate(frame)
    codes = {issue.code for issue in report.errors}
    assert "duplicate_keys" in codes
    assert report.status == "failed"
    duplicate = next(issue for issue in report.errors if issue.code == "duplicate_keys")
    assert duplicate.count == 1


def test_out_of_order_timestamps_are_detected():
    frame = bar_frame().iloc[[1, 0, 2, 3, 4, 5]].reset_index(drop=True)
    report = evaluate(frame)
    codes = {issue.code for issue in report.errors}
    assert "unsorted_timestamps" in codes


def test_ohlc_legality_is_checked():
    frame = bar_frame()
    frame.loc[0, "high"] = 1.0
    report = evaluate(frame)
    assert any(issue.code == "invalid_ohlc" for issue in report.errors)


def test_negative_volume_is_an_error():
    frame = bar_frame()
    frame.loc[0, "volume"] = -1.0
    report = evaluate(frame)
    assert any(issue.code == "invalid_volume" for issue in report.errors)


def test_negative_quote_volume_and_non_finite_taker_volume_are_errors():
    frame = bar_frame()
    frame.loc[0, "quote_volume"] = -1.0
    frame.loc[1, "taker_buy_base_volume"] = float("inf")
    report = evaluate(frame)
    issue = next(issue for issue in report.errors if issue.code == "invalid_volume")
    assert issue.count == 2
    assert issue.details["quote_volume"] == 1
    assert issue.details["taker_buy_base_volume"] == 1


def test_price_jump_is_reported_as_warning():
    frame = bar_frame(3)
    frame.loc[2, ["open", "high", "low", "close"]] = [102.0, 310.0, 101.0, 300.0]
    report = evaluate(frame)
    assert report.status == "warnings"
    assert any(issue.code == "price_jump" for issue in report.warnings)
    assert report.stats["max_abs_return"] > 1.0


def test_volume_spike_and_zero_volume_are_warnings():
    frame = bar_frame()
    frame.loc[0, "volume"] = 1_000_000.0
    report = evaluate(frame)
    assert any(issue.code == "volume_spike" for issue in report.warnings)

    frame = bar_frame()
    frame.loc[0, ["volume", "quote_volume", "taker_buy_base_volume", "taker_buy_quote_volume"]] = 0
    report = evaluate(frame)
    assert any(issue.code == "zero_volume" for issue in report.warnings)


def test_bar_available_time_must_not_precede_close():
    frame = bar_frame()
    frame.loc[0, "available_time"] = frame.loc[0, "open_time"]
    report = evaluate(frame)
    assert any(issue.code == "invalid_time_semantics" for issue in report.errors)


def test_bar_event_time_must_equal_open_time():
    frame = bar_frame()
    frame.loc[0, "event_time"] = frame.loc[0, "close_time"]
    report = evaluate(frame)
    assert any(issue.code == "event_time_mismatch" for issue in report.errors)
    assert report.status == "failed"


def test_funding_event_time_must_equal_funding_time():
    frame = funding_frame([0, 8, 16])
    frame.loc[0, "event_time"] = frame.loc[0, "funding_time"] + pd.Timedelta(hours=1)
    report = evaluate(frame, DatasetType.FUNDING, "event")
    assert any(issue.code == "event_time_mismatch" for issue in report.errors)


def test_naive_or_non_utc_timestamps_are_rejected():
    frame = bar_frame()
    frame["available_time"] = frame["available_time"].dt.tz_localize(None)
    report = evaluate(frame)
    assert any(issue.code == "schema_time_types" for issue in report.errors)
    assert report.status == "failed"


def test_irregular_funding_schedule_is_not_assumed_to_be_8h():
    report = evaluate(funding_frame([0, 8, 16, 24, 28, 32, 36]), DatasetType.FUNDING, "event")
    assert report.status == "passed"
    assert report.errors == []
    assert report.warnings == []


def test_funding_duplicate_and_missing_values():
    frame = funding_frame([0, 8, 16])
    duplicated = pd.concat([frame, frame.iloc[[0]]], ignore_index=True)
    report = evaluate(duplicated, DatasetType.FUNDING, "event")
    assert any(issue.code == "duplicate_keys" for issue in report.errors)

    frame = funding_frame([0, 8, 16])
    frame.loc[0, "mark_price"] = float("nan")
    report = evaluate(frame, DatasetType.FUNDING, "event")
    assert any(issue.code == "missing_values" for issue in report.errors)


def test_funding_rate_extremes_are_flagged():
    frame = funding_frame([0, 8, 16])
    frame.loc[0, "funding_rate"] = 0.2
    report = evaluate(frame, DatasetType.FUNDING, "event")
    assert any(issue.code == "invalid_funding_rate" for issue in report.errors)
    assert any(issue.code == "funding_rate_extreme" for issue in report.warnings)


def test_funding_gap_is_reported_as_warning():
    report = evaluate(funding_frame([0, 8, 16, 24, 72]), DatasetType.FUNDING, "event")
    assert report.status == "warnings"
    assert any(issue.code == "funding_gap" for issue in report.warnings)
    assert report.stats["interval_max_hours"] == 48.0


def test_single_skipped_funding_settlement_is_detected_in_regular_schedule():
    report = evaluate(funding_frame([0, 8, 16, 24, 40, 48]), DatasetType.FUNDING, "event")
    gap = next(issue for issue in report.warnings if issue.code == "funding_gap")
    assert gap.count == 1
    assert gap.examples[0] == "2024-01-02T16:00:00Z"


def test_funding_available_time_must_not_precede_funding_time():
    record = build_funding_record(
        venue="binance",
        market_type="usdm_perpetual",
        symbol="BTCUSDT",
        funding_time=BASE,
        funding_rate=0.0001,
        mark_price=40000.0,
        recorded_time=RECORDED,
        available_time=BASE - timedelta(hours=1),
    )
    frame = records_to_frame([record], DatasetType.FUNDING)
    report = evaluate(frame, DatasetType.FUNDING, "event")
    assert any(issue.code == "invalid_time_semantics" for issue in report.errors)


def test_bar_price_alignment_detects_missing_companion_times():
    primary = bar_frame()
    companion = price_frame().drop(index=3).reset_index(drop=True)
    issues, stats = check_alignment(
        primary,
        companion,
        primary_type=DatasetType.BARS,
        companion_type=DatasetType.MARK_PRICE,
        primary_frequency="1h",
        companion_frequency="1h",
    )
    assert stats["companion_missing_count"] == 1
    assert stats["common_count"] == 5
    assert issues[0].code == "alignment_mismatch"
    assert issues[0].count == 1


def test_bar_funding_alignment_detects_out_of_range_events():
    bars = bar_frame()
    funding = funding_frame([0, 8, 16])
    issues, stats = check_alignment(
        bars,
        funding,
        primary_type=DatasetType.BARS,
        companion_type=DatasetType.FUNDING,
        primary_frequency="1h",
        companion_frequency="event",
    )
    assert stats["funding_events_inside"] == 1
    assert stats["funding_events_outside"] == 2
    assert issues[0].code == "alignment_out_of_range"


def test_alignment_reports_frequency_mismatch():
    issues, _ = check_alignment(
        bar_frame(),
        price_frame(),
        primary_type=DatasetType.BARS,
        companion_type=DatasetType.MARK_PRICE,
        primary_frequency="1h",
        companion_frequency="4h",
    )
    assert issues[0].code == "alignment_frequency_mismatch"
