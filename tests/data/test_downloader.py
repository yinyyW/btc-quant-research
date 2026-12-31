import json
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from btc_quant.data.catalog import Catalog
from btc_quant.data.downloader import MarketDataDownloader
from btc_quant.data.errors import DownloadError, StorageError
from btc_quant.data.query import DataQuery
from btc_quant.data.schema import DatasetType, normalize_symbol
from btc_quant.data.storage import DataStorage
from btc_quant.data.validator import DataValidator

BASE = datetime(2024, 1, 1, tzinfo=UTC)
CLOCK = datetime(2024, 2, 1, tzinfo=UTC)


def _download_bars(
    downloader: MarketDataDownloader, *, start=BASE, end=BASE + timedelta(hours=6), incremental=True
):
    return downloader.download(
        dataset_type=DatasetType.BARS,
        symbol="BTCUSDT",
        frequency="1h",
        start=start,
        end=end,
        incremental=incremental,
    )


def test_download_ohlcv_writes_both_layers_and_metadata(storage: DataStorage, make_downloader):
    downloader = make_downloader(klines_page_size=2, pages_per_chunk=1)
    result = _download_bars(downloader, end=BASE + timedelta(hours=6))
    assert result.status == "downloaded"
    assert result.pages_fetched == 3
    assert result.records_fetched == 6
    assert result.records_added == 6
    assert result.records_duplicated == 0
    assert result.conflicts == 0
    assert len(result.raw_files) == 3
    assert result.processed_file is not None

    metadata = result.metadata
    assert metadata is not None
    assert metadata.dataset_id == "binance.usdm_perpetual.bars.BTCUSDT.1h"
    assert metadata.record_count == 6
    assert metadata.start_time == BASE
    assert metadata.end_time == BASE + timedelta(hours=5)
    assert metadata.schema_version == "1.1"
    assert len(metadata.checksum) == 64
    assert metadata.data_version == metadata.checksum[:16]
    assert len(metadata.raw_file_paths) == 3
    assert metadata.validation_status == "passed"
    assert metadata.validation_errors == 0
    assert metadata.validation_warnings == 0
    assert metadata.source == "binance_usdm_futures_rest"
    assert metadata.source_endpoints == ["/fapi/v1/klines"]

    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    assert paths.processed_file.exists()
    assert paths.metadata_file.exists()
    assert paths.validation_report_file.exists()

    processed = storage.read_processed(paths)
    assert processed is not None
    assert len(processed) == 6
    assert str(processed["open_time"].dt.tz) == "UTC"
    assert str(processed["recorded_time"].dt.tz) == "UTC"
    assert list(processed["open_time"]) == [BASE + timedelta(hours=i) for i in range(6)]
    assert (processed["event_time"] == processed["open_time"]).all()
    assert (processed["available_time"] == processed["close_time"]).all()
    assert (processed["event_time"] != processed["available_time"]).all()

    raw_frames = [storage.read_raw_chunk(storage.resolve(path)) for path in metadata.raw_file_paths]
    assert sum(len(frame) for frame in raw_frames) == 6
    raw_records = [json.loads(value) for frame in raw_frames for value in frame["raw_record"]]
    assert raw_records[0][0] == int(BASE.timestamp() * 1000)
    assert raw_frames[0]["endpoint"].iloc[0] == "/fapi/v1/klines"


def test_download_progress_callback_is_called_per_chunk(api, make_downloader):
    events = []
    downloader = make_downloader(klines_page_size=2, pages_per_chunk=1)
    result = downloader.download(
        dataset_type=DatasetType.BARS,
        symbol="BTCUSDT",
        frequency="1h",
        start=BASE,
        end=BASE + timedelta(hours=6),
        progress=events.append,
    )
    assert result.records_fetched == 6
    assert len(events) == 3
    assert events[-1].pages_fetched == 3
    assert events[-1].records_fetched == 6
    assert events[-1].raw_file is not None


