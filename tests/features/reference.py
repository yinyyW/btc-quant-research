"""Independent reference formulas for the first Phase 2 feature batch.

These implementations are intentionally kept in the test suite so the
production calculators are compared with a second implementation of the
documented formulas.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from btc_quant.data.types import frequency_seconds

EXPECTED_WARMUP = {
    "return_1": 1,
    "log_return_1": 1,
    "sma_20": 19,
    "ema_20": 19,
    "atr_14": 14,
    "atr_pct_14": 14,
    "hv_24": 24,
    "momentum_20": 20,
    "roc_20": 20,
    "rsi_14": 14,
    "adx_14": 27,
    "rolling_high_20": 19,
    "rolling_low_20": 19,
    "volume_change_20": 20,
    "volume_ma_20": 19,
}


def _wilder(values: pd.Series, window: int, start: int) -> pd.Series:
    result = pd.Series(np.nan, index=values.index, dtype="float64")
    first = start + window - 1
    if len(values) <= first:
        return result
    seed = values.iloc[start : first + 1].to_numpy(dtype="float64")
    if np.isnan(seed).any():
        return result
    result.iloc[first] = seed.mean()
    for index in range(first + 1, len(values)):
        result.iloc[index] = (
            result.iloc[index - 1] * (window - 1) + float(values.iloc[index])
        ) / window
    return result


def _true_range(bars: pd.DataFrame) -> pd.Series:
    high = bars["high"].astype("float64").reset_index(drop=True)
    low = bars["low"].astype("float64").reset_index(drop=True)
    previous_close = bars["close"].astype("float64").reset_index(drop=True).shift(1)
    result = pd.Series(np.nan, index=high.index, dtype="float64")
    if len(high) > 1:
        result.iloc[1:] = (
            pd.concat(
                [high - low, (high - previous_close).abs(), (low - previous_close).abs()],
                axis=1,
            )
            .max(axis=1)
            .iloc[1:]
        )
    return result


def _reference_ema(close: pd.Series, window: int) -> pd.Series:
    result = pd.Series(np.nan, index=close.index, dtype="float64")
    if len(close) < window:
        return result
    result.iloc[window - 1] = close.iloc[:window].mean()
    alpha = 2.0 / (window + 1.0)
    for index in range(window, len(close)):
        result.iloc[index] = alpha * close.iloc[index] + (1.0 - alpha) * result.iloc[index - 1]
    return result


def _reference_adx(bars: pd.DataFrame, window: int) -> pd.Series:
    high = bars["high"].astype("float64").reset_index(drop=True)
    low = bars["low"].astype("float64").reset_index(drop=True)
    plus_dm = pd.Series(0.0, index=high.index, dtype="float64")
    minus_dm = pd.Series(0.0, index=high.index, dtype="float64")
    for index in range(1, len(high)):
        up = high.iloc[index] - high.iloc[index - 1]
        down = low.iloc[index - 1] - low.iloc[index]
        if up > down and up > 0:
            plus_dm.iloc[index] = up
        if down > up and down > 0:
            minus_dm.iloc[index] = down

    smoothed_tr = _wilder(_true_range(bars), window, 1)
    smoothed_plus = _wilder(plus_dm, window, 1)
    smoothed_minus = _wilder(minus_dm, window, 1)

    di_plus = pd.Series(np.nan, index=high.index, dtype="float64")
    di_minus = pd.Series(np.nan, index=high.index, dtype="float64")
    positive_tr = smoothed_tr > 0
    di_plus[positive_tr] = 100.0 * smoothed_plus[positive_tr] / smoothed_tr[positive_tr]
    di_minus[positive_tr] = 100.0 * smoothed_minus[positive_tr] / smoothed_tr[positive_tr]
    zero_tr = smoothed_tr == 0
    di_plus[zero_tr] = 0.0
    di_minus[zero_tr] = 0.0

    di_sum = di_plus + di_minus
    dx = pd.Series(np.nan, index=high.index, dtype="float64")
    positive_sum = di_sum > 0
    dx[positive_sum] = (
        100.0 * (di_plus[positive_sum] - di_minus[positive_sum]).abs() / di_sum[positive_sum]
    )
    zero_sum = di_sum == 0
    dx[zero_sum] = 0.0
    return _wilder(dx, window, window)


def reference_features(bars: pd.DataFrame, frequency: str) -> dict[str, pd.Series]:
    close = bars["close"].astype("float64").reset_index(drop=True)
    high = bars["high"].astype("float64").reset_index(drop=True)
    low = bars["low"].astype("float64").reset_index(drop=True)
    volume = bars["volume"].astype("float64").reset_index(drop=True)
    result: dict[str, pd.Series] = {}

    result["return_1"] = close / close.shift(1) - 1.0
    result["log_return_1"] = np.log(close / close.shift(1))
    result["sma_20"] = close.rolling(20, min_periods=20).mean()
    result["ema_20"] = _reference_ema(close, 20)

    atr = _wilder(_true_range(bars), 14, 1)
    result["atr_14"] = atr
    result["atr_pct_14"] = atr / close

    annualization = 12.0 if frequency == "1M" else 31_536_000.0 / frequency_seconds(frequency)
    log_returns = np.log(close / close.shift(1))
    result["hv_24"] = log_returns.rolling(24, min_periods=24).std(ddof=1) * math.sqrt(annualization)

    result["momentum_20"] = close - close.shift(20)
    result["roc_20"] = (close / close.shift(20) - 1.0) * 100.0

    delta = close.diff()
    gains = delta.clip(lower=0.0)
    losses = (-delta).clip(lower=0.0)
    average_gain = _wilder(gains, 14, 1)
    average_loss = _wilder(losses, 14, 1)
    denominator = average_gain + average_loss
    rsi = pd.Series(np.nan, index=close.index, dtype="float64")
    positive = denominator > 0
    rsi[positive] = 100.0 * average_gain[positive] / denominator[positive]
    rsi[denominator == 0] = 50.0
    result["rsi_14"] = rsi

    result["adx_14"] = _reference_adx(bars, 14)
    result["rolling_high_20"] = high.rolling(20, min_periods=20).max()
    result["rolling_low_20"] = low.rolling(20, min_periods=20).min()
    result["volume_change_20"] = (volume / volume.shift(20) - 1.0).replace(
        [np.inf, -np.inf], np.nan
    )
    result["volume_ma_20"] = volume.rolling(20, min_periods=20).mean()
    return result
