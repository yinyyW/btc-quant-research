"""Typer commands for the market-data layer."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import typer

from btc_quant.data.adapters.base import MarketDataAdapter
from btc_quant.data.adapters.binance import BinanceAdapter, BinanceSettings
from btc_quant.data.catalog import Catalog
from btc_quant.data.downloader import (
    DownloadProgress,
    DownloadResult,
    MarketDataDownloader,
)
from btc_quant.data.errors import DataError
from btc_quant.data.query import DataQuery
from btc_quant.data.schema import DatasetType, canonical_frequency, normalize_symbol
from btc_quant.data.settings import DataSettings
from btc_quant.data.storage import DataStorage
from btc_quant.data.types import InvalidTimeError, format_utc, parse_utc
from btc_quant.data.validator import DataValidator, ValidationIssue, ValidationReport
from btc_quant.utils.logger import setup_logger

data_app = typer.Typer(
    help="Download, validate and inspect local market datasets.",
    no_args_is_help=True,
)

_DATASET_ALIASES = {
    "bars": DatasetType.BARS,
    "ohlcv": DatasetType.BARS,
    "bar": DatasetType.BARS,
    "mark": DatasetType.MARK_PRICE,
    "mark_price": DatasetType.MARK_PRICE,
    "index": DatasetType.INDEX_PRICE,
    "index_price": DatasetType.INDEX_PRICE,
    "funding": DatasetType.FUNDING,
}


@dataclass(frozen=True)
class CliContext:
    data_dir: Path


def build_adapter() -> MarketDataAdapter:
    """Build the source adapter used by CLI downloads (monkeypatchable in tests)."""
    return BinanceAdapter(settings=BinanceSettings())


def _resolve_data_dir(ctx: typer.Context) -> Path:
    obj = ctx.obj
    if isinstance(obj, CliContext):
        return obj.data_dir
    if isinstance(obj, Path):
        return obj
    return DataSettings().data_dir


def _storage(ctx: typer.Context) -> DataStorage:
    return DataStorage(_resolve_data_dir(ctx))


def _batch_parameter(message: str, parameter: str) -> typer.BadParameter:
    return typer.BadParameter(message, param_hint=parameter)


def _parse_symbol(value: str) -> str:
    try:
        return normalize_symbol(value)
    except ValueError as exc:
        raise _batch_parameter(str(exc), "--symbol") from exc


def _parse_start_end(start: str, end: str) -> tuple:
    try:
        start_time = parse_utc(start)
        end_time = parse_utc(end)
    except InvalidTimeError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if end_time <= start_time:
        raise typer.BadParameter("--end must be later than --start")
    return start_time, end_time


def _parse_dataset(value: str) -> DatasetType:
    try:
        return _DATASET_ALIASES[value.strip().lower()]
    except KeyError as exc:
        choices = ", ".join(sorted(DatasetType))
        raise typer.BadParameter(f"unknown dataset {value!r}; expected one of: {choices}") from exc


def _parse_optional_time(value: str | None, parameter: str) -> datetime | None:
    if value is None:
        return None
    try:
        return parse_utc(value)
    except InvalidTimeError as exc:
        raise typer.BadParameter(str(exc), param_hint=parameter) from exc


def _parse_frequency(dataset: DatasetType, interval: str | None) -> str:
    try:
        return canonical_frequency(dataset, interval)
    except ValueError as exc:
        raise _batch_parameter(str(exc), "--interval") from exc


def _print_issue(issue: ValidationIssue) -> None:
    typer.echo(f"  [{issue.code}] {issue.message} (count={issue.count})")
    if issue.details:
        typer.echo(
            "      details: "
            + json.dumps(issue.details, ensure_ascii=False, sort_keys=True, default=str)
        )
    for example in issue.examples[:3]:
        typer.echo(f"      example: {example}")


def _print_report(report: ValidationReport) -> None:
    typer.echo(f"Dataset: {report.dataset_id}")
    typer.echo(f"Status: {report.status}")
    typer.echo(f"Records: {report.record_count}")
    if report.start_time is not None and report.end_time is not None:
        typer.echo(f"Time range: {format_utc(report.start_time)} -> {format_utc(report.end_time)}")
    typer.echo(
        f"Errors: {len(report.errors)} issue(s), "
        f"{sum(issue.count for issue in report.errors)} affected record(s)"
    )
    for issue in report.errors:
        _print_issue(issue)
    typer.echo(
        f"Warnings: {len(report.warnings)} issue(s), "
        f"{sum(issue.count for issue in report.warnings)} affected record(s)"
    )
    for issue in report.warnings:
        _print_issue(issue)
    typer.echo("Stats:")
    for key in sorted(report.stats):
        typer.echo(f"  {key}: {report.stats[key]}")


def _print_download_result(result: DownloadResult, storage: DataStorage) -> None:
    typer.echo("")
    typer.echo(f"Dataset: {result.dataset_id}")
    typer.echo(f"Status: {result.status}")
    typer.echo(f"Pages fetched: {result.pages_fetched}")
    typer.echo(f"Raw records fetched: {result.records_fetched}")
    typer.echo(f"Records added: {result.records_added}")
    typer.echo(f"Duplicates skipped: {result.records_duplicated}")
    typer.echo(f"Internal duplicates skipped: {result.records_internal_duplicates}")
    typer.echo(f"Conflicts: {result.conflicts}")
    if result.resumed:
        typer.echo("Resumed an interrupted download session.")
    if result.metadata is not None:
        metadata = result.metadata
        typer.echo(f"Stored records: {metadata.record_count}")
        typer.echo(
            f"Time range: {format_utc(metadata.start_time)} -> {format_utc(metadata.end_time)}"
        )
        typer.echo(f"Data version: {metadata.data_version}")
        typer.echo(
            f"Validation: {metadata.validation_status} "
            f"(errors={metadata.validation_errors}, warnings={metadata.validation_warnings})"
        )
        if result.processed_file:
            typer.echo(f"Processed file: {result.processed_file}")
        typer.echo(f"Raw file count: {len(metadata.raw_file_paths)}")
        typer.echo(f"Session count: {len(metadata.session_ids)}")
        if result.validation is not None:
            typer.echo(
                "Validation report: "
                + str(storage.root / "metadata" / "validation" / f"{metadata.dataset_id}.json")
            )
    else:
        typer.echo("No processed dataset exists for this request.")
    if result.raw_files:
        raw_label = "Raw files used" if result.status == "rebuilt" else "Raw files touched"
        typer.echo(f"{raw_label} ({len(result.raw_files)}):")
        for path in result.raw_files:
            typer.echo(f"  {path}")


@data_app.command("download")
def download(
    ctx: typer.Context,
    symbol: str = typer.Option(..., "--symbol", help="Trading pair, e.g. BTCUSDT."),
    dataset: DatasetType = typer.Option(
        DatasetType.BARS,
        "--dataset",
        help="Dataset: bars, mark_price, index_price or funding.",
    ),
    interval: str | None = typer.Option(
        None,
        "--interval",
        help="Kline interval, e.g. 1h. Required for bar datasets; omit for funding.",
    ),
    start: str = typer.Option(
        ..., "--start", help="Inclusive UTC start, e.g. 2024-01-01T00:00:00Z."
    ),
    end: str = typer.Option(..., "--end", help="Exclusive UTC end, e.g. 2025-01-01T00:00:00Z."),
    incremental: bool = typer.Option(
        True,
        "--incremental/--full",
        help="Only fetch missing ranges (default) or re-fetch the whole range and deduplicate.",
    ),
) -> None:
    """Download historical market data into Raw and Processed Parquet layers."""
    symbol_value = _parse_symbol(symbol)
    frequency = _parse_frequency(dataset, interval)
    start_time, end_time = _parse_start_end(start, end)

    storage = _storage(ctx)
    setup_logger(level="INFO", log_dir=storage.root / "logs")
    adapter = build_adapter()
    try:

        def progress(event: DownloadProgress) -> None:
            if event.raw_file:
                typer.echo(
                    f"  page(s) {event.pages_fetched}, raw records {event.records_fetched}, "
                    f"cursor {format_utc(event.cursor)}, chunk {event.raw_file}"
                )
            else:
                typer.echo(
                    f"  page(s) {event.pages_fetched}, raw records {event.records_fetched}, "
                    f"cursor {format_utc(event.cursor)}"
                )

        downloader = MarketDataDownloader(adapter=adapter, storage=storage)
        result = downloader.download(
            dataset_type=dataset,
            symbol=symbol_value,
            frequency=frequency,
            start=start_time,
            end=end_time,
            incremental=incremental,
            progress=progress,
        )
    except (DataError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        adapter.close()

    _print_download_result(result, storage)
    if result.status == "no_data":
        typer.echo("Error: no market data was returned for the requested range.", err=True)
        raise typer.Exit(code=1)
    if result.metadata is not None and result.metadata.validation_status == "failed":
        typer.echo("Error: downloaded dataset failed validation.", err=True)
        raise typer.Exit(code=1)


@data_app.command("rebuild")
def rebuild(
    ctx: typer.Context,
    symbol: str = typer.Option(..., "--symbol", help="Trading pair, e.g. BTCUSDT."),
    dataset: DatasetType = typer.Option(
        DatasetType.BARS,
        "--dataset",
        help="Dataset: bars, mark_price, index_price or funding.",
    ),
    interval: str | None = typer.Option(
        None,
        "--interval",
        help="Kline interval, e.g. 1h. Required for bar datasets; omit for funding.",
    ),
) -> None:
    """Rebuild Processed from stored Raw chunks without network access."""
    symbol_value = _parse_symbol(symbol)
    frequency = _parse_frequency(dataset, interval)
    storage = _storage(ctx)
    setup_logger(level="INFO", log_dir=storage.root / "logs")
    adapter = build_adapter()
    try:
        downloader = MarketDataDownloader(adapter=adapter, storage=storage)
        result = downloader.rebuild(
            dataset_type=dataset,
            symbol=symbol_value,
            frequency=frequency,
        )
    except (DataError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        adapter.close()

    typer.echo("Rebuilt Processed from stored Raw chunks (no network request).")
    _print_download_result(result, storage)
    if result.metadata is not None and result.metadata.validation_status == "failed":
        typer.echo("Error: rebuilt dataset failed validation.", err=True)
        raise typer.Exit(code=1)


@data_app.command("validate")
def validate(
    ctx: typer.Context,
    symbol: str = typer.Option(..., "--symbol", help="Trading pair, e.g. BTCUSDT."),
    dataset: DatasetType = typer.Option(
        DatasetType.BARS,
        "--dataset",
        help="Dataset: bars, mark_price, index_price or funding.",
    ),
    interval: str | None = typer.Option(
        None,
        "--interval",
        help="Kline interval, e.g. 1h. Required for bar datasets; omit for funding.",
    ),
    align_with: list[str] | None = typer.Option(
        None,
        "--align-with",
        help="Optional companion dataset type to check timestamp alignment against. "
        "Repeat the option for multiple datasets.",
    ),
    strict: bool = typer.Option(
        False, "--strict", help="Return a non-zero exit code when there are warnings."
    ),
) -> None:
    """Validate a stored dataset and display errors, warnings and statistics."""
    symbol_value = _parse_symbol(symbol)
    frequency = _parse_frequency(dataset, interval)
    companions = [_parse_dataset(value) for value in (align_with or [])]

    storage = _storage(ctx)
    setup_logger(level="INFO", log_dir=storage.root / "logs")
    validator = DataValidator(storage)
    try:
        report = validator.validate_dataset(
            dataset_type=dataset,
            symbol=symbol_value,
            frequency=frequency,
            align_with=companions,
        )
    except (DataError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    _print_report(report)
    if report.status == "failed" or (strict and report.status == "warnings"):
        raise typer.Exit(code=1)


@data_app.command("inspect")
def inspect(
    ctx: typer.Context,
    symbol: str = typer.Option(..., "--symbol", help="Trading pair, e.g. BTCUSDT."),
    dataset: DatasetType = typer.Option(
        DatasetType.BARS,
        "--dataset",
        help="Dataset: bars, mark_price, index_price or funding.",
    ),
    interval: str | None = typer.Option(
        None,
        "--interval",
        help="Kline interval, e.g. 1h. Required for bar datasets; omit for funding.",
    ),
) -> None:
    """Show metadata and stored coverage of a local dataset."""
    symbol_value = _parse_symbol(symbol)
    frequency = _parse_frequency(dataset, interval)
    storage = _storage(ctx)
    catalog = Catalog(storage)
    paths = storage.dataset_paths(dataset_type=dataset, symbol=symbol_value, frequency=frequency)
    metadata = catalog.load(paths.dataset_id)
    if metadata is None:
        typer.echo(f"Error: dataset {paths.dataset_id} has not been downloaded yet.", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Dataset ID: {metadata.dataset_id}")
    typer.echo(f"Dataset type: {metadata.dataset_type.value}")
    typer.echo(f"Venue / market type: {metadata.venue} / {metadata.market_type}")
    typer.echo(f"Symbol: {metadata.symbol}")
    typer.echo(f"Frequency: {metadata.frequency}")
    typer.echo(f"Source: {metadata.source}")
    if metadata.source_endpoints:
        typer.echo(f"Endpoints: {', '.join(metadata.source_endpoints)}")
    typer.echo(f"Records: {metadata.record_count}")
    typer.echo(f"Time range: {format_utc(metadata.start_time)} -> {format_utc(metadata.end_time)}")
    typer.echo(f"Data version: {metadata.data_version}")
    typer.echo(f"Schema version: {metadata.schema_version}")
    typer.echo(f"Checksum: {metadata.checksum}")
    typer.echo(
        f"Validation: {metadata.validation_status} "
        f"(errors={metadata.validation_errors}, warnings={metadata.validation_warnings})"
    )
    if metadata.validation_report_path:
        typer.echo(f"Validation report: {metadata.validation_report_path}")
    typer.echo(
        f"Created: {format_utc(metadata.created_at)} | Updated: {format_utc(metadata.updated_at)}"
    )
    typer.echo(f"Processed files: {', '.join(metadata.file_paths)}")
    typer.echo(f"Raw file count: {len(metadata.raw_file_paths)}")
    typer.echo(f"Session count: {len(metadata.session_ids)}")


@data_app.command("query")
def query(
    ctx: typer.Context,
    symbol: str = typer.Option(..., "--symbol", help="Trading pair, e.g. BTCUSDT."),
    dataset: DatasetType = typer.Option(
        DatasetType.BARS,
        "--dataset",
        help="Dataset: bars, mark_price, index_price or funding.",
    ),
    interval: str | None = typer.Option(
        None,
        "--interval",
        help="Kline interval, e.g. 1h. Required for bar datasets; omit for funding.",
    ),
    start: str | None = typer.Option(
        None, "--start", help="Optional inclusive UTC start of the primary timestamp."
    ),
    end: str | None = typer.Option(
        None, "--end", help="Optional exclusive UTC end of the primary timestamp."
    ),
    as_of: str | None = typer.Option(
        None,
        "--as-of",
        help="Optional decision time: only rows with available_time <= as-of are returned.",
    ),
    limit: int | None = typer.Option(
        None, "--limit", min=1, help="Maximum number of rows to display."
    ),
) -> None:
    """Query a stored dataset through DuckDB and print the resulting rows."""
    symbol_value = _parse_symbol(symbol)
    frequency = _parse_frequency(dataset, interval)
    start_time = _parse_optional_time(start, "--start")
    end_time = _parse_optional_time(end, "--end")
    as_of_time = _parse_optional_time(as_of, "--as-of")
    storage = _storage(ctx)
    try:
        frame = DataQuery(storage).query(
            symbol=symbol_value,
            dataset_type=dataset,
            frequency=frequency,
            start=start_time,
            end=end_time,
            as_of=as_of_time,
        )
    except (DataError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Rows: {len(frame)}")
    if frame.empty:
        return
    display = frame.head(limit) if limit is not None else frame
    typer.echo(display.to_string(index=False))
