from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from btc_quant.cli import app
from btc_quant.data.catalog import Catalog
from btc_quant.data.schema import DatasetType
from btc_quant.data.storage import DataStorage

BASE = datetime(2024, 1, 1, tzinfo=UTC)
RUNNER = CliRunner()


def invoke(data_root: Path, *args: str):
    return RUNNER.invoke(app, ["--data-dir", str(data_root), *args])


def bars_args(
    dataset: str = "bars", *, start: str = "2024-01-01T00:00:00Z", end: str = "2024-01-01T04:00:00Z"
):
    return [
        "data",
        "download",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        dataset,
        "--interval",
        "1h",
        "--start",
        start,
        "--end",
        end,
    ]


@pytest.fixture
def cli_env(monkeypatch, adapter_factory):
    monkeypatch.setattr(
        "btc_quant.data.cli.build_adapter",
        lambda: adapter_factory(klines_page_size=2, funding_page_size=2),
    )


def test_cli_download_inspect_validate_and_query(data_root: Path, cli_env):
    result = invoke(data_root, *bars_args())
    assert result.exit_code == 0, result.output
    assert "Dataset: binance.usdm_perpetual.bars.BTCUSDT.1h" in result.output
    assert "Status: downloaded" in result.output
    assert "Records added: 4" in result.output
    assert "Validation: passed" in result.output

    log_files = list((data_root / "logs").glob("app_*.log"))
    assert log_files
    assert any("Downloaded" in path.read_text(encoding="utf-8") for path in log_files)

    storage = DataStorage(data_root)
    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    assert paths.processed_file.exists()
    metadata = Catalog(storage).load(paths.dataset_id)
    assert metadata is not None
    assert metadata.record_count == 4

    inspected = invoke(
        data_root,
        "data",
        "inspect",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "bars",
        "--interval",
        "1h",
    )
    assert inspected.exit_code == 0, inspected.output
    assert "Dataset ID: binance.usdm_perpetual.bars.BTCUSDT.1h" in inspected.output
    assert "Records: 4" in inspected.output
    assert "Validation: passed" in inspected.output
    assert "Data version:" in inspected.output

    validated = invoke(
        data_root,
        "data",
        "validate",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "bars",
        "--interval",
        "1h",
    )
    assert validated.exit_code == 0, validated.output
    assert "Status: passed" in validated.output
    assert "Errors: 0 issue(s)" in validated.output

    queried = invoke(
        data_root,
        "data",
        "query",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "bars",
        "--interval",
        "1h",
        "--start",
        "2024-01-01T00:00:00Z",
        "--end",
        "2024-01-01T02:00:00Z",
    )
    assert queried.exit_code == 0, queried.output
    assert "Rows: 2" in queried.output

    point_in_time = invoke(
        data_root,
        "data",
        "query",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "bars",
        "--interval",
        "1h",
        "--as-of",
        "2024-01-01T00:30:00Z",
    )
    assert point_in_time.exit_code == 0, point_in_time.output
    assert "Rows: 0" in point_in_time.output

    frame = storage.read_processed(paths)
    assert frame is not None
    storage.write_processed(paths, frame.drop(index=1).reset_index(drop=True))
    failed = invoke(
        data_root,
        "data",
        "validate",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "bars",
        "--interval",
        "1h",
    )
    assert failed.exit_code == 1, failed.output
    assert "Status: failed" in failed.output
    assert "missing_bars" in failed.output


def test_cli_download_and_query_funding_without_interval(data_root: Path, cli_env):
    result = invoke(
        data_root,
        "data",
        "download",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "funding",
        "--start",
        "2024-01-01T00:00:00Z",
        "--end",
        "2024-01-01T20:00:00Z",
    )
    assert result.exit_code == 0, result.output
    assert "funding.BTCUSDT.event" in result.output
    assert "Records added: 3" in result.output
    assert "Status: downloaded" in result.output

    inspected = invoke(
        data_root,
        "data",
        "inspect",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "funding",
    )
    assert inspected.exit_code == 0, inspected.output
    assert "Frequency: event" in inspected.output
    assert "Records: 3" in inspected.output

    queried = invoke(
        data_root,
        "data",
        "query",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "funding",
    )
    assert queried.exit_code == 0, queried.output
    assert "Rows: 3" in queried.output


def test_cli_help_lists_data_commands(data_root: Path, cli_env):
    result = invoke(data_root, "data", "--help")
    assert result.exit_code == 0, result.output
    for command in ("download", "validate", "inspect", "query"):
        assert command in result.output
    help_result = invoke(data_root, "data", "download", "--help")
    assert help_result.exit_code == 0, help_result.output
    assert "--incremental" in help_result.output
    assert "--symbol" in help_result.output


