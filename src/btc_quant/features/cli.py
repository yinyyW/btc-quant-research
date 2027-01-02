"""Typer commands for the feature layer."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import typer

from btc_quant.data.errors import DataError
from btc_quant.data.schema import DatasetType, canonical_frequency, normalize_symbol
from btc_quant.data.settings import DataSettings
from btc_quant.data.types import InvalidTimeError, parse_utc
from btc_quant.features.errors import FeatureError
from btc_quant.features.pipeline import FeaturePipeline
from btc_quant.features.registry import default_registry, load_feature_config
from btc_quant.features.storage import FeatureStorage

features_app = typer.Typer(
    help="Calculate, inspect and query local research features.",
    no_args_is_help=True,
)

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_CONFIG = _PROJECT_ROOT / "configs" / "features" / "default.json"


def _resolve_data_dir(ctx: typer.Context) -> Path:
    obj = ctx.obj
    if obj is not None:
        candidate = getattr(obj, "data_dir", None)
        if candidate is not None:
            return Path(candidate)
        if isinstance(obj, Path):
            return obj
    return DataSettings().data_dir


def _parse_optional_time(value: str | None, parameter: str) -> datetime | None:
    if value is None:
        return None
    try:
        return parse_utc(value)
    except InvalidTimeError as exc:
        raise typer.BadParameter(str(exc), param_hint=parameter) from exc


def _parse_symbol(value: str) -> str:
    try:
        return normalize_symbol(value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--symbol") from exc


def _parse_frequency(value: str) -> str:
    try:
        return canonical_frequency(DatasetType.BARS, value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--frequency") from exc


@features_app.command("list")
def list_algorithms() -> None:
    """List feature algorithms registered in this build."""
    for algorithm in default_registry().algorithms():
        typer.echo(
            f"{algorithm.key:14s} version={algorithm.version} "
            f"name={algorithm.name_prefix}_<window> min_window={algorithm.min_window}"
        )


@features_app.command("calculate")
def calculate(
    ctx: typer.Context,
    config: Path = typer.Option(
        _DEFAULT_CONFIG,
        "--config",
        "-c",
        help="Feature-set JSON configuration.",
    ),
    symbol: str = typer.Option("BTCUSDT", "--symbol", help="Market symbol."),
    frequency: str = typer.Option("1h", "--frequency", help="Bar frequency."),
    start: str | None = typer.Option(None, "--start", help="Inclusive event_time lower bound."),
    end: str | None = typer.Option(None, "--end", help="Exclusive event_time upper bound."),
    as_of: str | None = typer.Option(None, "--as-of", help="Only inputs available by this time."),
) -> None:
    """Calculate configured features from Processed bars and persist them."""
    try:
        symbol = _parse_symbol(symbol)
        frequency = _parse_frequency(frequency)
        start_time = _parse_optional_time(start, "--start")
        end_time = _parse_optional_time(end, "--end")
        as_of_time = _parse_optional_time(as_of, "--as-of")
        feature_config = load_feature_config(config)
        pipeline = FeaturePipeline(_resolve_data_dir(ctx))
        result = pipeline.run(
            feature_config,
            symbol=symbol,
            frequency=frequency,
            start=start_time,
            end=end_time,
            as_of=as_of_time,
        )
    except (FeatureError, DataError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    metadata = result.metadata
    if metadata is None:
        typer.echo("Error: feature metadata was not produced", err=True)
        raise typer.Exit(code=1)
    storage = FeatureStorage(pipeline.data_root)
    typer.echo(f"Feature set version: {result.feature_set_version}")
    typer.echo(f"Symbol/frequency: {result.symbol} {result.frequency}")
    for dataset in result.input_datasets:
        typer.echo(
            f"Input: {dataset['dataset_id']} "
            f"data_version={dataset['data_version']} schema={dataset['schema_version']}"
        )
    typer.echo(f"Features: {len(result.feature_names)}")
    typer.echo(f"Rows: {metadata.record_count}")
    typer.echo(f"Event range: {metadata.start_time.isoformat()} -> {metadata.end_time.isoformat()}")
    parquet_path = storage.parquet_path(result.symbol, result.frequency, result.feature_set_version)
    metadata_path = storage.metadata_path(
        result.symbol, result.frequency, result.feature_set_version
    )
    typer.echo(f"Parquet: {parquet_path}")
    typer.echo(f"Metadata: {metadata_path}")


@features_app.command("inspect")
def inspect(
    ctx: typer.Context,
    symbol: str = typer.Option("BTCUSDT", "--symbol", help="Market symbol."),
    frequency: str = typer.Option("1h", "--frequency", help="Bar frequency."),
    feature_set_version: str | None = typer.Option(
        None, "--feature-set-version", help="Feature-set version; default is latest."
    ),
) -> None:
    """Show persisted feature-set metadata."""
    try:
        symbol = _parse_symbol(symbol)
        frequency = _parse_frequency(frequency)
        storage = FeatureStorage(_resolve_data_dir(ctx))
        metadata = storage.load_metadata(symbol, frequency, feature_set_version)
    except (FeatureError, DataError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Feature set version: {metadata.feature_set_version}")
    typer.echo(f"Symbol/frequency: {metadata.symbol} {metadata.frequency}")
    typer.echo(f"Features ({len(metadata.feature_names)}): {', '.join(metadata.feature_names)}")
    typer.echo(f"Rows: {metadata.record_count}")
    typer.echo(f"Event range: {metadata.start_time.isoformat()} -> {metadata.end_time.isoformat()}")
    typer.echo(f"Checksum: {metadata.checksum}")
    for name in metadata.feature_names:
        typer.echo(f"  {name}: version={metadata.feature_versions[name]}")
    for dataset in metadata.input_datasets:
        typer.echo(
            f"Input: {dataset['dataset_id']} "
            f"data_version={dataset['data_version']} schema={dataset['schema_version']}"
        )


@features_app.command("query")
def query(
    ctx: typer.Context,
    symbol: str = typer.Option("BTCUSDT", "--symbol", help="Market symbol."),
    frequency: str = typer.Option("1h", "--frequency", help="Bar frequency."),
    feature: list[str] | None = typer.Option(
        None, "--feature", help="Feature name to include; repeat for multiple."
    ),
    start: str | None = typer.Option(None, "--start", help="Inclusive event_time lower bound."),
    end: str | None = typer.Option(None, "--end", help="Exclusive event_time upper bound."),
    as_of: str | None = typer.Option(None, "--as-of", help="Available_time upper bound."),
    limit: int | None = typer.Option(None, "--limit", help="Maximum rows to show."),
    feature_set_version: str | None = typer.Option(
        None, "--feature-set-version", help="Feature-set version; default is latest."
    ),
) -> None:
    """Query persisted features through DuckDB."""
    try:
        symbol = _parse_symbol(symbol)
        frequency = _parse_frequency(frequency)
        start_time = _parse_optional_time(start, "--start")
        end_time = _parse_optional_time(end, "--end")
        as_of_time = _parse_optional_time(as_of, "--as-of")
        storage = FeatureStorage(_resolve_data_dir(ctx))
        frame = storage.query(
            symbol=symbol,
            frequency=frequency,
            feature_set_version=feature_set_version,
            feature_names=feature,
            start=start_time,
            end=end_time,
            as_of=as_of_time,
            limit=limit,
        )
    except (FeatureError, DataError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Rows: {len(frame)}")
    typer.echo(frame.to_string(index=False))