def test_download_mark_index_and_funding(storage: DataStorage, make_downloader, api):
    bars_paths = storage.dataset_paths(
        dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h"
    )
    assert bars_paths.dataset_id.endswith("bars.BTCUSDT.1h")

    for dataset_type in (DatasetType.MARK_PRICE, DatasetType.INDEX_PRICE):
        downloader = make_downloader(klines_page_size=2, pages_per_chunk=1)
        result = downloader.download(
            dataset_type=dataset_type,
            symbol="BTCUSDT",
            frequency="1h",
            start=BASE,
            end=BASE + timedelta(hours=4),
        )
        assert result.status == "downloaded"
        assert result.records_added == 4
        assert result.metadata is not None
        assert result.metadata.validation_status == "passed"
        paths = storage.dataset_paths(dataset_type=dataset_type, symbol="BTCUSDT", frequency="1h")
        frame = storage.read_processed(paths)
        assert frame is not None
        assert len(frame) == 4
        assert "volume" not in frame.columns
        assert frame["available_time"].iloc[0] == frame["close_time"].iloc[0]
        queried = DataQuery(storage).query(
            symbol="BTCUSDT", dataset_type=dataset_type, frequency="1h"
        )
        assert len(queried) == 4

    funding_downloader = make_downloader(funding_page_size=2, pages_per_chunk=1)
    funding_result = funding_downloader.download(
        dataset_type=DatasetType.FUNDING,
        symbol="BTCUSDT",
        frequency=None,
        start=BASE,
        end=BASE + timedelta(hours=20),
    )
    assert funding_result.status == "downloaded"
    assert funding_result.records_added == 3
    assert funding_result.metadata is not None
    assert funding_result.metadata.frequency == "event"
    assert funding_result.metadata.dataset_id.endswith("funding.BTCUSDT.event")
    funding_paths = storage.dataset_paths(
        dataset_type=DatasetType.FUNDING, symbol="BTCUSDT", frequency="event"
    )
    funding = storage.read_processed(funding_paths)
    assert funding is not None
    assert list(funding["funding_time"]) == [
        BASE,
        BASE + timedelta(hours=8),
        BASE + timedelta(hours=16),
    ]
    assert (funding["event_time"] == funding["funding_time"]).all()
    assert (funding["available_time"] == funding["funding_time"]).all()
    assert (funding["recorded_time"] > funding["available_time"]).all()
    assert funding["mark_price"].iloc[0] == pytest.approx(40000.0)
    queried_funding = DataQuery(storage).query(symbol="BTCUSDT", dataset_type=DatasetType.FUNDING)
    assert len(queried_funding) == 3

    paths = [path for path, _ in api.requests]
    assert "/fapi/v1/markPriceKlines" in paths
    assert "/fapi/v1/indexPriceKlines" in paths
    assert "/fapi/v1/fundingRate" in paths


def test_interrupted_download_resumes_from_checkpoint(storage: DataStorage, make_downloader, api):
    api.fail_on_request_numbers = {3}
    downloader = make_downloader(klines_page_size=2, pages_per_chunk=1)
    with pytest.raises(DownloadError):
        _download_bars(downloader, end=BASE + timedelta(hours=6))

    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    assert not paths.processed_file.exists()
    checkpoint = storage.find_in_progress_session(paths)
    assert checkpoint is not None
    session_id, payload = checkpoint
    assert len(payload["raw_files"]) == 2
    assert payload["pending_ranges"] == [
        [
            (BASE + timedelta(hours=4)).isoformat().replace("+00:00", "Z"),
            (BASE + timedelta(hours=6)).isoformat().replace("+00:00", "Z"),
        ]
    ]

    result = _download_bars(downloader, end=BASE + timedelta(hours=6))
    assert result.resumed is True
    assert result.status == "downloaded"
    assert result.pages_fetched == 3
    assert result.records_fetched == 6
    assert result.records_added == 6
    assert result.records_duplicated == 0
    assert len(result.raw_files) == 3
    assert result.metadata is not None
    assert result.metadata.record_count == 6
    assert result.metadata.validation_status == "passed"
    assert storage.find_in_progress_session(paths) is None
    assert len(api.requests) == 4
    assert api.requests[3][0] == "/fapi/v1/klines"
    assert api.requests[3][1]["startTime"] == str(
        int((BASE + timedelta(hours=4)).timestamp() * 1000)
    )


