"""Fixtures for Phase 2 feature integration tests."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from btc_quant.data.catalog import Catalog, DatasetMetadata
from btc_quant.data.normalizer import (
    build_ohlcv_record,
    canonical_checksum,
    records_to_frame,
    time_bounds,
)
from btc_quant.data.schema import (
    MARKET_TYPE_USDM_PERPETUAL,
    SCHEMA_VERSION,
    VENUE_BINANCE,
    DatasetType,
)
from btc_quant.data.storage import DataStorage
from btc_quant.features import FeaturePipeline, FeatureResult, load_feature_config

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "configs" / "features" / "default.json"
SYMBOL = "BTCUSDT"
FREQUENCY = "1h"
FEATURE_RECORDED_TIME = datetime(2024, 2, 1, tzinfo=UTC)
SAMPLE_START = datetime(2024, 1, 1, tzinfo=UTC)


def make_sample_bars(count: int = 200) -> pd.DataFrame:
    """Deterministic OHLCV bars with both upward and downward moves."""
    records: list[dict[str, object]] = []
    closes = [
        100.0 + 0.15 * index + 3.0 * math.sin(index / 4.0) + 1.5 * math.cos(index / 7.0)
        for index in range(count)
    ]
    for index in range(count):
        open_price = closes[index - 1] if index > 0 else closes[0]
        close_price = closes[index]
        high = max(open_price, close_price) + 0.5 + 0.3 * abs(math.sin(index * 0.9 + 0.2))
        low = min(open_price, close_price) - 0.5 - 0.25 * abs(math.cos(index * 0.7 + 0.3))
        volume = (
            1000.0
            + 200.0 * math.sin(index / 5.0)
            + 10.0 * index
            + 100.0 * abs(math.cos(index / 9.0))
        )
        open_time = SAMPLE_START + timedelta(hours=index)
        records.append(
            build_ohlcv_record(
                venue=VENUE_BINANCE,
                market_type=MARKET_TYPE_USDM_PERPETUAL,
                symbol=SYMBOL,
                frequency=FREQUENCY,
                open_time=open_time,
                close_time=open_time + timedelta(hours=1),
                open_price=round(open_price, 6),
                high=round(high, 6),
                low=round(low, 6),
                close=round(close_price, 6),
                volume=round(volume, 6),
                quote_volume=round(volume * close_price, 6),
                trade_count=100 + index,
                taker_buy_base_volume=round(volume * 0.4, 6),
                taker_buy_quote_volume=round(volume * 0.4 * close_price, 6),
                recorded_time=FEATURE_RECORDED_TIME,
            )
        )
    return records_to_frame(records, DatasetType.BARS)


def write_processed_bars(data_root: Path, frame: pd.DataFrame) -> DatasetMetadata:
    storage = DataStorage(data_root)
    paths = storage.dataset_paths(
        dataset_type=DatasetType.BARS,
        symbol=SYMBOL,
        frequency=FREQUENCY,
    )
    storage.write_processed(paths, frame)
    checksum = canonical_checksum(frame, DatasetType.BARS)
    start_time, end_time = time_bounds(frame, DatasetType.BARS)
    metadata = DatasetMetadata(
        dataset_id=paths.dataset_id,
        dataset_type=DatasetType.BARS,
        venue=VENUE_BINANCE,
        market_type=MARKET_TYPE_USDM_PERPETUAL,
        symbol=SYMBOL,
        frequency=FREQUENCY,
        source="test_fixture",
        start_time=start_time,
        end_time=end_time,
        record_count=len(frame),
        data_version=checksum[:16],
        schema_version=SCHEMA_VERSION,
        checksum=checksum,
        created_at=FEATURE_RECORDED_TIME,
        updated_at=FEATURE_RECORDED_TIME,
        validation_status="passed",
        file_paths=[storage.relative(paths.processed_file)],
    )
    Catalog(storage).save(metadata)
    return metadata


@pytest.fixture
def sample_bars() -> pd.DataFrame:
    return make_sample_bars()


@pytest.fixture
def write_bars():
    return write_processed_bars


@pytest.fixture
def processed_bars(data_root: Path, sample_bars: pd.DataFrame, write_bars) -> pd.DataFrame:
    write_bars(data_root, sample_bars)
    return sample_bars


@pytest.fixture
def feature_config():
    return load_feature_config(DEFAULT_CONFIG)


@pytest.fixture
def feature_pipeline_result(
    data_root: Path,
    processed_bars: pd.DataFrame,
    feature_config,
) -> FeatureResult:
    pipeline = FeaturePipeline(data_root)
    return pipeline.run(
        feature_config,
        symbol=SYMBOL,
        frequency=FREQUENCY,
        recorded_time=FEATURE_RECORDED_TIME,
    )
