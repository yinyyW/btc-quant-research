"""Deterministic bar-feature calculators.

All functions receive canonical Processed bar data sorted by event time and
return a ``float64`` Series aligned to the input index. They use only the
current and trailing bars, so truncating the input can never change an
already-valid historical value.

Warm-up convention baseline (see docs/DATA_DICTIONARY.md section 5.3):
ATR follows TA-Lib/Wilder: TR starts at bar 1 and first valid ATR is at bar n.
EMA is SMA-seeded. RSI and ADX use Wilder smoothing.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from btc_quant.data.types import frequency_seconds


def annualization_factor(frequency: str) -> float:
    """Bars per year used by historical volatility."""
    if frequency == "1M":
        return 12.0
    return (365.0 * 24.0 * 60.0 * 60.0) / frequency_seconds(frequency)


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
        # TR_0 is undefined because it requires the previous close.
        true_range.iloc[1:] = pd.concat(parts, axis=1).max(axis=1).iloc[1:]
    return true_range


def _wilder_average(values: pd.Series, window: int, start_index: int) -> pd.Series:
    if window < 1:
        raise ValueError("window must be at least 1")
    result = pd.Series(np.nan, index=values.index, dtype="float64")
    first = start_index + window - 1
    if len(values) <= first:
        return result
    seed = values.iloc[start_index : first + 1].to_numpy(dtype="float64")
    if np.isnan(seed).any():
        return result
    result.iloc[first] = seed.mean()
    for position in range(first + 1, len(values)):
        result.iloc[position] = (
            result.iloc[position - 1] * (window - 1) + float(values.iloc[position])
        ) / window
    return result


def return_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    del frequency
    close = bars["close"].astype("float64")
    return close / close.shift(window) - 1.0


def log_return_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    del frequency
    close = bars["close"].astype("float64")
    return np.log(close / close.shift(window))


def sma_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    del frequency
    return bars["close"].astype("float64").rolling(window, min_periods=window).mean()


def ema_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    del frequency
    close = bars["close"].astype("float64")
    result = pd.Series(np.nan, index=bars.index, dtype="float64")
    if len(close) < window:
        return result
    result.iloc[window - 1] = close.iloc[:window].mean()
    alpha = 2.0 / (window + 1.0)
    for position in range(window, len(close)):
        result.iloc[position] = (
            alpha * close.iloc[position] + (1.0 - alpha) * result.iloc[position - 1]
        )
    return result


def atr_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    del frequency
    return _wilder_average(_true_range(bars), window, start_index=1)


def atr_pct_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    atr = atr_series(bars, window, frequency)
    close = bars["close"].astype("float64")
    return atr / close


def hv_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    close = bars["close"].astype("float64")
    log_returns = np.log(close / close.shift(1))
    volatility = log_returns.rolling(window, min_periods=window).std(ddof=1)
    return volatility * math.sqrt(annualization_factor(frequency))


def momentum_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    del frequency
    close = bars["close"].astype("float64")
    return close - close.shift(window)


def roc_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    del frequency
    close = bars["close"].astype("float64")
    return (close / close.shift(window) - 1.0) * 100.0


def rsi_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    del frequency
    close = bars["close"].astype("float64")
    delta = close.diff()
    gains = delta.clip(lower=0.0)
    losses = (-delta).clip(lower=0.0)
    average_gain = _wilder_average(gains, window, start_index=1)
    average_loss = _wilder_average(losses, window, start_index=1)
    denominator = average_gain + average_loss
    result = pd.Series(np.nan, index=bars.index, dtype="float64")
    positive = denominator > 0.0
    result[positive] = 100.0 * average_gain[positive] / denominator[positive]
    zero = denominator == 0.0
    result[zero] = 50.0
    return result


def adx_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    del frequency
    high = bars["high"].astype("float64")
    low = bars["low"].astype("float64")
    plus_dm = pd.Series(0.0, index=bars.index, dtype="float64")
    minus_dm = pd.Series(0.0, index=bars.index, dtype="float64")
    for position in range(1, len(bars)):
        up_move = float(high.iloc[position] - high.iloc[position - 1])
        down_move = float(low.iloc[position - 1] - low.iloc[position])
        if up_move > down_move and up_move > 0.0:
            plus_dm.iloc[position] = up_move
        if down_move > up_move and down_move > 0.0:
            minus_dm.iloc[position] = down_move

    smoothed_tr = _wilder_average(_true_range(bars), window, start_index=1)
    smoothed_plus = _wilder_average(plus_dm, window, start_index=1)
    smoothed_minus = _wilder_average(minus_dm, window, start_index=1)

    di_plus = pd.Series(np.nan, index=bars.index, dtype="float64")
    di_minus = pd.Series(np.nan, index=bars.index, dtype="float64")
    positive_tr = smoothed_tr > 0.0
    di_plus[positive_tr] = 100.0 * smoothed_plus[positive_tr] / smoothed_tr[positive_tr]
    di_minus[positive_tr] = 100.0 * smoothed_minus[positive_tr] / smoothed_tr[positive_tr]
    zero_tr = smoothed_tr == 0.0
    di_plus[zero_tr] = 0.0
    di_minus[zero_tr] = 0.0

    di_sum = di_plus + di_minus
    dx = pd.Series(np.nan, index=bars.index, dtype="float64")
    positive_sum = di_sum > 0.0
    dx[positive_sum] = (
        100.0 * (di_plus[positive_sum] - di_minus[positive_sum]).abs() / di_sum[positive_sum]
    )
    zero_sum = di_sum == 0.0
    dx[zero_sum] = 0.0
    return _wilder_average(dx, window, start_index=window)


def rolling_high_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    del frequency
    return bars["high"].astype("float64").rolling(window, min_periods=window).max()


def rolling_low_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    del frequency
    return bars["low"].astype("float64").rolling(window, min_periods=window).min()


def volume_change_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    del frequency
    volume = bars["volume"].astype("float64")
    previous = volume.shift(window)
    result = volume / previous - 1.0
    return result.replace([np.inf, -np.inf], np.nan)


def volume_ma_series(bars: pd.DataFrame, window: int, frequency: str) -> pd.Series:
    del frequency
    return bars["volume"].astype("float64").rolling(window, min_periods=window).mean()