def test_incremental_extension_and_repeat_download_are_idempotent(
    storage: DataStorage, make_downloader, api
):
    downloader = make_downloader(klines_page_size=2, pages_per_chunk=1)
    first = _download_bars(downloader, end=BASE + timedelta(hours=4))
    assert first.records_added == 4
    assert len(api.requests) == 2
    first_raw_count = len(first.metadata.raw_file_paths)

    second = _download_bars(downloader, end=BASE + timedelta(hours=8))
    assert second.status == "downloaded"
    assert second.records_fetched == 4
    assert second.records_added == 4
    assert len(api.requests) == 4
    assert api.requests[2][1]["startTime"] == str(
        int((BASE + timedelta(hours=4)).timestamp() * 1000)
    )
    assert second.metadata.record_count == 8
    assert second.metadata.raw_file_paths[:first_raw_count] == first.metadata.raw_file_paths
    assert second.metadata.start_time == BASE
    assert second.metadata.end_time == BASE + timedelta(hours=7)

    requests_before_repeat = len(api.requests)
    repeated = _download_bars(downloader, end=BASE + timedelta(hours=8))
    assert repeated.status == "up_to_date"
    assert repeated.pages_fetched == 0
    assert repeated.records_fetched == 0
    assert len(api.requests) == requests_before_repeat
    assert repeated.metadata.record_count == 8
    assert repeated.metadata.data_version == second.metadata.data_version

    full = _download_bars(downloader, end=BASE + timedelta(hours=8), incremental=False)
    assert full.status == "downloaded"
    assert full.records_fetched == 8
    assert full.records_added == 0
    assert full.records_duplicated == 8
    assert full.conflicts == 0
    assert full.metadata.record_count == 8
    assert full.metadata.data_version == second.metadata.data_version
    assert len(full.metadata.raw_file_paths) > len(second.metadata.raw_file_paths)
    assert full.metadata.validation_status == "passed"


def test_duplicate_conflicts_keep_existing_processed_values(
    storage: DataStorage, make_downloader, api
):
    downloader = make_downloader(klines_page_size=2, pages_per_chunk=1)
    first = _download_bars(downloader, end=BASE + timedelta(hours=4))
    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    before = storage.read_processed(paths)
    assert before is not None
    first_version = first.metadata.data_version

    api.version = 1
    second = _download_bars(downloader, end=BASE + timedelta(hours=4), incremental=False)
    assert second.records_fetched == 4
    assert second.records_added == 0
    assert second.records_duplicated == 4
    assert second.conflicts == 4
    assert second.metadata.record_count == 4
    assert second.metadata.data_version == first_version

    after = storage.read_processed(paths)
    assert after is not None
    pd.testing.assert_frame_equal(before.reset_index(drop=True), after.reset_index(drop=True))

    raw_records = [
        json.loads(value)
        for relative in second.metadata.raw_file_paths
        for value in storage.read_raw_chunk(storage.resolve(relative))["raw_record"]
    ]
    assert len(raw_records) == 8
    open_prices = {round(float(record[1]), 2) for record in raw_records}
    assert len(open_prices) >= 2


def test_unfinished_bar_is_not_published_and_as_of_query_respects_availability(
    storage: DataStorage, make_downloader
):
    early_clock = BASE + timedelta(hours=3, minutes=30)
    downloader = make_downloader(
        klines_page_size=2,
        pages_per_chunk=1,
        transport_clock=early_clock,
        clock=early_clock,
    )
    result = _download_bars(downloader, end=BASE + timedelta(hours=4))
    assert result.records_fetched == 4
    assert result.records_added == 3
    assert result.metadata.record_count == 3
    assert result.metadata.end_time == BASE + timedelta(hours=2)
    assert result.metadata.validation_status == "passed"

    query = DataQuery(storage)
    everything = query.query(symbol="BTCUSDT", dataset_type=DatasetType.BARS, frequency="1h")
    assert len(everything) == 3
    as_of_two_thirty = query.query(
        symbol="BTCUSDT",
        dataset_type=DatasetType.BARS,
        frequency="1h",
        as_of=BASE + timedelta(hours=2, minutes=30),
    )
    assert list(as_of_two_thirty["open_time"]) == [
        BASE,
        BASE + timedelta(hours=1),
    ]
    as_of_before_close = query.query(
        symbol="BTCUSDT",
        dataset_type=DatasetType.BARS,
        frequency="1h",
        as_of=BASE + timedelta(minutes=30),
    )
    assert as_of_before_close.empty

    late_clock = BASE + timedelta(hours=5)
    second_downloader = make_downloader(
        klines_page_size=2,
        pages_per_chunk=1,
        transport_clock=late_clock,
        clock=late_clock,
    )
    resumed = _download_bars(second_downloader, end=BASE + timedelta(hours=4))
    assert resumed.records_fetched == 1
    assert resumed.records_added == 1
    assert resumed.metadata.record_count == 4
    assert resumed.metadata.end_time == BASE + timedelta(hours=3)
    assert resumed.status == "downloaded"


