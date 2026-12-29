import typer

app = typer.Typer(
    name="btc-quant",
    help="BTC Quantitative Research Platform",
)


@app.callback()
def main():
    """BTC Quantitative Research Platform CLI."""
    pass


@app.command()
def hello():
    """Check whether the project is running."""
    typer.echo("BTC Quant Research Platform is running!")


if __name__ == "__main__":
    app()