def test_cli_rejects_invalid_parameters(data_root: Path, cli_env, api):
    missing_interval = invoke(
        data_root,
        "data",
        "download",
        "--symbol",
        "BTCUSDT",
        "--start",
        "2024-01-01T00:00:00Z",
        "--end",
        "2024-01-01T04:00:00Z",
    )
    assert missing_interval.exit_code != 0
    assert "interval is required" in missing_interval.output

    naive = invoke(
        data_root,
        "data",
        "download",
        "--symbol",
        "BTCUSDT",
        "--interval",
        "1h",
        "--start",
        "2024-01-01T00:00:00",
        "--end",
        "2024-01-01T04:00:00Z",
    )
    assert naive.exit_code != 0
    assert "timezone-aware" in naive.output

    inverted = invoke(
        data_root,
        *bars_args(start="2024-01-01T04:00:00Z", end="2024-01-01T00:00:00Z"),
    )
    assert inverted.exit_code != 0
    assert "later than" in inverted.output

    unknown_dataset = invoke(
        data_root,
        "data",
        "download",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "nope",
        "--interval",
        "1h",
        "--start",
        "2024-01-01T00:00:00Z",
        "--end",
        "2024-01-01T04:00:00Z",
    )
    assert unknown_dataset.exit_code != 0

    funding_with_interval = invoke(
        data_root,
        "data",
        "download",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "funding",
        "--interval",
        "1h",
        "--start",
        "2024-01-01T00:00:00Z",
        "--end",
        "2024-01-01T04:00:00Z",
    )
    assert funding_with_interval.exit_code != 0
    assert "funding is an event dataset" in funding_with_interval.output

    missing = invoke(
        data_root,
        "data",
        "inspect",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "bars",
        "--interval",
        "1h",
    )
    assert missing.exit_code == 1
    assert "has not been downloaded" in missing.output

    missing_validate = invoke(
        data_root,
        "data",
        "validate",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "bars",
        "--interval",
        "1h",
    )
    assert missing_validate.exit_code == 1
    assert api.request_count == 0


def test_cli_rebuild_repairs_schema_1_0_time_semantics(data_root: Path, cli_env):
    downloaded = invoke(data_root, *bars_args())
    assert downloaded.exit_code == 0, downloaded.output
    storage = DataStorage(data_root)
    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    frame = storage.read_processed(paths)
    assert frame is not None
    legacy = frame.copy()
    legacy["event_time"] = legacy["close_time"]
    storage.write_processed(paths, legacy)
    metadata = Catalog(storage).load(paths.dataset_id)
    assert metadata is not None
    metadata.schema_version = "1.0"
    Catalog(storage).save(metadata)

    failed = invoke(
        data_root,
        "data",
        "validate",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "bars",
        "--interval",
        "1h",
    )
    assert failed.exit_code == 1, failed.output
    assert "event_time_mismatch" in failed.output

    rebuilt = invoke(
        data_root,
        "data",
        "rebuild",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "bars",
        "--interval",
        "1h",
    )
    assert rebuilt.exit_code == 0, rebuilt.output
    assert "Status: rebuilt" in rebuilt.output
    assert "Validation: passed" in rebuilt.output

    repaired = storage.read_processed(paths)
    assert repaired is not None
    assert (repaired["event_time"] == repaired["open_time"]).all()
    assert (repaired["available_time"] == repaired["close_time"]).all()

    inspected = invoke(
        data_root,
        "data",
        "inspect",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "bars",
        "--interval",
        "1h",
    )
    assert inspected.exit_code == 0, inspected.output
    assert "Schema version: 1.1" in inspected.output


def test_cli_validate_alignment_and_strict_warnings(data_root: Path, cli_env):
    first = invoke(data_root, *bars_args())
    assert first.exit_code == 0, first.output
    second = invoke(data_root, *bars_args(dataset="mark_price"))
    assert second.exit_code == 0, second.output

    aligned = invoke(
        data_root,
        "data",
        "validate",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "bars",
        "--interval",
        "1h",
        "--align-with",
        "mark_price",
    )
    assert aligned.exit_code == 0, aligned.output
    assert "Status: passed" in aligned.output
    assert "alignment:mark_price" in aligned.output

    storage = DataStorage(data_root)
    paths = storage.dataset_paths(dataset_type=DatasetType.BARS, symbol="BTCUSDT", frequency="1h")
    frame = storage.read_processed(paths)
    assert frame is not None
    frame.loc[len(frame) - 1, ["open", "high", "low", "close"]] = [
        600.0,
        700.0,
        500.0,
        650.0,
    ]
    storage.write_processed(paths, frame)

    warned = invoke(
        data_root,
        "data",
        "validate",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "bars",
        "--interval",
        "1h",
    )
    assert warned.exit_code == 0, warned.output
    assert "Status: warnings" in warned.output
    assert "price_jump" in warned.output

    strict = invoke(
        data_root,
        "data",
        "validate",
        "--symbol",
        "BTCUSDT",
        "--dataset",
        "bars",
        "--interval",
        "1h",
        "--strict",
    )
    assert strict.exit_code == 1, strict.output
    assert "Status: warnings" in strict.output
