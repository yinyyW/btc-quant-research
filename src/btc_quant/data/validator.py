"""Data-quality validation for canonical market datasets."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from btc_quant.data.catalog import Catalog
from btc_quant.data.errors import (
    DatasetNotFoundError,
    InvalidRequestError,
    StorageError,
)
from btc_quant.data.schema import (
    BAR_DATASETS,
    FUNDING_FREQUENCY,
    KEY_COLUMNS,
    MARKET_TYPE_USDM_PERPETUAL,
    SCHEMA_VERSION,
    TIME_COLUMN,
    VENUE_BINANCE,
    DatasetType,
    canonical_frequency,
    columns_for,
)
from btc_quant.data.storage import DataStorage
from btc_quant.data.types import (
    ensure_utc,
    format_utc,
    frequency_seconds,
    is_valid_frequency,
    now_utc,
)

Severity = Literal["error", "warning"]


@dataclass(frozen=True)
class ValidationThresholds:
    """Tunable anomaly thresholds. Values are documented in DATA_DICTIONARY.md."""

    max_abs_return: float = 0.5
    volume_spike_factor: float = 100.0
    funding_rate_warning: float = 0.01
    funding_rate_error: float = 0.05
    funding_gap_factor: float = 2.0


class ValidationIssue(BaseModel):
    code: str
    severity: Severity
    message: str
    count: int = 0
    examples: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class ValidationReport(BaseModel):
    dataset_id: str
    dataset_type: DatasetType
    schema_version: str = SCHEMA_VERSION
    checked_at: datetime
    record_count: int
    start_time: datetime | None
    end_time: datetime | None
    status: Literal["passed", "warnings", "failed"]
    errors: list[ValidationIssue] = Field(default_factory=list)
    warnings: list[ValidationIssue] = Field(default_factory=list)
    stats: dict[str, Any] = Field(default_factory=dict)


def _issue(
    code: str,
    severity: Severity,
    message: str,
    *,
    count: int = 1,
    examples: Iterable[str] | None = None,
    details: dict[str, Any] | None = None,
) -> ValidationIssue:
    return ValidationIssue(
        code=code,
        severity=severity,
        message=message,
        count=count,
        examples=list(examples or [])[:5],
        details=details or {},
    )


def _status(
    errors: list[ValidationIssue], warnings: list[ValidationIssue]
) -> Literal["passed", "warnings", "failed"]:
    if errors:
        return "failed"
    if warnings:
        return "warnings"
    return "passed"


def _format_times(series: pd.Series, limit: int = 5) -> list[str]:
    values = sorted({pd.Timestamp(value) for value in series.dropna()})
    return [format_utc(value.to_pydatetime()) for value in values[:limit]]


def _format_rows(frame: pd.DataFrame, keys: list[str], limit: int = 5) -> list[str]:
    examples = []
    for _, row in frame.head(limit).iterrows():
        parts = []
        for key in keys:
            value = row[key]
            if isinstance(value, pd.Timestamp):
                value = format_utc(value.to_pydatetime())
            parts.append(f"{key}={value}")
        examples.append(", ".join(parts))
    return examples


def _expected_grid(first: pd.Timestamp, last: pd.Timestamp, frequency: str) -> pd.DatetimeIndex:
    if frequency == "1M":
        return pd.date_range(start=first, end=last, freq=pd.DateOffset(months=1))
    return pd.date_range(
        start=first, end=last, freq=pd.Timedelta(seconds=frequency_seconds(frequency))
    )


def _time_columns(dataset_type: DatasetType) -> list[str]:
    columns = [TIME_COLUMN[dataset_type], "event_time", "available_time", "recorded_time"]
    if dataset_type in BAR_DATASETS:
        columns.append("close_time")
    return columns


def _non_utc_time_columns(frame: pd.DataFrame, columns: list[str]) -> list[str]:
    bad: list[str] = []
    for column in columns:
        series = frame[column]
        if not pd.api.types.is_datetime64_any_dtype(series):
            bad.append(column)
            continue
        tz = series.dt.tz
        if tz is None or str(tz) != "UTC":
            bad.append(column)
    return bad


def evaluate_frame(
    frame: pd.DataFrame,
    *,
    dataset_type: DatasetType,
    frequency: str,
    dataset_id: str,
    checked_at: datetime | None = None,
    thresholds: ValidationThresholds | None = None,
) -> ValidationReport:
    """Validate a canonical dataframe and return a structured report."""
    thresholds = thresholds or ValidationThresholds()
    checked_at = ensure_utc(checked_at or now_utc())
    record_count = int(len(frame))
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []
    stats: dict[str, Any] = {"record_count": record_count}
    start_time: datetime | None = None
    end_time: datetime | None = None

    def finish() -> ValidationReport:
        return ValidationReport(
            dataset_id=dataset_id,
            dataset_type=dataset_type,
            checked_at=checked_at,
            record_count=record_count,
            start_time=start_time,
            end_time=end_time,
            status=_status(errors, warnings),
            errors=errors,
            warnings=warnings,
            stats=stats,
        )

    if record_count == 0:
        errors.append(_issue("empty_dataset", "error", "dataset contains no records", count=0))
        return finish()

    required = columns_for(dataset_type)
    missing_columns = [column for column in required if column not in frame.columns]
    if missing_columns:
        errors.append(
            _issue(
                "schema_missing_columns",
                "error",
                f"missing required columns: {', '.join(missing_columns)}",
                details={"columns": missing_columns},
            )
        )
        return finish()

    work = frame[required].copy()

    bad_time_columns = _non_utc_time_columns(work, _time_columns(dataset_type))
    if bad_time_columns:
        errors.append(
            _issue(
                "schema_time_types",
                "error",
                "time columns must be timezone-aware UTC datetimes; invalid: "
                + ", ".join(bad_time_columns),
                details={"columns": bad_time_columns},
            )
        )
        return finish()

    time_column = TIME_COLUMN[dataset_type]
    times = work[time_column]
    if times.notna().any():
        start_time = times.min().to_pydatetime()
        end_time = times.max().to_pydatetime()
        stats["start_time"] = format_utc(start_time)
        stats["end_time"] = format_utc(end_time)

    null_counts = work.isna().sum()
    null_map = {str(column): int(count) for column, count in null_counts.items() if count > 0}
    if null_map:
        total_nulls = sum(null_map.values())
        errors.append(
            _issue(
                "missing_values",
                "error",
                f"{total_nulls} missing values across required columns",
                count=total_nulls,
                details={"columns": null_map},
            )
        )

    keys = KEY_COLUMNS[dataset_type]
    duplicate_mask = work.duplicated(subset=keys, keep="first")
    if duplicate_mask.any():
        duplicate_rows = work.loc[duplicate_mask]
        errors.append(
            _issue(
                "duplicate_keys",
                "error",
                f"{int(duplicate_mask.sum())} duplicate rows for key {keys}",
                count=int(duplicate_mask.sum()),
                examples=_format_rows(duplicate_rows, keys),
            )
        )

    valid_times = work[time_column].dropna()
    if len(valid_times) > 1:
        diffs = valid_times.reset_index(drop=True).diff().dropna()
        out_of_order = diffs[diffs < pd.Timedelta(0)]
        if not out_of_order.empty:
            errors.append(
                _issue(
                    "unsorted_timestamps",
                    "error",
                    f"{len(out_of_order)} timestamps are out of chronological order",
                    count=len(out_of_order),
                    details={"column": time_column},
                )
            )

    # ---- time semantics -------------------------------------------------
    expected_event_time_column = "open_time" if dataset_type in BAR_DATASETS else "funding_time"
    event_mismatch = (
        work["event_time"].notna()
        & work[time_column].notna()
        & (work["event_time"] != work[time_column])
    )
    if event_mismatch.any():
        errors.append(
            _issue(
                "event_time_mismatch",
                "error",
                f"event_time must equal {expected_event_time_column} for "
                f"{dataset_type.value} records",
                count=int(event_mismatch.sum()),
                examples=_format_times(work.loc[event_mismatch, time_column]),
            )
        )

    if dataset_type in BAR_DATASETS:
        available_before_key = work["available_time"] < work["close_time"]
    else:
        available_before_key = work["available_time"] < work["funding_time"]
    event_after_available = work["event_time"] > work["available_time"]
    recorded_before_available = work["recorded_time"] < work["available_time"]
    temporal_bad = available_before_key | event_after_available | recorded_before_available
    if temporal_bad.any():
        errors.append(
            _issue(
                "invalid_time_semantics",
                "error",
                (
                    "time ordering violated: bar available_time must be >= close_time, "
                    "funding available_time must be >= funding_time, available_time must "
                    "be <= recorded_time, and event_time must be <= available_time"
                ),
                count=int(temporal_bad.sum()),
                examples=_format_times(work.loc[temporal_bad, time_column]),
                details={
                    "available_before_key": int(available_before_key.sum()),
                    "event_after_available": int(event_after_available.sum()),
                    "recorded_before_available": int(recorded_before_available.sum()),
                },
            )
        )

    if dataset_type in BAR_DATASETS:
        _validate_bars(
            work,
            dataset_type=dataset_type,
            frequency=frequency,
            thresholds=thresholds,
            errors=errors,
            warnings=warnings,
            stats=stats,
        )
    else:
        _validate_funding(
            work, thresholds=thresholds, errors=errors, warnings=warnings, stats=stats
        )

    return finish()


def _validate_bars(
    work: pd.DataFrame,
    *,
    dataset_type: DatasetType,
    frequency: str,
    thresholds: ValidationThresholds,
    errors: list[ValidationIssue],
    warnings: list[ValidationIssue],
    stats: dict[str, Any],
) -> None:
    frequency_ok = is_valid_frequency(frequency)
    if not frequency_ok:
        errors.append(_issue("invalid_frequency", "error", f"unsupported interval {frequency!r}"))

    if frequency_ok:
        if frequency == "1M":
            expected_close = work["open_time"] + pd.DateOffset(months=1)
        else:
            expected_close = work["open_time"] + pd.Timedelta(seconds=frequency_seconds(frequency))
        close_mismatch = (work["close_time"] != expected_close) & work["open_time"].notna()
        if close_mismatch.any():
            errors.append(
                _issue(
                    "close_time_mismatch",
                    "error",
                    "close_time is not open_time + one interval for some bars",
                    count=int(close_mismatch.sum()),
                    examples=_format_times(work.loc[close_mismatch, "open_time"]),
                )
            )

        actual = pd.DatetimeIndex(pd.unique(work["open_time"].dropna().sort_values()))
        if len(actual) > 0:
            expected = _expected_grid(actual[0], actual[-1], frequency)
            missing = expected.difference(actual)
            stats["expected_count"] = len(expected)
            stats["missing_count"] = len(missing)
            if len(missing) > 0:
                errors.append(
                    _issue(
                        "missing_bars",
                        "error",
                        f"{len(missing)} expected bars are missing between "
                        f"{format_utc(actual[0].to_pydatetime())} and "
                        f"{format_utc(actual[-1].to_pydatetime())}",
                        count=len(missing),
                        examples=[format_utc(value.to_pydatetime()) for value in missing[:5]],
                    )
                )

    prices = work[["open", "high", "low", "close"]].astype("float64")
    invalid_ohlc = (
        (prices["high"] < prices[["open", "close"]].max(axis=1))
        | (prices["low"] > prices[["open", "close"]].min(axis=1))
        | (prices["high"] < prices["low"])
    )
    if invalid_ohlc.any():
        errors.append(
            _issue(
                "invalid_ohlc",
                "error",
                "OHLC constraints violated (high >= max(open, close), "
                "low <= min(open, close), high >= low)",
                count=int(invalid_ohlc.sum()),
                examples=_format_times(work.loc[invalid_ohlc, "open_time"]),
            )
        )

    bad_price = ((~np.isfinite(prices)).any(axis=1)) | ((prices <= 0).any(axis=1))
    if bad_price.any():
        errors.append(
            _issue(
                "invalid_price",
                "error",
                "prices must be finite and strictly positive",
                count=int(bad_price.sum()),
                examples=_format_times(work.loc[bad_price, "open_time"]),
            )
        )

    max_abs_return = float("nan")
    if dataset_type == DatasetType.BARS:
        volume = work["volume"].astype("float64")
        volume_columns = (
            "volume",
            "quote_volume",
            "taker_buy_base_volume",
            "taker_buy_quote_volume",
        )
        bad_volume_by_column: dict[str, pd.Series] = {}
        for column in volume_columns:
            values = work[column].astype("float64")
            bad_volume_by_column[column] = values.notna() & (~np.isfinite(values) | (values < 0))
        bad_volume = pd.Series(False, index=work.index)
        for mask in bad_volume_by_column.values():
            bad_volume |= mask
        if bad_volume.any():
            errors.append(
                _issue(
                    "invalid_volume",
                    "error",
                    "volume and taker-buy volume fields must be finite and non-negative",
                    count=int(bad_volume.sum()),
                    examples=_format_times(work.loc[bad_volume, "open_time"]),
                    details={
                        column: int(mask.sum()) for column, mask in bad_volume_by_column.items()
                    },
                )
            )

        trade_count = work["trade_count"].astype("float64")
        bad_trade_count = trade_count.notna() & (~np.isfinite(trade_count) | (trade_count < 0))
        if bad_trade_count.any():
            errors.append(
                _issue(
                    "invalid_trade_count",
                    "error",
                    "trade_count must be finite and non-negative",
                    count=int(bad_trade_count.sum()),
                    examples=_format_times(work.loc[bad_trade_count, "open_time"]),
                )
            )

        for column, total_column, label in (
            ("taker_buy_base_volume", "volume", "taker_buy_base_volume"),
            ("taker_buy_quote_volume", "quote_volume", "taker_buy_quote_volume"),
        ):
            taker = work[column].astype("float64")
            total = work[total_column].astype("float64")
            exceeds = taker.notna() & total.notna() & (taker > total + 1e-8)
            if exceeds.any():
                warnings.append(
                    _issue(
                        "taker_buy_exceeds_total",
                        "warning",
                        f"{label} exceeds {total_column} on some bars",
                        count=int(exceeds.sum()),
                        examples=_format_times(work.loc[exceeds, "open_time"]),
                    )
                )

        zero_volume = int((volume == 0).sum())
        if zero_volume:
            warnings.append(
                _issue(
                    "zero_volume",
                    "warning",
                    "bars with zero volume",
                    count=zero_volume,
                    examples=_format_times(work.loc[volume == 0, "open_time"]),
                )
            )

        ordered = work.sort_values("open_time")
        volume_sorted = ordered["volume"].astype("float64")
        median_volume = volume_sorted.median()
        stats["volume_median"] = (
            float(median_volume) if pd.notna(median_volume) and np.isfinite(median_volume) else None
        )
        stats["volume_max"] = float(volume_sorted.max()) if volume_sorted.notna().any() else None
        if pd.notna(median_volume) and median_volume > 0:
            spike = volume_sorted > median_volume * thresholds.volume_spike_factor
            if spike.any():
                warnings.append(
                    _issue(
                        "volume_spike",
                        "warning",
                        f"volume exceeds {thresholds.volume_spike_factor:.0f}x the median",
                        count=int(spike.sum()),
                        examples=_format_times(ordered.loc[spike, "open_time"]),
                    )
                )

        returns = ordered["close"].astype("float64").pct_change(fill_method=None)
        abs_returns = returns.abs().dropna()
        if not abs_returns.empty:
            max_abs_return = float(abs_returns.max())
            stats["max_abs_return"] = max_abs_return
            jumps = returns.abs() > thresholds.max_abs_return
            if jumps.any():
                warnings.append(
                    _issue(
                        "price_jump",
                        "warning",
                        f"absolute close-to-close return exceeds {thresholds.max_abs_return:.1%}",
                        count=int(jumps.sum()),
                        examples=_format_times(ordered.loc[jumps, "open_time"]),
                    )
                )
    else:
        ordered = work.sort_values("open_time")
        close = ordered["close"].astype("float64")
        returns = close.pct_change(fill_method=None)
        abs_returns = returns.abs().dropna()
        if not abs_returns.empty:
            max_abs_return = float(abs_returns.max())
            stats["max_abs_return"] = max_abs_return
            jumps = returns.abs() > thresholds.max_abs_return
            if jumps.any():
                warnings.append(
                    _issue(
                        "price_jump",
                        "warning",
                        f"absolute close-to-close return exceeds {thresholds.max_abs_return:.1%}",
                        count=int(jumps.sum()),
                        examples=_format_times(ordered.loc[jumps, "open_time"]),
                    )
                )

    stats["price_min"] = float(prices.min().min()) if prices.notna().any().any() else None
    stats["price_max"] = float(prices.max().max()) if prices.notna().any().any() else None
    if np.isnan(max_abs_return):
        stats["max_abs_return"] = None


def _validate_funding(
    work: pd.DataFrame,
    *,
    thresholds: ValidationThresholds,
    errors: list[ValidationIssue],
    warnings: list[ValidationIssue],
    stats: dict[str, Any],
) -> None:
    rates = work["funding_rate"].astype("float64")
    stats["funding_rate_min"] = float(rates.min()) if rates.notna().any() else None
    stats["funding_rate_max"] = float(rates.max()) if rates.notna().any() else None
    stats["funding_rate_mean"] = float(rates.mean()) if rates.notna().any() else None

    extreme_error = rates.abs() > thresholds.funding_rate_error
    if extreme_error.any():
        errors.append(
            _issue(
                "invalid_funding_rate",
                "error",
                f"absolute funding rate exceeds {thresholds.funding_rate_error}",
                count=int(extreme_error.sum()),
                examples=_format_times(work.loc[extreme_error, "funding_time"]),
            )
        )
    extreme_warning = rates.abs() > thresholds.funding_rate_warning
    if extreme_warning.any():
        warnings.append(
            _issue(
                "funding_rate_extreme",
                "warning",
                f"absolute funding rate exceeds {thresholds.funding_rate_warning}",
                count=int(extreme_warning.sum()),
                examples=_format_times(work.loc[extreme_warning, "funding_time"]),
            )
        )

    mark_price = work["mark_price"].astype("float64")
    bad_mark = mark_price.notna() & (~np.isfinite(mark_price) | (mark_price <= 0))
    if bad_mark.any():
        errors.append(
            _issue(
                "invalid_mark_price",
                "error",
                "funding mark_price must be finite and strictly positive",
                count=int(bad_mark.sum()),
                examples=_format_times(work.loc[bad_mark, "funding_time"]),
            )
        )

    times = work["funding_time"].dropna().sort_values().reset_index(drop=True)
    if len(times) > 1:
        diffs = times.diff().dropna()
        median = diffs.median()
        stats["interval_median_hours"] = float(median.total_seconds() / 3600)
        stats["interval_max_hours"] = float(diffs.max().total_seconds() / 3600)
        stats["interval_min_hours"] = float(diffs.min().total_seconds() / 3600)
        if median > pd.Timedelta(0):
            gaps = diffs > median * thresholds.funding_gap_factor
            # A regular schedule with exactly one skipped settlement can have an
            # interval of exactly 2x the median. Flag isolated long intervals
            # whose immediate neighbours are both shorter, without assuming a
            # fixed 8h schedule or flagging persistent interval changes.
            values = diffs.to_numpy()
            for index in range(1, len(values) - 1):
                neighbour_max = max(values[index - 1], values[index + 1])
                if values[index] >= thresholds.funding_gap_factor * neighbour_max:
                    gaps.iloc[index] = True
            gap_positions = np.flatnonzero(gaps.to_numpy())
            if len(gap_positions):
                gap_end_times = times.iloc[gap_positions + 1]
                warnings.append(
                    _issue(
                        "funding_gap",
                        "warning",
                        "funding settlement interval is a gap: more than "
                        f"{thresholds.funding_gap_factor:g}x the median interval, "
                        "or an isolated interval at least that multiple of both "
                        "adjacent intervals",
                        count=len(gap_positions),
                        examples=_format_times(gap_end_times),
                    )
                )


def _compare_time_sets(
    primary_times: pd.Series,
    companion_times: pd.Series,
) -> tuple[list[ValidationIssue], dict[str, Any]]:
    issues: list[ValidationIssue] = []
    stats: dict[str, Any] = {}
    primary = pd.DatetimeIndex(pd.unique(primary_times.dropna().sort_values()))
    companion = pd.DatetimeIndex(pd.unique(companion_times.dropna().sort_values()))
    stats["primary_count"] = len(primary)
    stats["companion_count"] = len(companion)
    if len(primary) == 0 or len(companion) == 0:
        issues.append(
            _issue(
                "alignment_empty",
                "warning",
                "alignment check skipped because one dataset has no timestamps",
            )
        )
        return issues, stats

    overlap_start = max(primary[0], companion[0])
    overlap_end = min(primary[-1], companion[-1])
    stats["overlap_start"] = format_utc(overlap_start.to_pydatetime())
    stats["overlap_end"] = format_utc(overlap_end.to_pydatetime())
    if overlap_end < overlap_start:
        stats["common_count"] = 0
        issues.append(
            _issue(
                "alignment_no_overlap",
                "warning",
                "the two datasets have no overlapping time range",
            )
        )
        return issues, stats

    primary_in = primary[(primary >= overlap_start) & (primary <= overlap_end)]
    companion_in = companion[(companion >= overlap_start) & (companion <= overlap_end)]
    common = primary_in.intersection(companion_in)
    primary_only = primary_in.difference(companion_in)
    companion_only = companion_in.difference(primary_in)
    stats["common_count"] = len(common)
    stats["primary_missing_count"] = len(companion_only)
    stats["companion_missing_count"] = len(primary_only)
    if len(primary_only) or len(companion_only):
        issues.append(
            _issue(
                "alignment_mismatch",
                "warning",
                (
                    f"timestamps differ inside the overlap: primary is missing "
                    f"{len(companion_only)} timestamps present in the companion and "
                    f"the companion is missing {len(primary_only)} present in the primary"
                ),
                count=len(primary_only) + len(companion_only),
                examples=[
                    *[format_utc(value.to_pydatetime()) for value in companion_only[:3]],
                    *[format_utc(value.to_pydatetime()) for value in primary_only[:3]],
                ],
            )
        )
    return issues, stats


def check_alignment(
    primary_frame: pd.DataFrame,
    companion_frame: pd.DataFrame,
    *,
    primary_type: DatasetType,
    companion_type: DatasetType,
    primary_frequency: str,
    companion_frequency: str,
    companion_label: str | None = None,
) -> tuple[list[ValidationIssue], dict[str, Any]]:
    """Compare timestamps of two datasets without failing on benign differences."""
    label = companion_label or companion_type.value
    stats: dict[str, Any] = {"companion": label}

    if primary_type in BAR_DATASETS and companion_type in BAR_DATASETS:
        if primary_frequency != companion_frequency:
            return [
                _issue(
                    "alignment_frequency_mismatch",
                    "warning",
                    "alignment check skipped because intervals differ "
                    f"({primary_frequency} vs {companion_frequency})",
                )
            ], stats
        issues, compare_stats = _compare_time_sets(
            primary_frame["open_time"], companion_frame["open_time"]
        )
        stats.update(compare_stats)
        return issues, stats

    if (primary_type in BAR_DATASETS) != (companion_type in BAR_DATASETS):
        if primary_type in BAR_DATASETS:
            bars, funding = primary_frame, companion_frame
        else:
            bars, funding = companion_frame, primary_frame
        bar_start = bars["open_time"].min()
        bar_end = bars["close_time"].max()
        funding_times = funding["funding_time"].dropna().sort_values()
        if pd.isna(bar_start) or pd.isna(bar_end) or funding_times.empty:
            return [
                _issue(
                    "alignment_empty",
                    "warning",
                    "alignment check skipped because one dataset has no timestamps",
                )
            ], stats
        inside = (funding_times >= bar_start) & (funding_times < bar_end)
        outside = ~inside
        stats.update(
            {
                "bar_start": format_utc(bar_start.to_pydatetime()),
                "bar_end": format_utc(bar_end.to_pydatetime()),
                "funding_event_count": int(len(funding_times)),
                "funding_events_inside": int(inside.sum()),
                "funding_events_outside": int(outside.sum()),
            }
        )
        issues: list[ValidationIssue] = []
        if outside.any():
            issues.append(
                _issue(
                    "alignment_out_of_range",
                    "warning",
                    f"{int(outside.sum())} funding events lie outside the bar coverage",
                    count=int(outside.sum()),
                    examples=_format_times(funding_times[outside]),
                )
            )
        if int(inside.sum()) == 0:
            issues.append(
                _issue(
                    "alignment_no_overlap",
                    "warning",
                    "no funding events fall inside the bar coverage",
                )
            )
        return issues, stats

    # Both are funding (or two non-bar event datasets with a funding_time column).
    issues, compare_stats = _compare_time_sets(
        primary_frame["funding_time"], companion_frame["funding_time"]
    )
    stats.update(compare_stats)
    return issues, stats


class DataValidator:
    """Loads a stored dataset, evaluates it and persists the validation result."""

    def __init__(
        self,
        storage: DataStorage,
        catalog: Catalog | None = None,
        *,
        clock: Callable[[], datetime] = now_utc,
        thresholds: ValidationThresholds | None = None,
    ):
        self.storage = storage
        self.catalog = catalog or Catalog(storage)
        self.clock = clock
        self.thresholds = thresholds or ValidationThresholds()

    def validate_dataset(
        self,
        *,
        dataset_type: DatasetType,
        symbol: str,
        frequency: str | None = None,
        align_with: Iterable[DatasetType] = (),
        save_report: bool = True,
        update_metadata: bool = True,
        venue: str = VENUE_BINANCE,
        market_type: str = MARKET_TYPE_USDM_PERPETUAL,
    ) -> ValidationReport:
        canonical = canonical_frequency(dataset_type, frequency)
        paths = self.storage.dataset_paths(
            dataset_type=dataset_type,
            symbol=symbol,
            frequency=canonical,
            venue=venue,
            market_type=market_type,
        )
        metadata = self.catalog.load(paths.dataset_id)
        if metadata is None:
            raise DatasetNotFoundError(f"dataset {paths.dataset_id} has not been downloaded yet")
        frame = self.storage.read_processed(paths)
        if frame is None:
            raise StorageError(
                f"metadata exists but processed file is missing: {paths.processed_file}"
            )

        report = evaluate_frame(
            frame,
            dataset_type=dataset_type,
            frequency=canonical,
            dataset_id=paths.dataset_id,
            checked_at=self.clock(),
            thresholds=self.thresholds,
        )

        seen: set[DatasetType] = set()
        for companion in align_with:
            if companion == dataset_type or companion in seen:
                continue
            seen.add(companion)
            companion_frequency = (
                FUNDING_FREQUENCY if companion == DatasetType.FUNDING else canonical
            )
            if dataset_type == DatasetType.FUNDING:
                raise InvalidRequestError(
                    "aligning a funding dataset with bar datasets requires a bar "
                    "dataset as the primary; validate the bar dataset with "
                    f"--align-with {companion.value} instead"
                )
            companion_paths = self.storage.dataset_paths(
                dataset_type=companion,
                symbol=symbol,
                frequency=companion_frequency,
                venue=venue,
                market_type=market_type,
            )
            companion_metadata = self.catalog.load(companion_paths.dataset_id)
            if companion_metadata is None:
                raise DatasetNotFoundError(
                    f"cannot align with missing dataset {companion_paths.dataset_id}"
                )
            companion_frame = self.storage.read_processed(companion_paths)
            if companion_frame is None:
                raise StorageError(
                    f"metadata exists but processed file is missing: "
                    f"{companion_paths.processed_file}"
                )
            issues, alignment_stats = check_alignment(
                frame,
                companion_frame,
                primary_type=dataset_type,
                companion_type=companion,
                primary_frequency=canonical,
                companion_frequency=companion_frequency,
            )
            report.stats[f"alignment:{companion.value}"] = alignment_stats
            for issue in issues:
                if issue.severity == "error":
                    report.errors.append(issue)
                else:
                    report.warnings.append(issue)
        report.status = _status(report.errors, report.warnings)

        if save_report:
            self.storage.write_json(paths.validation_report_file, report.model_dump(mode="json"))
        if update_metadata:
            metadata.validation_status = report.status
            metadata.validation_errors = sum(issue.count for issue in report.errors)
            metadata.validation_warnings = sum(issue.count for issue in report.warnings)
            if save_report:
                metadata.validation_report_path = self.storage.relative(
                    paths.validation_report_file
                )
            metadata.updated_at = ensure_utc(self.clock())
            self.catalog.save(metadata)
        return report
