import json

from typer.testing import CliRunner

from datacheck_toolkit.cli import app
from datacheck_toolkit import check_dataframe
from datacheck_toolkit.report import render_html, write_json
import pandas as pd

runner = CliRunner()


def test_cli_check(tmp_path):
    path = tmp_path / "data.csv"
    path.write_text("a,b\n1,x\n2,y\n")
    result = runner.invoke(app, ["check", str(path)])
    assert result.exit_code == 0
    assert "Quality score" in result.output


def test_cli_missing_file():
    result = runner.invoke(app, ["check", "nope.csv"])
    assert result.exit_code == 2
    assert "Error" in result.output


def test_reports(tmp_path):
    report = check_dataframe(pd.DataFrame({"a": ["1", "2"]}))
    out = write_json(report, tmp_path / "r.json")
    data = json.loads(out.read_text())
    assert data["rows"] == 2
    assert "Quality score" in render_html(report)
