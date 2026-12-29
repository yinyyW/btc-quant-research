from typer.testing import CliRunner

from btc_quant.cli import app


def test_hello():
    runner = CliRunner()

    result = runner.invoke(app, ["hello"])

    assert result.exit_code == 0
    assert "BTC Quant Research Platform is running!" in result.stdout
