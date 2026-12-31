"""End-to-end smoke validation for the initial feature definitions.

The script reads a stored Processed BTCUSDT bar dataset, computes four
reference features (return_1, log_return_1, sma_n, atr_n), verifies formulas,
warm-up rows, availability and independence from future bars, persists the
long-format feature table to Parquet, reloads it and checks a fresh
recomputation from the Processed data.

It is a pre-Phase-2 validation artifact, not the production Feature Engine.
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from btc_quant.data.catalog import Catalog, DatasetMetadata
from btc_quant.data.query import DataQuery
from btc_quant.data.schema import DatasetType, canonical_frequency, normalize_symbol
from btc_quant.data.storage import DataStorage
from btc_quant.data.types import format_utc
from btc_quant.data.validator import ValidationReport, evaluate_frame

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FEATURE_COLUMNS = [
    "symbol",
    "frequency",
    "feature_name",
    "feature_value",
    "parameters",
    "input_datasets",
    "feature_version",
    "event_time",
    "available_time",
    "recorded_time",
]
FEATURE_VERSION = "phase1-smoke-v1"
REFERENCE_CASE_BARS = 4


def _format_ts(value: Any) -> str:
    return format_utc(pd.Timestamp(value).to_pydatetime())


def _relative_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path.resolve())


def _true_range(bars: pd.DataFrame) -> pd.Series:
    high = bars["high"].astype("float64")
    low = bars["low"].astype("float64")
    true_range = pd.Series(np.nan, index=bars.index, dtype="float64")
    if len(bars) > 1:
        previous_close = bars["close"].astype("float64").shift(1)
        parts = [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs(),
        ]
        # TR starts at bar 1: the first bar has no previous close.
        true_range.iloc[1:] = pd.concat(parts, axis=1).max(axis=1).iloc[1:]
    return true_range


def _wilder_atr(true_range: pd.Series, window: int) -> pd.Series:
    if window < 1:
        raise ValueError("ATR window must be at least 1")
    atr = pd.Series(np.nan, index=true_range.index, dtype="float64")
    if len(true_range) <= window:
        return atr
    # TA-Lib convention: seed with the mean of TR_1..TR_n; first value at bar n.
    atr.iloc[window] = true_range.iloc[1 : window + 1].mean()
    for index in range(window + 1, len(true_range)):
        atr.iloc[index] = (atr.iloc[index - 1] * (window - 1) + true_range.iloc[index]) / window
    return atr


def calculate_feature_series(
    bars: pd.DataFrame, sma_window: int, atr_window: int
) -> dict[str, pd.Series]:
    if sma_window < 1:
        raise ValueError("SMA window must be at least 1")
    close = bars["close"].astype("float64")
    previous_close = close.shift(1)
    return {
        "return_1": close / previous_close - 1.0,
        "log_return_1": np.log(close / previous_close),
        f"sma_{sma_window}": close.rolling(window=sma_window, min_periods=sma_window).mean(),
        f"atr_{atr_window}": _wilder_atr(_true_range(bars), atr_window),
    }


def feature_parameters(sma_window: int, atr_window: int) -> dict[str, dict[str, Any]]:
    return {
        "return_1": {
            "price": "close",
            "window": 1,
            "method": "simple_return",
        },
        "log_return_1": {
            "price": "close",
            "window": 1,
            "method": "log_return",
        },
        f"sma_{sma_window}": {
            "price": "close",
            "window": sma_window,
            "min_periods": sma_window,
            "method": "simple_moving_average",
        },
        f"atr_{atr_window}": {
            "high": "high",
            "low": "low",
            "close": "close",
            "window": atr_window,
            "min_periods": atr_window,
            "method": "wilder_atr",
            "true_range": "max(high-low, abs(high-prev_close), abs(low-prev_close)) for t>=1",
            "first_true_range": "undefined (previous close required)",
            "seed": "simple_mean_of_TR_1..TR_n",
        },
    }


def _input_datasets_json(metadata: DatasetMetadata) -> str:
    payload = [
        {
            "dataset_id": metadata.dataset_id,
            "data_version": metadata.data_version,
            "schema_version": metadata.schema_version,
        }
    ]
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def build_feature_table(
    bars: pd.DataFrame,
    series_map: dict[str, pd.Series],
    *,
    symbol: str,
    frequency: str,
    sma_window: int,
    atr_window: int,
    input_datasets: str,
    recorded_time: datetime,
    feature_version: str = FEATURE_VERSION,
) -> pd.DataFrame:
    bars = bars.reset_index(drop=True)
    parameters = feature_parameters(sma_window, atr_window)
    recorded = pd.Timestamp(recorded_time)
    if recorded.tz is None:
        raise ValueError("recorded_time must be timezone-aware")
    parts: list[pd.DataFrame] = []
    for feature_name, values in series_map.items():
        values = pd.Series(values).reset_index(drop=True).astype("float64")
        if len(values) != len(bars):
            raise ValueError(f"feature {feature_name} has {len(values)} rows, expected {len(bars)}")
        parts.append(
            pd.DataFrame(
                {
                    "symbol": symbol,
                    "frequency": frequency,
                    "feature_name": feature_name,
                    "feature_value": values,
                    "parameters": json.dumps(
                        parameters[feature_name], sort_keys=True, separators=(",", ":")
                    ),
                    "input_datasets": input_datasets,
                    "feature_version": feature_version,
                    "event_time": bars["event_time"].reset_index(drop=True),
                    "available_time": bars["available_time"].reset_index(drop=True),
                    "recorded_time": recorded,
                }
            )
        )
    features = pd.concat(parts, ignore_index=True)
    features = features[FEATURE_COLUMNS]
    return features.sort_values(["event_time", "feature_name"]).reset_index(drop=True)


def load_input(
    data_dir: Path, symbol: str, frequency: str
) -> tuple[pd.DataFrame, DatasetMetadata, ValidationReport]:
    storage = DataStorage(data_dir)
    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol=symbol, frequency=frequency)
    metadata = Catalog(storage).load(paths.dataset_id)
    if metadata is None:
        raise RuntimeError(f"dataset {paths.dataset_id} has not been downloaded")
    bars = DataQuery(storage).query(
        symbol=symbol, dataset_type=DatasetType.BARS, frequency=frequency
    )
    if bars.empty:
        raise RuntimeError(f"dataset {paths.dataset_id} is empty")
    bars = bars.reset_index(drop=True)
    validation = evaluate_frame(
        bars,
        dataset_type=DatasetType.BARS,
        frequency=frequency,
        dataset_id=paths.dataset_id,
    )
    if validation.status == "failed":
        codes = [issue.code for issue in validation.errors]
        raise RuntimeError(f"input dataset failed validation: {codes}")
    if not (bars["event_time"] == bars["open_time"]).all():
        raise RuntimeError("input event_time must equal open_time")
    if not (bars["available_time"] == bars["close_time"]).all():
        raise RuntimeError("input available_time must equal close_time")
    if not bars["available_time"].is_monotonic_increasing:
        raise RuntimeError("input available_time must be monotonic")
    return bars, metadata, validation


def _reference_atr_numpy(bars: pd.DataFrame, window: int) -> pd.Series:
    highs = bars["high"].to_numpy(dtype="float64")
    lows = bars["low"].to_numpy(dtype="float64")
    closes = bars["close"].to_numpy(dtype="float64")
    size = len(highs)
    true_range = np.full(size, np.nan, dtype="float64")
    for index in range(1, size):
        true_range[index] = max(
            highs[index] - lows[index],
            abs(highs[index] - closes[index - 1]),
            abs(lows[index] - closes[index - 1]),
        )
    atr = np.full(size, np.nan, dtype="float64")
    if size > window:
        atr[window] = true_range[1 : window + 1].mean()
        for index in range(window + 1, size):
            atr[index] = (atr[index - 1] * (window - 1) + true_range[index]) / window
    return pd.Series(atr, index=bars.index, name=f"atr_{window}")


def run_reference_case() -> dict[str, Any]:
    open_times = pd.date_range("2024-01-01", periods=REFERENCE_CASE_BARS, freq="h", tz="UTC")
    bars = pd.DataFrame(
        {
            "open_time": open_times,
            "close_time": open_times + pd.Timedelta(hours=1),
            "event_time": open_times,
            "available_time": open_times + pd.Timedelta(hours=1),
            "high": [10.0, 11.0, 12.0, 15.0],
            "low": [8.0, 9.0, 10.0, 12.0],
            "close": [9.0, 10.0, 11.0, 14.0],
        }
    )
    features = calculate_feature_series(bars, sma_window=3, atr_window=3)
    expected = {
        "return_1": np.array([np.nan, 1.0 / 9.0, 0.1, 3.0 / 11.0]),
        "log_return_1": np.array(
            [np.nan, math.log(10.0 / 9.0), math.log(11.0 / 10.0), math.log(14.0 / 11.0)]
        ),
        "sma_3": np.array([np.nan, np.nan, 10.0, 35.0 / 3.0]),
        "atr_3": np.array([np.nan, np.nan, np.nan, 8.0 / 3.0]),
    }
    for name, values in expected.items():
        np.testing.assert_allclose(
            features[name].to_numpy(dtype="float64"),
            values,
            rtol=1e-12,
            atol=1e-12,
            equal_nan=True,
        )
    return {
        "passed": True,
        "bars": REFERENCE_CASE_BARS,
        "sma_window": 3,
        "atr_window": 3,
        "first_valid_values": {
            "return_1": 1.0 / 9.0,
            "log_return_1": math.log(10.0 / 9.0),
            "sma_3": 10.0,
            "atr_3": 8.0 / 3.0,
        },
    }


def _max_abs_diff(actual: pd.Series, expected: pd.Series) -> float:
    left = actual.to_numpy(dtype="float64")
    right = expected.to_numpy(dtype="float64")
    diff = np.abs(left - right)
    if np.isnan(diff).all():
        return 0.0
    return float(np.nanmax(diff))


def verify_formula_values(
    series_map: dict[str, pd.Series],
    bars: pd.DataFrame,
    sma_window: int,
    atr_window: int,
) -> dict[str, Any]:
    close = bars["close"].to_numpy(dtype="float64")
    expected_return = np.full(len(close), np.nan, dtype="float64")
    expected_log_return = np.full(len(close), np.nan, dtype="float64")
    if len(close) > 1:
        expected_return[1:] = close[1:] / close[:-1] - 1.0
        expected_log_return[1:] = np.log(close[1:] / close[:-1])
    expected = {
        "return_1": pd.Series(expected_return, index=bars.index),
        "log_return_1": pd.Series(expected_log_return, index=bars.index),
        f"sma_{sma_window}": pd.Series(close, index=bars.index)
        .rolling(window=sma_window, min_periods=sma_window)
        .mean(),
        f"atr_{atr_window}": _reference_atr_numpy(bars, atr_window),
    }
    details: dict[str, Any] = {}
    for name, expected_values in expected.items():
        actual_values = series_map[name]
        np.testing.assert_allclose(
            actual_values.to_numpy(dtype="float64"),
            expected_values.to_numpy(dtype="float64"),
            rtol=1e-12,
            atol=1e-12,
            equal_nan=True,
        )
        details[name] = {
            "passed": True,
            "max_abs_diff": _max_abs_diff(actual_values, expected_values),
        }
    return details


def verify_warmup(
    series_map: dict[str, pd.Series],
    bars: pd.DataFrame,
    sma_window: int,
    atr_window: int,
) -> dict[str, Any]:
    expected_warmup = {
        "return_1": 1,
        "log_return_1": 1,
        f"sma_{sma_window}": sma_window - 1,
        f"atr_{atr_window}": atr_window,
    }
    details: dict[str, Any] = {}
    for name, values in series_map.items():
        warmup = expected_warmup[name]
        if not values.iloc[:warmup].isna().all():
            raise AssertionError(f"{name}: expected {warmup} warm-up NaN row(s)")
        tail = values.iloc[warmup:]
        if tail.isna().any():
            raise AssertionError(f"{name}: unexpected NaN after warm-up")
        if not np.isfinite(tail.to_numpy(dtype="float64")).all():
            raise AssertionError(f"{name}: non-finite feature value after warm-up")
        if warmup >= len(bars):
            raise AssertionError(f"{name}: no valid row after warm-up")
        details[name] = {
            "warmup_rows": warmup,
            "valid_rows": int(tail.size),
            "first_valid_event_time": _format_ts(bars.loc[warmup, "event_time"]),
            "first_valid_available_time": _format_ts(bars.loc[warmup, "available_time"]),
            "first_valid_value": float(values.iloc[warmup]),
            "last_valid_value": float(values.iloc[-1]),
        }
    return details


def _epoch_micros(values: pd.Series) -> np.ndarray:
    naive = values.dt.tz_convert("UTC").dt.tz_localize(None)
    return naive.to_numpy(dtype="datetime64[us]").astype("int64")


def _trailing_max(values: np.ndarray, window: int) -> np.ndarray:
    result = np.full(len(values), np.iinfo(np.int64).min, dtype="int64")
    for index in range(window - 1, len(values)):
        result[index] = values[index - window + 1 : index + 1].max()
    return result


def _availability_violation_counts(
    features: pd.DataFrame,
    bars: pd.DataFrame,
    sma_window: int,
    atr_window: int,
) -> dict[str, dict[str, int]]:
    required_by_name = {
        "return_1": _trailing_max(_epoch_micros(bars["available_time"]), 2),
        "log_return_1": _trailing_max(_epoch_micros(bars["available_time"]), 2),
        f"sma_{sma_window}": _trailing_max(_epoch_micros(bars["available_time"]), sma_window),
        f"atr_{atr_window}": np.maximum.accumulate(_epoch_micros(bars["available_time"])),
    }
    known_names = set(features["feature_name"])
    if known_names != set(required_by_name):
        raise AssertionError(
            f"unexpected feature names for availability check: {sorted(known_names)}"
        )

    bar_positions = pd.Series(np.arange(len(bars)), index=_epoch_micros(bars["event_time"]))
    feature_positions = pd.Series(_epoch_micros(features["event_time"])).map(bar_positions)
    if feature_positions.isna().any():
        raise AssertionError("feature event_time does not map to an input bar")
    position_array = feature_positions.to_numpy(dtype="int64")
    feature_available = _epoch_micros(features["available_time"])
    same_bar_available = _epoch_micros(bars["available_time"])[position_array]
    valid = features["feature_value"].notna().to_numpy()

    results: dict[str, dict[str, int]] = {}
    for name, required_values in required_by_name.items():
        mask = (features["feature_name"] == name).to_numpy()
        required = required_values[position_array[mask]]
        available = feature_available[mask]
        row_valid = valid[mask]
        earlier = row_valid & (available < required)
        later = row_valid & (available > required)
        before_bar = available < same_bar_available[mask]
        if not row_valid.any():
            raise AssertionError(f"{name}: no valid feature rows")
        results[name] = {
            "rows": int(mask.sum()),
            "valid_rows_checked": int(row_valid.sum()),
            "earlier_than_input_rows": int(earlier.sum()),
            "earlier_than_current_bar_rows": int(before_bar.sum()),
            "later_than_input_rows": int(later.sum()),
        }
    return results


def verify_availability(
    features: pd.DataFrame,
    bars: pd.DataFrame,
    sma_window: int,
    atr_window: int,
) -> dict[str, Any]:
    counts = _availability_violation_counts(features, bars, sma_window, atr_window)
    for name, details in counts.items():
        if details["earlier_than_input_rows"] or details["earlier_than_current_bar_rows"]:
            raise AssertionError(
                f"{name}: feature available_time is earlier than its input availability"
            )

    # Negative probe: move one valid feature's available_time back to its
    # event_time. The window-max check must report a violation; this verifies
    # the check is not comparing a Series to itself.
    corrupted = features.copy()
    candidates = corrupted[
        (corrupted["feature_name"] == "return_1") & corrupted["feature_value"].notna()
    ]
    if candidates.empty:
        raise AssertionError("no valid return_1 row available for the negative probe")
    row_index = candidates.index[0]
    corrupted.loc[row_index, "available_time"] = corrupted.loc[row_index, "event_time"]
    probe_counts = _availability_violation_counts(corrupted, bars, sma_window, atr_window)
    probe_detected = probe_counts["return_1"]["earlier_than_input_rows"]
    if probe_detected < 1:
        raise AssertionError("availability check negative probe was not detected")

    return {
        "passed": True,
        "per_feature": counts,
        "negative_probe": {
            "passed": True,
            "detected_rows": probe_detected,
            "corrupted_feature": "return_1",
        },
    }


def verify_feature_table_times(features: pd.DataFrame, bars: pd.DataFrame) -> dict[str, Any]:
    actual_pairs = (
        features[["event_time", "available_time"]]
        .drop_duplicates()
        .sort_values("event_time")
        .reset_index(drop=True)
    )
    expected_pairs = bars[["event_time", "available_time"]].reset_index(drop=True)
    pd.testing.assert_frame_equal(actual_pairs, expected_pairs, check_exact=True)
    if (features["event_time"] > features["available_time"]).any():
        raise AssertionError("feature event_time is later than available_time")
    if (features["recorded_time"] < features["available_time"]).any():
        raise AssertionError("feature recorded_time is earlier than available_time")
    return {
        "passed": True,
        "unique_timestamps": len(actual_pairs),
        "row_count": len(features),
        "recorded_time_ge_available_time": True,
    }


def verify_no_lookahead(
    bars: pd.DataFrame,
    features: pd.DataFrame,
    *,
    symbol: str,
    frequency: str,
    sma_window: int,
    atr_window: int,
    input_datasets: str,
    recorded_time: datetime,
) -> dict[str, Any]:
    cutoff_index = max(len(bars) // 2, sma_window, atr_window)
    cutoff_index = min(cutoff_index, len(bars) - 1)
    cutoff_time = bars.loc[cutoff_index, "event_time"]
    truncated_bars = bars.iloc[: cutoff_index + 1].reset_index(drop=True)
    truncated_series = calculate_feature_series(truncated_bars, sma_window, atr_window)
    truncated_features = build_feature_table(
        truncated_bars,
        truncated_series,
        symbol=symbol,
        frequency=frequency,
        sma_window=sma_window,
        atr_window=atr_window,
        input_datasets=input_datasets,
        recorded_time=recorded_time,
    )
    full_subset = features[features["event_time"] <= cutoff_time].reset_index(drop=True)
    pd.testing.assert_frame_equal(full_subset, truncated_features, check_exact=True)
    return {
        "passed": True,
        "cutoff_index": cutoff_index,
        "cutoff_event_time": _format_ts(cutoff_time),
        "rows_compared": len(truncated_features),
    }


def verify_persistence(
    features: pd.DataFrame, features_path: Path
) -> tuple[dict[str, Any], pd.DataFrame]:
    features_path.parent.mkdir(parents=True, exist_ok=True)
    features.to_parquet(features_path, index=False)
    reloaded = pd.read_parquet(features_path)
    if list(reloaded.columns) != FEATURE_COLUMNS:
        raise AssertionError("persisted feature columns do not match the canonical schema")
    pd.testing.assert_frame_equal(features, reloaded, check_exact=True)
    for column in ("event_time", "available_time", "recorded_time"):
        if reloaded[column].dt.tz is None or str(reloaded[column].dt.tz) != "UTC":
            raise AssertionError(f"{column} is not a UTC-aware datetime after reload")
    key_columns = ["symbol", "frequency", "feature_name", "event_time"]
    if reloaded.duplicated(subset=key_columns).any():
        raise AssertionError("persisted feature table contains duplicate keys")

    connection = duckdb.connect()
    try:
        duckdb_rows = connection.execute(
            "SELECT count(*) FROM read_parquet(?)", [str(features_path)]
        ).fetchone()
    finally:
        connection.close()
    duckdb_row_count = int(duckdb_rows[0]) if duckdb_rows else -1
    if duckdb_row_count != len(features):
        raise AssertionError("DuckDB row count differs from the persisted feature table")

    return (
        {
            "passed": True,
            "rows": len(reloaded),
            "columns": len(reloaded.columns),
            "bytes": features_path.stat().st_size,
            "duckdb_row_count": duckdb_row_count,
            "path": _relative_path(features_path),
        },
        reloaded,
    )


def verify_recomputation(
    reloaded_features: pd.DataFrame, recomputed_features: pd.DataFrame
) -> dict[str, Any]:
    columns = [column for column in FEATURE_COLUMNS if column != "recorded_time"]
    pd.testing.assert_frame_equal(
        reloaded_features[columns],
        recomputed_features[columns],
        check_exact=True,
    )
    return {
        "passed": True,
        "columns_compared": len(columns),
        "recorded_time_ignored": True,
    }


def run_smoke(
    *,
    data_dir: Path,
    features_output: Path,
    report_output: Path,
    symbol: str,
    frequency: str,
    sma_window: int,
    atr_window: int,
) -> dict[str, Any]:
    if sma_window < 1 or atr_window < 1:
        raise ValueError("SMA and ATR windows must be at least 1")
    symbol = normalize_symbol(symbol)
    frequency = canonical_frequency(DatasetType.BARS, frequency)

    recorded_time = datetime.now(UTC)
    reference_case = run_reference_case()
    bars, metadata, input_validation = load_input(data_dir, symbol, frequency)
    if len(bars) <= max(sma_window, atr_window):
        raise RuntimeError(
            f"input has {len(bars)} bars, need more than the largest window "
            f"({max(sma_window, atr_window)})"
        )

    series_map = calculate_feature_series(bars, sma_window, atr_window)
    formula_checks = verify_formula_values(series_map, bars, sma_window, atr_window)
    warmup_details = verify_warmup(series_map, bars, sma_window, atr_window)
    input_datasets = _input_datasets_json(metadata)

    features = build_feature_table(
        bars,
        series_map,
        symbol=symbol,
        frequency=frequency,
        sma_window=sma_window,
        atr_window=atr_window,
        input_datasets=input_datasets,
        recorded_time=recorded_time,
    )
    if len(features) != len(bars) * len(series_map):
        raise AssertionError("feature table row count is unexpected")
    availability_details = verify_availability(features, bars, sma_window, atr_window)
    table_time_check = verify_feature_table_times(features, bars)
    no_lookahead = verify_no_lookahead(
        bars,
        features,
        symbol=symbol,
        frequency=frequency,
        sma_window=sma_window,
        atr_window=atr_window,
        input_datasets=input_datasets,
        recorded_time=recorded_time,
    )
    persistence_details, reloaded_features = verify_persistence(features, features_output)

    bars_reloaded, metadata_reloaded, validation_reloaded = load_input(data_dir, symbol, frequency)
    if metadata_reloaded.data_version != metadata.data_version:
        raise AssertionError("input data_version changed between reads")
    recomputed_time = datetime.now(UTC)
    recomputed_series = calculate_feature_series(bars_reloaded, sma_window, atr_window)
    recomputed_features = build_feature_table(
        bars_reloaded,
        recomputed_series,
        symbol=symbol,
        frequency=frequency,
        sma_window=sma_window,
        atr_window=atr_window,
        input_datasets=_input_datasets_json(metadata_reloaded),
        recorded_time=recomputed_time,
    )
    recomputation = verify_recomputation(reloaded_features, recomputed_features)

    report: dict[str, Any] = {
        "status": "passed",
        "generated_at": format_utc(datetime.now(UTC)),
        "input": {
            "dataset_id": metadata.dataset_id,
            "data_version": metadata.data_version,
            "schema_version": metadata.schema_version,
            "row_count": len(bars),
            "start_event_time": _format_ts(bars["event_time"].iloc[0]),
            "end_event_time": _format_ts(bars["event_time"].iloc[-1]),
            "validation_status": input_validation.status,
            "validation_errors": len(input_validation.errors),
            "validation_warnings": len(input_validation.warnings),
            "reloaded_validation_status": validation_reloaded.status,
        },
        "features": {
            "feature_version": FEATURE_VERSION,
            "feature_names": list(series_map),
            "sma_window": sma_window,
            "atr_window": atr_window,
            "row_count": len(features),
            "recorded_time": _format_ts(recorded_time),
            "per_feature": warmup_details,
            "parameters": feature_parameters(sma_window, atr_window),
        },
        "formulas": {
            "return_1": "close_t / close_{t-1} - 1",
            "log_return_1": "ln(close_t / close_{t-1})",
            "sma_n": "mean(close over the trailing n bars)",
            "atr_n": (
                "Wilder ATR (TA-Lib convention): TR_t = max(high-low, "
                "|high-prev_close|, |low-prev_close|) for t >= 1; "
                "ATR_n = mean(TR_1..TR_n); "
                "ATR_t = ((n-1)*ATR_{t-1} + TR_t) / n for t > n; "
                "first valid at bar index n, warm-up n rows"
            ),
        },
        "checks": {
            "reference_case": reference_case,
            "formula_values": formula_checks,
            "warmup": {
                "passed": True,
                "expected_warmup_rows": {
                    "return_1": 1,
                    "log_return_1": 1,
                    f"sma_{sma_window}": sma_window - 1,
                    f"atr_{atr_window}": atr_window,
                },
            },
            "availability": availability_details,
            "feature_time_mapping": table_time_check,
            "no_lookahead": no_lookahead,
            "persistence": persistence_details,
            "recomputation": recomputation,
        },
        "artifacts": {
            "features_path": _relative_path(features_output),
            "report_path": _relative_path(report_output),
        },
    }
    report_output.parent.mkdir(parents=True, exist_ok=True)
    report_output.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return report


def _print_summary(report: dict[str, Any]) -> None:
    input_info = report["input"]
    print(
        f"Input: {input_info['dataset_id']} rows={input_info['row_count']} "
        f"data_version={input_info['data_version']} "
        f"validation={input_info['validation_status']}"
    )
    print(f"Range: {input_info['start_event_time']} -> {input_info['end_event_time']}")
    for name, details in report["features"]["per_feature"].items():
        print(
            f"Feature {name}: warmup={details['warmup_rows']} "
            f"valid={details['valid_rows']} "
            f"first_valid={details['first_valid_event_time']} "
            f"first_value={details['first_valid_value']:.10f}"
        )
    checks = report["checks"]
    print(f"Reference case: {'passed' if checks['reference_case']['passed'] else 'failed'}")
    print(
        "Formula values: "
        + ", ".join(
            f"{name} max_abs_diff={values['max_abs_diff']:.2e}"
            for name, values in checks["formula_values"].items()
        )
    )
    availability = checks["availability"]
    print(
        f"Availability: passed ({len(availability['per_feature'])} features, "
        f"negative_probe_detected_rows={availability['negative_probe']['detected_rows']})"
    )
    print(
        f"No-lookahead: passed (cutoff {checks['no_lookahead']['cutoff_event_time']}, "
        f"rows={checks['no_lookahead']['rows_compared']})"
    )
    print(
        f"Persistence: passed (rows={checks['persistence']['rows']}, "
        f"duckdb_rows={checks['persistence']['duckdb_row_count']})"
    )
    print(
        "Recomputation: passed "
        f"(columns compared={checks['recomputation']['columns_compared']}, "
        "recorded_time excluded)"
    )
    print(f"Feature parquet: {report['artifacts']['features_path']}")
    print(f"Report: {report['artifacts']['report_path']}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=PROJECT_ROOT / "data",
        help="Market data root (default: <project>/data)",
    )
    parser.add_argument("--symbol", default="BTCUSDT", help="Trading pair (default: BTCUSDT)")
    parser.add_argument("--frequency", default="1h", help="Bar frequency (default: 1h)")
    parser.add_argument("--sma-window", type=int, default=20, help="SMA window (default: 20)")
    parser.add_argument("--atr-window", type=int, default=14, help="ATR window (default: 14)")
    parser.add_argument(
        "--features-output",
        type=Path,
        default=None,
        help="Feature Parquet path (default: <data-dir>/research/features/phase1_smoke/...)",
    )
    parser.add_argument(
        "--report-output",
        type=Path,
        default=None,
        help="JSON report path (default: <project>/reports/phase1_feature_smoke.json)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    data_dir = args.data_dir.expanduser().resolve()
    symbol = normalize_symbol(args.symbol)
    frequency = canonical_frequency(DatasetType.BARS, args.frequency)
    features_output = (
        args.features_output.expanduser().resolve()
        if args.features_output is not None
        else data_dir
        / "research"
        / "features"
        / "phase1_smoke"
        / f"{symbol}_{frequency}_features.parquet"
    )
    report_output = (
        args.report_output.expanduser().resolve()
        if args.report_output is not None
        else PROJECT_ROOT / "reports" / "phase1_feature_smoke.json"
    )
    try:
        report = run_smoke(
            data_dir=data_dir,
            features_output=features_output,
            report_output=report_output,
            symbol=symbol,
            frequency=frequency,
            sma_window=args.sma_window,
            atr_window=args.atr_window,
        )
    except Exception as exc:  # noqa: BLE001 - CLI boundary reports the failed check
        print(f"SMOKE TEST FAILED: {exc}")
        return 1
    _print_summary(report)
    print("SMOKE TEST PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
