"""Feature Calculator: Processed bars -> canonical long-format features."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pandas as pd

from btc_quant.data.catalog import Catalog, DatasetMetadata
from btc_quant.data.query import DataQuery
from btc_quant.data.schema import (
    SCHEMA_VERSION,
    DatasetType,
    canonical_frequency,
    normalize_symbol,
)
from btc_quant.data.storage import DataStorage
from btc_quant.data.types import ensure_utc, now_utc, parse_utc
from btc_quant.data.validator import evaluate_frame
from btc_quant.features.errors import FeatureInputError
from btc_quant.features.models import FeatureResult
from btc_quant.features.registry import FeatureRegistry, FeatureSetConfig, default_registry
from btc_quant.features.schema import FEATURE_COLUMNS


def _coerce_time(value: datetime | str | None, *, name: str) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return parse_utc(value)
        except Exception as exc:
            raise FeatureInputError(f"{name} must be a timezone-aware UTC time") from exc
    try:
        return ensure_utc(value)
    except Exception as exc:
        raise FeatureInputError(f"{name} must be a timezone-aware UTC time") from exc


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class FeatureCalculator:
    """Read Processed bars and calculate configured features.

    The full stored history is loaded so a requested ``start`` can use earlier
    bars for warm-up. ``as_of`` is pushed into the input query so no input bar
    that was unavailable at that instant can enter the calculation.
    """

    def __init__(
        self,
        data_root: str | Path,
        registry: FeatureRegistry | None = None,
    ) -> None:
        self.data_root = Path(data_root).expanduser().resolve()
        self.storage = DataStorage(self.data_root)
        self.catalog = Catalog(self.storage)
        self.registry = registry or default_registry()

    def _load_bars(
        self,
        symbol: str,
        frequency: str,
        as_of: datetime | None,
    ) -> tuple[pd.DataFrame, DatasetMetadata]:
        paths = self.storage.dataset_paths(
            dataset_type=DatasetType.BARS,
            symbol=symbol,
            frequency=frequency,
        )
        metadata = self.catalog.load(paths.dataset_id)
        if metadata is None:
            raise FeatureInputError(f"Processed dataset not found: {paths.dataset_id}")
        if metadata.schema_version != SCHEMA_VERSION:
            raise FeatureInputError(
                f"{paths.dataset_id} uses schema {metadata.schema_version}; "
                f"feature calculation requires {SCHEMA_VERSION}. Run `data rebuild` first."
            )
        bars = DataQuery(self.storage, self.catalog).query(
            symbol=symbol,
            dataset_type=DatasetType.BARS,
            frequency=frequency,
            as_of=as_of,
        )
        if bars.empty:
            raise FeatureInputError(f"no Processed bars available for {paths.dataset_id}")
        report = evaluate_frame(
            bars,
            dataset_type=DatasetType.BARS,
            frequency=frequency,
            dataset_id=paths.dataset_id,
        )
        if report.status == "failed":
            raise FeatureInputError(
                f"input validation failed for {paths.dataset_id}: "
                + "; ".join(issue.code for issue in report.errors)
            )
        return bars.reset_index(drop=True), metadata

    def calculate(
        self,
        config: FeatureSetConfig,
        *,
        symbol: str,
        frequency: str,
        start: datetime | str | None = None,
        end: datetime | str | None = None,
        as_of: datetime | str | None = None,
        recorded_time: datetime | None = None,
    ) -> FeatureResult:
        symbol = normalize_symbol(symbol)
        frequency = canonical_frequency(DatasetType.BARS, frequency)
        start_utc = _coerce_time(start, name="start")
        end_utc = _coerce_time(end, name="end")
        as_of_utc = _coerce_time(as_of, name="as_of")
        if start_utc is not None and end_utc is not None and end_utc <= start_utc:
            raise FeatureInputError("end must be later than start")
        recorded = ensure_utc(recorded_time or now_utc())
        plans = self.registry.build_plans(config, frequency)
        bars, metadata = self._load_bars(symbol, frequency, as_of=as_of_utc)
        if recorded < bars["available_time"].max():
            raise FeatureInputError(
                "recorded_time must not be earlier than the latest input available_time"
            )

        input_datasets = [
            {
                "dataset_id": metadata.dataset_id,
                "data_version": metadata.data_version,
                "schema_version": metadata.schema_version,
            }
        ]
        input_datasets_json = _json(input_datasets)
        recorded_series = pd.Series(pd.Timestamp(recorded), index=bars.index).astype(
            "datetime64[us, UTC]"
        )

        parts: list[pd.DataFrame] = []
        for plan in plans:
            values = plan.algorithm.compute(bars, plan.window, frequency)
            if len(values) != len(bars):
                raise FeatureInputError(f"{plan.name}: calculator returned a wrong row count")
            parts.append(
                pd.DataFrame(
                    {
                        "symbol": symbol,
                        "frequency": frequency,
                        "feature_name": plan.name,
                        "feature_value": values.reset_index(drop=True).astype("float64"),
                        "parameters": _json(plan.parameters),
                        "input_datasets": input_datasets_json,
                        "feature_version": plan.version,
                        "event_time": bars["event_time"],
                        "available_time": bars["available_time"],
                        "recorded_time": recorded_series,
                    }
                )
            )
        frame = (
            pd.concat(parts, ignore_index=True)[FEATURE_COLUMNS]
            .sort_values(["event_time", "feature_name"], kind="mergesort")
            .reset_index(drop=True)
        )

        # Filtering happens after calculation so a requested start can still use
        # earlier stored bars for warm-up.
        if start_utc is not None:
            frame = frame[frame["event_time"] >= start_utc]
        if end_utc is not None:
            frame = frame[frame["event_time"] < end_utc]
        if as_of_utc is not None:
            frame = frame[frame["available_time"] <= as_of_utc]
        frame = frame.reset_index(drop=True)
        if frame.empty:
            raise FeatureInputError("no feature rows remain after applying start/end/as_of")

        return FeatureResult(
            symbol=symbol,
            frequency=frequency,
            feature_set_version=config.feature_set_version,
            frame=frame,
            feature_names=[plan.name for plan in plans],
            feature_versions={plan.name: plan.version for plan in plans},
            parameters={plan.name: plan.parameters for plan in plans},
            input_datasets=input_datasets,
        )
