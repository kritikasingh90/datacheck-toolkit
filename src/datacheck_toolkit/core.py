"""Core data-quality checks.

The checks are intentionally dependency-light (pandas + numpy) and return
plain dictionaries so reports can be serialised to JSON or rendered to HTML
without custom encoders.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass
class QualityReport:
    """Result of a data-quality check run."""

    source: str
    rows: int
    columns: int
    duplicate_rows: int
    column_reports: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def total_missing(self) -> int:
        return sum(c["missing"] for c in self.column_reports.values())

    @property
    def quality_score(self) -> float:
        """Simple 0-100 score penalising missing cells and duplicates."""
        cells = max(self.rows * self.columns, 1)
        penalty = (self.total_missing / cells) * 70
        penalty += (self.duplicate_rows / max(self.rows, 1)) * 30
        return round(max(0.0, 100.0 - penalty), 2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "rows": self.rows,
            "columns": self.columns,
            "duplicate_rows": self.duplicate_rows,
            "total_missing": self.total_missing,
            "quality_score": self.quality_score,
            "column_reports": self.column_reports,
        }


def _infer_expected_type(series: pd.Series) -> str:
    """Infer the dominant semantic type of a column's non-missing values."""
    values = series.dropna().astype(str).str.strip()
    values = values[values != ""]
    if values.empty:
        return "empty"
    numeric = pd.to_numeric(values, errors="coerce").notna().mean()
    if numeric >= 0.9:
        return "numeric"
    if values.str.match(_DATE_RE).mean() >= 0.9:
        return "date"
    if values.str.match(_EMAIL_RE).mean() >= 0.9:
        return "email"
    return "text"


def _outliers_iqr(values: pd.Series) -> int:
    q1, q3 = values.quantile(0.25), values.quantile(0.75)
    iqr = q3 - q1
    if iqr == 0:
        # Degenerate spread: anything away from the median is an outlier.
        return int((values != values.median()).sum())
    mask = (values < q1 - 1.5 * iqr) | (values > q3 + 1.5 * iqr)
    return int(mask.sum())


def _outliers_zscore(values: pd.Series, threshold: float = 3.0) -> int:
    std = values.std(ddof=0)
    if std == 0 or np.isnan(std):
        return 0
    z = (values - values.mean()).abs() / std
    return int((z > threshold).sum())


def _column_report(series: pd.Series, outlier_method: str) -> dict[str, Any]:
    missing = int(series.isna().sum() + (series.astype(str).str.strip() == "").sum()
                  - series.isna().sum()) if series.dtype == object else int(series.isna().sum())
    expected = _infer_expected_type(series)
    report: dict[str, Any] = {
        "dtype": str(series.dtype),
        "expected_type": expected,
        "missing": missing,
        "missing_pct": round(100 * missing / max(len(series), 1), 2),
        "unique": int(series.nunique(dropna=True)),
    }
    values = series.dropna().astype(str).str.strip()
    values = values[values != ""]
    if expected == "numeric":
        numeric = pd.to_numeric(values, errors="coerce")
        report["type_mismatches"] = int(numeric.isna().sum())
        clean = numeric.dropna()
        if not clean.empty:
            report["stats"] = {
                "mean": round(float(clean.mean()), 4),
                "median": round(float(clean.median()), 4),
                "std": round(float(clean.std(ddof=0)), 4),
                "min": float(clean.min()),
                "max": float(clean.max()),
            }
            report["outliers"] = (
                _outliers_iqr(clean)
                if outlier_method == "iqr"
                else _outliers_zscore(clean)
            )
    elif expected in {"date", "email"}:
        pattern = _DATE_RE if expected == "date" else _EMAIL_RE
        report["type_mismatches"] = int((~values.str.match(pattern)).sum())
    else:
        report["type_mismatches"] = 0
        # Inconsistent casing is a common format problem in text columns.
        lowered = values.str.lower()
        report["case_variants"] = int(
            sum(1 for v in lowered.unique() if (lowered == v).sum() > 0
                and values[lowered == v].nunique() > 1)
        )
    return report


def check_dataframe(
    df: pd.DataFrame, source: str = "<dataframe>", outlier_method: str = "iqr"
) -> QualityReport:
    """Run all quality checks on a DataFrame."""
    if outlier_method not in {"iqr", "zscore"}:
        raise ValueError("outlier_method must be 'iqr' or 'zscore'")
    return QualityReport(
        source=source,
        rows=int(len(df)),
        columns=int(len(df.columns)),
        duplicate_rows=int(df.duplicated().sum()),
        column_reports={
            str(col): _column_report(df[col], outlier_method) for col in df.columns
        },
    )


def check_csv(
    path: str | Path, outlier_method: str = "iqr", chunksize: int | None = None
) -> QualityReport:
    """Run quality checks on a CSV file.

    With ``chunksize`` set, the file is read in chunks and concatenated,
    which keeps memory predictable for large files during parsing.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"CSV file not found: {path}")
    if path.suffix.lower() != ".csv":
        raise ValueError(f"Expected a .csv file, got: {path.name}")
    try:
        if chunksize:
            parts = list(pd.read_csv(path, chunksize=chunksize, dtype=str,
                                     keep_default_na=False))
            df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
            df = df.replace("", np.nan)
        else:
            df = pd.read_csv(path, dtype=str, keep_default_na=False)
            df = df.replace("", np.nan)
    except pd.errors.EmptyDataError as exc:
        raise ValueError(f"CSV file is empty: {path}") from exc
    except pd.errors.ParserError as exc:
        raise ValueError(f"Could not parse CSV {path}: {exc}") from exc
    if df.empty and len(df.columns) == 0:
        raise ValueError(f"CSV file has no columns: {path}")
    return check_dataframe(df, source=str(path), outlier_method=outlier_method)
