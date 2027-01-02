"""Feature Pipeline: calculate then persist a feature set."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from btc_quant.features.engine import FeatureCalculator
from btc_quant.features.models import FeatureResult
from btc_quant.features.registry import FeatureRegistry, FeatureSetConfig, default_registry
from btc_quant.features.storage import FeatureStorage


class FeaturePipeline:
    def __init__(self, data_root: str | Path, registry: FeatureRegistry | None = None) -> None:
        self.data_root = Path(data_root).expanduser().resolve()
        self.registry = registry or default_registry()
        self.calculator = FeatureCalculator(self.data_root, self.registry)
        self.storage = FeatureStorage(self.data_root)

    def run(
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
        result = self.calculator.calculate(
            config,
            symbol=symbol,
            frequency=frequency,
            start=start,
            end=end,
            as_of=as_of,
            recorded_time=recorded_time,
        )
        result.metadata = self.storage.write(result)
        return result
