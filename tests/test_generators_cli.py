import json

from typer.testing import CliRunner

from schemaviz.cli import app
from schemaviz.core.generators import registry


def test_generators_json() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["generators", "--json"])
    assert result.exit_code == 0, result.output
    rows = json.loads(result.stdout)
    assert [row["name"] for row in rows] == [*registry.names(), "default", "reference"]
    by_name = {row["name"]: row for row in rows}
    assert by_name["choice"]["parameters"] == ["values", "weights"]
    assert by_name["choice"]["required"] == ["values"]
    assert by_name["choice"]["description"] == registry.spec("choice").doc
    assert by_name["default"]["parameters"] == []
    assert by_name["reference"]["parameters"] == ["distribution"]
    assert by_name["reference"]["required"] == []


def test_generators_still_defaults_to_a_table() -> None:
    result = CliRunner().invoke(app, ["generators"])
    assert result.exit_code == 0
    assert "values*" in result.stdout
    assert "* required" in result.stdout
