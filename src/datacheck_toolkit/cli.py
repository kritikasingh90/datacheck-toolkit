"""Command-line interface: ``datacheck check data.csv``."""

from __future__ import annotations

from pathlib import Path

import typer

from .core import check_csv
from .report import write_html, write_json

app = typer.Typer(help="DataCheck Toolkit — data quality checks for CSV files.")


@app.callback()
def main() -> None:
    """DataCheck Toolkit."""


@app.command()
def check(
    csv_file: Path = typer.Argument(..., help="Path to the CSV file to check."),
    html_out: Path | None = typer.Option(None, "--html", help="Write an HTML report here."),
    json_out: Path | None = typer.Option(None, "--json", help="Write a JSON report here."),
    outlier_method: str = typer.Option("iqr", "--outliers", help="iqr or zscore"),
    chunksize: int | None = typer.Option(None, "--chunksize", help="Stream large files in chunks of N rows (disk-backed)."),
    encoding: str = typer.Option("utf-8", "--encoding", help="CSV text encoding."),
) -> None:
    """Check a CSV file and print a quality summary."""
    try:
        report = check_csv(csv_file, outlier_method=outlier_method,
                           chunksize=chunksize, encoding=encoding)
    except (FileNotFoundError, ValueError, OSError) as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(f"Source: {report.source}")
    typer.echo(f"Rows: {report.rows}  Columns: {report.columns}")
    typer.echo(f"Duplicate rows: {report.duplicate_rows}")
    typer.echo(f"Missing cells: {report.total_missing}")
    typer.echo(f"Quality score: {report.quality_score}/100")
    for name, col in report.column_reports.items():
        typer.echo(
            f"  {name}: type={col['expected_type']} missing={col['missing']}"
            f" unique={col['unique']} mismatches={col.get('type_mismatches', 0)}"
            f" outliers={col.get('outliers', '-')}"
        )
    if json_out:
        typer.echo(f"JSON report: {write_json(report, json_out)}")
    if html_out:
        typer.echo(f"HTML report: {write_html(report, html_out)}")


if __name__ == "__main__":
    app()
