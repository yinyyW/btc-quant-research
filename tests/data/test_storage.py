from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest
from pydantic import ValidationError

from btc_quant.data.catalog import Catalog, DatasetMetadata
from btc_quant.data.errors import StorageError
from btc_quant.data.normalizer import build_ohlcv_record, records_to_frame
from btc_quant.data.schema import RAW_COLUMNS, DatasetType
from btc_quant.data.storage import DataStorage

BASE = datetime(2024, 1, 1, tzinfo=UTC)
RECORDED = datetime(2024, 2, 1, tzinfo=UTC)


def _frame():
    record = build_ohlcv_record(
        venue="binance",
        market_type="usdm_perpetual",
        symbol="BTCUSDT",
        frequency="1h",
        open_time=BASE,
        close_time=BASE + timedelta(hours=1),
        open_price=100,
        high=102,
        low=99,
        close=101,
        volume=10,
        quote_volume=1010,
        trade_count=5,
        taker_buy_base_volume=4,
        taker_buy_quote_volume=404,
        recorded_time=RECORDED,
    )
    return records_to_frame([record], DatasetType.BARS)


def test_raw_chunk_round_trip_preserves_original_payload(storage: DataStorage):
    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    raw_record = '{"openTime":1704067200000,"close":"101.00","vendorField":"kept"}'
    rows = [
        {
            "venue": "binance",
            "market_type": "usdm_perpetual",
            "dataset_type": "bars",
            "symbol": "BTCUSDT",
            "frequency": "1h",
            "source": "binance_usdm_futures_rest",
            "endpoint": "/fapi/v1/klines",
            "request_params": '{"limit":2}',
            "page_index": 0,
            "fetched_at": RECORDED,
            "raw_record": raw_record,
        }
    ]
    path = storage.write_raw_chunk(paths, "session-1", 0, rows)
    assert storage.relative(path).endswith("session-1/part-0000.parquet")
    loaded = storage.read_raw_chunk(path)
    assert list(loaded.columns) == RAW_COLUMNS
    assert loaded.iloc[0]["raw_record"] == raw_record
    assert loaded.iloc[0]["fetched_at"] == pd.Timestamp(RECORDED)
    assert str(loaded["fetched_at"].dt.tz) == "UTC"

    with pytest.raises(StorageError, match="refusing to overwrite"):
        storage.write_raw_chunk(paths, "session-1", 0, rows)


def test_processed_round_trip_keeps_canonical_types(storage: DataStorage):
    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    frame = _frame()
    stored = storage.write_processed(paths, frame)
    assert stored == paths.processed_file
    loaded = storage.read_processed(paths)
    assert loaded is not None
    assert list(loaded.columns) == list(frame.columns)
    assert len(loaded) == 1
    assert str(loaded["recorded_time"].dt.tz) == "UTC"
    assert loaded.iloc[0]["close"] == pytest.approx(101.0)


def test_write_processed_rejects_missing_columns(storage: DataStorage):
    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    with pytest.raises(StorageError, match="without columns"):
        storage.write_processed(paths, pd.DataFrame({"venue": ["binance"]}))


def test_metadata_round_trip_and_utc_enforcement(storage: DataStorage):
    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    metadata = DatasetMetadata(
        dataset_id=paths.dataset_id,
        dataset_type=DatasetType.BARS,
        venue="binance",
        market_type="usdm_perpetual",
        symbol="BTCUSDT",
        frequency="1h",
        source="binance_usdm_futures_rest",
        start_time=BASE,
        end_time=BASE,
        record_count=1,
        data_version="abcdef0123456789",
        checksum="abcdef0123456789" * 4,
        created_at=RECORDED,
        updated_at=RECORDED,
        validation_status="passed",
        file_paths=[storage.relative(paths.processed_file)],
    )
    catalog = Catalog(storage)
    catalog.save(metadata)
    loaded = catalog.load(paths.dataset_id)
    assert loaded is not None
    assert loaded.dataset_id == paths.dataset_id
    assert loaded.start_time == BASE
    assert catalog.list() == [loaded]

    with pytest.raises(ValidationError):
        DatasetMetadata(
            dataset_id="x",
            dataset_type=DatasetType.BARS,
            venue="binance",
            market_type="usdm_perpetual",
            symbol="BTCUSDT",
            frequency="1h",
            source="test",
            start_time=datetime(2024, 1, 1),
            end_time=datetime(2024, 1, 1),
            record_count=0,
            data_version="v",
            checksum="c",
            created_at=datetime(2024, 1, 1),
            updated_at=datetime(2024, 1, 1),
        )


def test_checkpoint_lookup_finds_latest_in_progress_session(storage: DataStorage):
    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    base_checkpoint = {
        "dataset_id": paths.dataset_id,
        "status": "in_progress",
        "session_id": "a",
        "updated_at": "2024-02-01T00:00:00Z",
    }
    storage.save_checkpoint(paths, "a", base_checkpoint)
    later = dict(base_checkpoint, session_id="b", updated_at="2024-02-01T00:01:00Z")
    storage.save_checkpoint(paths, "b", later)
    completed = dict(base_checkpoint, session_id="c", status="completed")
    storage.save_checkpoint(paths, "c", completed)

    found = storage.find_in_progress_session(paths)
    assert found is not None
    session_id, checkpoint = found
    assert session_id == "b"
    assert checkpoint["status"] == "in_progress"
