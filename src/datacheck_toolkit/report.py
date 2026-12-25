"""JSON and HTML report rendering."""

from __future__ import annotations

import html
import json
from pathlib import Path

from .core import QualityReport


def write_json(report: QualityReport, path: str | Path) -> Path:
    path = Path(path)
    path.write_text(json.dumps(report.to_dict(), indent=2, allow_nan=False), encoding="utf-8")
    return path


def render_html(report: QualityReport) -> str:
    rows = []
    for name, col in report.column_reports.items():
        stats = col.get("stats", {})
        rows.append(
            "<tr>"
            f"<td>{html.escape(name)}</td>"
            f"<td>{html.escape(col['expected_type'])}</td>"
            f"<td>{col['missing']} ({col['missing_pct']}%)</td>"
            f"<td>{col['unique']}</td>"
            f"<td>{col.get('type_mismatches', 0)}</td>"
            f"<td>{col.get('outliers', '-')}</td>"
            f"<td>{stats.get('mean', '-')}</td>"
            f"<td>{stats.get('min', '-')}</td>"
            f"<td>{stats.get('max', '-')}</td>"
            "</tr>"
        )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>DataCheck report — {html.escape(report.source)}</title>
<style>body{{font-family:system-ui,sans-serif;margin:2rem}}
table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:.4rem .6rem}}
.score{{font-size:2rem;font-weight:700}}</style></head><body>
<h1>DataCheck quality report</h1>
<p>Source: {html.escape(report.source)}</p>
<p class="score">Quality score: {report.quality_score}/100</p>
<p>Rows: {report.rows} · Columns: {report.columns} ·
Duplicate rows: {report.duplicate_rows} · Missing cells: {report.total_missing}</p>
<table><tr><th>Column</th><th>Type</th><th>Missing</th><th>Unique</th>
<th>Type mismatches</th><th>Outliers</th><th>Mean</th><th>Min</th><th>Max</th></tr>
{''.join(rows)}</table>
</body></html>"""


def write_html(report: QualityReport, path: str | Path) -> Path:
    path = Path(path)
    path.write_text(render_html(report), encoding="utf-8")
    return path
