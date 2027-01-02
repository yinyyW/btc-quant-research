"""Feature Registry and configuration models.

A feature is identified by the algorithm plus its window. The registry owns the
algorithm implementation version and produces concrete feature plans from a
JSON configuration. Parameters that affect the result (including algorithm
name and frequency-derived constants) are stored in every feature row.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from btc_quant.data.types import validate_frequency
from btc_quant.features import calculators
from btc_quant.features.errors import FeatureConfigError

ALGORITHM_VERSION = "1.0.0"
_VERSION_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"


class FeatureConfigEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    algorithm: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class FeatureSetConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feature_set_version: str = Field(min_length=1, pattern=_VERSION_PATTERN)
    features: list[FeatureConfigEntry] = Field(min_length=1)


@dataclass(frozen=True)
class FeatureAlgorithm:
    key: str
    name_prefix: str
    version: str
    compute: Callable[[pd.DataFrame, int, str], pd.Series]
    parameters: Callable[[int, str], dict[str, Any]]
    min_window: int = 1

    def feature_name(self, window: int) -> str:
        return f"{self.name_prefix}_{window}"


@dataclass(frozen=True)
class FeaturePlan:
    name: str
    algorithm: FeatureAlgorithm
    window: int
    parameters: dict[str, Any]

    @property
    def version(self) -> str:
        return self.algorithm.version


class FeatureRegistry:
    """In-memory registry of supported feature algorithms."""

    def __init__(self) -> None:
        self._algorithms: dict[str, FeatureAlgorithm] = {}

    def register(self, algorithm: FeatureAlgorithm) -> None:
        if algorithm.key in self._algorithms:
            raise FeatureConfigError(f"feature algorithm already registered: {algorithm.key}")
        self._algorithms[algorithm.key] = algorithm

    def get(self, key: str) -> FeatureAlgorithm:
        try:
            return self._algorithms[key]
        except KeyError as exc:
            raise FeatureConfigError(f"unknown feature algorithm: {key}") from exc

    def algorithms(self) -> list[FeatureAlgorithm]:
        return list(self._algorithms.values())

    def build_plans(self, config: FeatureSetConfig, frequency: str) -> list[FeaturePlan]:
        frequency = validate_frequency(frequency)
        plans: list[FeaturePlan] = []
        seen: set[str] = set()
        for entry in config.features:
            algorithm = self.get(entry.algorithm)
            unknown_parameters = set(entry.parameters) - {"window"}
            if unknown_parameters:
                raise FeatureConfigError(
                    f"{entry.algorithm}: unsupported parameters {sorted(unknown_parameters)}"
                )
            window = entry.parameters.get("window")
            if isinstance(window, bool) or not isinstance(window, int):
                raise FeatureConfigError(
                    f"{entry.algorithm}: parameter 'window' must be an integer"
                )
            if window < algorithm.min_window:
                raise FeatureConfigError(
                    f"{entry.algorithm}: window must be >= {algorithm.min_window}, got {window}"
                )
            name = algorithm.feature_name(window)
            if name in seen:
                raise FeatureConfigError(f"duplicate feature in configuration: {name}")
            seen.add(name)
            plans.append(
                FeaturePlan(
                    name=name,
                    algorithm=algorithm,
                    window=window,
                    parameters=algorithm.parameters(window, frequency),
                )
            )
        return plans


def load_feature_config(path: str | Path) -> FeatureSetConfig:
    """Load and validate a JSON feature-set configuration."""
    config_path = Path(path)
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FeatureConfigError(f"cannot read feature config {config_path}: {exc}") from exc
    try:
        return FeatureSetConfig.model_validate(payload)
    except ValidationError as exc:
        raise FeatureConfigError(f"invalid feature config {config_path}: {exc}") from exc


def _return_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {"algorithm": "return", "window": window, "price": "close"}


def _log_return_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {"algorithm": "log_return", "window": window, "price": "close"}


def _sma_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {
        "algorithm": "sma",
        "window": window,
        "price": "close",
        "min_periods": window,
    }


def _ema_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {
        "algorithm": "ema",
        "window": window,
        "price": "close",
        "min_periods": window,
        "seed": "simple_mean_of_first_window",
        "alpha": 2.0 / (window + 1.0),
    }


def _atr_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {
        "algorithm": "atr",
        "window": window,
        "method": "wilder",
        "high": "high",
        "low": "low",
        "close": "close",
        "first_true_range": "undefined",
        "seed": "simple_mean_of_TR_1..TR_n",
    }


def _atr_pct_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {
        "algorithm": "atr_pct",
        "window": window,
        "method": "wilder",
        "numerator": "atr",
        "denominator": "close",
        "first_true_range": "undefined",
    }


def _hv_parameters(window: int, frequency: str) -> dict[str, Any]:
    return {
        "algorithm": "hv",
        "window": window,
        "price": "close",
        "returns": "log",
        "ddof": 1,
        "annualization_factor": calculators.annualization_factor(frequency),
    }


def _momentum_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {
        "algorithm": "momentum",
        "window": window,
        "price": "close",
        "formula": "close_t - close_{t-n}",
    }


def _roc_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {
        "algorithm": "roc",
        "window": window,
        "price": "close",
        "unit": "percent",
        "formula": "(close_t / close_{t-n} - 1) * 100",
    }


def _rsi_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {
        "algorithm": "rsi",
        "window": window,
        "method": "wilder",
        "seed": "simple_mean_of_first_n_gains_losses",
        "zero_denominator": "50",
    }


def _adx_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {
        "algorithm": "adx",
        "window": window,
        "method": "wilder",
        "true_range": "max(high-low, abs(high-prev_close), abs(low-prev_close))",
        "first_valid_index": 2 * window - 1,
        "seed": "simple_mean_of_first_n_DX",
    }


def _rolling_high_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {
        "algorithm": "rolling_high",
        "window": window,
        "column": "high",
        "min_periods": window,
    }


def _rolling_low_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {
        "algorithm": "rolling_low",
        "window": window,
        "column": "low",
        "min_periods": window,
    }


def _volume_change_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {
        "algorithm": "volume_change",
        "window": window,
        "column": "volume",
        "formula": "volume_t / volume_{t-n} - 1",
        "zero_denominator": "NaN",
    }


def _volume_ma_parameters(window: int, frequency: str) -> dict[str, Any]:
    del frequency
    return {
        "algorithm": "volume_ma",
        "window": window,
        "column": "volume",
        "min_periods": window,
    }


def _algorithm(
    key: str,
    name_prefix: str,
    compute: Callable[[pd.DataFrame, int, str], pd.Series],
    parameters: Callable[[int, str], dict[str, Any]],
    min_window: int = 1,
) -> FeatureAlgorithm:
    return FeatureAlgorithm(
        key=key,
        name_prefix=name_prefix,
        version=ALGORITHM_VERSION,
        compute=compute,
        parameters=parameters,
        min_window=min_window,
    )


def default_registry() -> FeatureRegistry:
    registry = FeatureRegistry()
    for algorithm in (
        _algorithm("return", "return", calculators.return_series, _return_parameters),
        _algorithm(
            "log_return",
            "log_return",
            calculators.log_return_series,
            _log_return_parameters,
        ),
        _algorithm("sma", "sma", calculators.sma_series, _sma_parameters),
        _algorithm("ema", "ema", calculators.ema_series, _ema_parameters),
        _algorithm("atr", "atr", calculators.atr_series, _atr_parameters),
        _algorithm("atr_pct", "atr_pct", calculators.atr_pct_series, _atr_pct_parameters),
        _algorithm("hv", "hv", calculators.hv_series, _hv_parameters, min_window=2),
        _algorithm("momentum", "momentum", calculators.momentum_series, _momentum_parameters),
        _algorithm("roc", "roc", calculators.roc_series, _roc_parameters),
        _algorithm("rsi", "rsi", calculators.rsi_series, _rsi_parameters),
        _algorithm("adx", "adx", calculators.adx_series, _adx_parameters),
        _algorithm(
            "rolling_high",
            "rolling_high",
            calculators.rolling_high_series,
            _rolling_high_parameters,
        ),
        _algorithm(
            "rolling_low",
            "rolling_low",
            calculators.rolling_low_series,
            _rolling_low_parameters,
        ),
        _algorithm(
            "volume_change",
            "volume_change",
            calculators.volume_change_series,
            _volume_change_parameters,
        ),
        _algorithm("volume_ma", "volume_ma", calculators.volume_ma_series, _volume_ma_parameters),
    ):
        registry.register(algorithm)
    return registry