def test_full_download_fills_internal_gaps_while_incremental_does_not(
    storage: DataStorage, make_downloader, api
):
    downloader = make_downloader(klines_page_size=2, pages_per_chunk=1)
    _download_bars(downloader, end=BASE + timedelta(hours=4))
    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    frame = storage.read_processed(paths)
    assert frame is not None
    storage.write_processed(paths, frame.drop(index=1).reset_index(drop=True))

    requests_before = len(api.requests)
    incremental = _download_bars(downloader, end=BASE + timedelta(hours=4))
    assert incremental.status == "up_to_date"
    assert len(api.requests) == requests_before
    assert len(storage.read_processed(paths)) == 3

    full = _download_bars(downloader, end=BASE + timedelta(hours=4), incremental=False)
    assert full.records_fetched == 4
    assert full.records_added == 1
    assert full.records_duplicated == 3
    assert full.metadata.record_count == 4
    assert full.metadata.validation_status == "passed"


def test_funding_incremental_download_resumes_after_last_settlement(
    storage: DataStorage, make_downloader, api
):
    downloader = make_downloader(funding_page_size=2, pages_per_chunk=1)
    first = downloader.download(
        dataset_type=DatasetType.FUNDING,
        symbol="BTCUSDT",
        frequency=None,
        start=BASE,
        end=BASE + timedelta(hours=12),
    )
    assert first.records_added == 2
    assert first.metadata.end_time == BASE + timedelta(hours=8)

    second = downloader.download(
        dataset_type=DatasetType.FUNDING,
        symbol="BTCUSDT",
        frequency=None,
        start=BASE,
        end=BASE + timedelta(hours=20),
    )
    assert second.records_fetched == 1
    assert second.records_added == 1
    assert second.metadata.record_count == 3
    assert second.metadata.end_time == BASE + timedelta(hours=16)
    assert api.requests[-1][0] == "/fapi/v1/fundingRate"
    assert api.requests[-1][1]["startTime"] == str(
        int((BASE + timedelta(hours=8)).timestamp() * 1000) + 1
    )


