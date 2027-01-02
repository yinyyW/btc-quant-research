from pathlib import Path

import typer

from btc_quant.data.cli import CliContext, data_app
from btc_quant.data.settings import DataSettings
from btc_quant.features.cli import features_app

app = typer.Typer(
    name="btc-quant",
    help="BTC Quantitative Research Platform",
)
app.add_typer(data_app, name="data")
app.add_typer(features_app, name="features")


@app.callback()
def main(
    ctx: typer.Context,
    data_dir: Path | None = typer.Option(
        None,
        "--data-dir",
        envvar="BTC_QUANT_DATA_DIR",
        help="Root directory for local market data (default: ./data).",
    ),
) -> None:
    """BTC Quantitative Research Platform CLI."""
    if data_dir is None:
        data_dir = DataSettings().data_dir
    ctx.obj = CliContext(data_dir=Path(data_dir).expanduser().resolve())


@app.command()
def hello():
    """Check whether the project is running."""
    typer.echo("BTC Quant Research Platform is running!")


if __name__ == "__main__":
    app()