def test_rebuild_restores_time_semantics_and_preserves_raw(storage: DataStorage, make_downloader):
    downloader = make_downloader(klines_page_size=2, pages_per_chunk=1)
    first = _download_bars(downloader, end=BASE + timedelta(hours=4))
    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    raw_before = {
        path: storage.resolve(path).read_bytes() for path in first.metadata.raw_file_paths
    }
    processed = storage.read_processed(paths)
    assert processed is not None
    recorded_before = processed["recorded_time"].copy()

    # Simulate data written by schema 1.0 (event_time was close_time).
    legacy = processed.copy()
    legacy["event_time"] = legacy["close_time"]
    storage.write_processed(paths, legacy)
    metadata = Catalog(storage).load(paths.dataset_id)
    assert metadata is not None
    metadata.schema_version = "1.0"
    Catalog(storage).save(metadata)

    with pytest.raises(StorageError, match="schema_version"):
        _download_bars(downloader, end=BASE + timedelta(hours=4))

    report = DataValidator(storage, clock=lambda: CLOCK).validate_dataset(
        dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h"
    )
    assert report.status == "failed"
    assert any(issue.code == "event_time_mismatch" for issue in report.errors)

    rebuilt = downloader.rebuild(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    assert rebuilt.status == "rebuilt"
    assert rebuilt.validation is not None
    assert rebuilt.validation.status == "passed"
    assert rebuilt.metadata is not None
    assert rebuilt.metadata.schema_version == "1.1"
    assert rebuilt.metadata.record_count == 4

    frame = storage.read_processed(paths)
    assert frame is not None
    assert (frame["event_time"] == frame["open_time"]).all()
    assert (frame["available_time"] == frame["close_time"]).all()
    pd.testing.assert_series_equal(frame["recorded_time"], recorded_before)
    raw_after = {
        path: storage.resolve(path).read_bytes() for path in rebuilt.metadata.raw_file_paths
    }
    assert raw_after == raw_before


def test_validate_dataset_updates_metadata_and_report(storage: DataStorage, make_downloader):
    downloader = make_downloader(klines_page_size=2, pages_per_chunk=1)
    _download_bars(downloader, end=BASE + timedelta(hours=4))
    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    frame = storage.read_processed(paths)
    assert frame is not None
    storage.write_processed(paths, frame.drop(index=1).reset_index(drop=True))

    validator = DataValidator(storage, clock=lambda: CLOCK)
    report = validator.validate_dataset(
        dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h"
    )
    assert report.status == "failed"
    assert any(issue.code == "missing_bars" for issue in report.errors)
    assert report.stats["missing_count"] == 1
    metadata = Catalog(storage).load(paths.dataset_id)
    assert metadata is not None
    assert metadata.validation_status == "failed"
    assert metadata.validation_errors >= 1
    assert metadata.validation_report_path is not None
    saved_report = storage.read_json(storage.resolve(metadata.validation_report_path))
    assert saved_report["status"] == "failed"
    assert any(issue["code"] == "missing_bars" for issue in saved_report["errors"])


def test_validate_dataset_checks_alignment_with_companion(storage: DataStorage, make_downloader):
    downloader = make_downloader(klines_page_size=2, pages_per_chunk=1)
    for dataset_type in (DatasetType.BARS, DatasetType.MARK_PRICE):
        downloader.download(
            dataset_type=dataset_type,
            symbol="BTCUSDT",
            frequency="1h",
            start=BASE,
            end=BASE + timedelta(hours=4),
        )
    mark_paths = storage.dataset_paths(
        dataset_type=DatasetType.MARK_PRICE, symbol="BTCUSDT", frequency="1h"
    )
    mark = storage.read_processed(mark_paths)
    assert mark is not None
    shifted = mark.copy()
    for column in ("open_time", "close_time", "event_time", "available_time"):
        shifted[column] = shifted[column] + pd.Timedelta(minutes=30)
    storage.write_processed(mark_paths, shifted)

    validator = DataValidator(storage, clock=lambda: CLOCK)
    report = validator.validate_dataset(
        dataset_type=DatasetType.MARK_PRICE,
        symbol="BTCUSDT",
        frequency="1h",
        align_with=[DatasetType.BARS],
    )
    assert report.status == "warnings"
    assert all(issue.severity == "warning" for issue in report.warnings)
    assert any(issue.code == "alignment_mismatch" for issue in report.warnings)
    assert "alignment:bars" in report.stats
    metadata = Catalog(storage).load(mark_paths.dataset_id)
    assert metadata is not None
    assert metadata.validation_status == "warnings"
    assert metadata.validation_warnings >= 1


def test_download_rejects_naive_and_inverted_ranges(make_downloader, storage: DataStorage):
    downloader = make_downloader()
    with pytest.raises(ValueError):
        downloader.download(
            dataset_type=DatasetType.BARS,
            symbol="BTCUSDT",
            frequency="1h",
            start=datetime(2024, 1, 1),
            end=BASE + timedelta(hours=2),
        )
    with pytest.raises(ValueError, match="later"):
        downloader.download(
            dataset_type=DatasetType.BARS,
            symbol="BTCUSDT",
            frequency="1h",
            start=BASE + timedelta(hours=2),
            end=BASE,
        )
    with pytest.raises(ValueError, match="interval is required"):
        downloader.download(
            dataset_type=DatasetType.BARS,
            symbol="BTCUSDT",
            frequency=None,
            start=BASE,
            end=BASE + timedelta(hours=2),
        )
    with pytest.raises(ValueError, match="no Kline interval"):
        downloader.download(
            dataset_type=DatasetType.FUNDING,
            symbol="BTCUSDT",
            frequency="1h",
            start=BASE,
            end=BASE + timedelta(hours=2),
        )
    with pytest.raises(ValueError):
        normalize_symbol("bad symbol")
