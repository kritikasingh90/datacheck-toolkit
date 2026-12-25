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
    non_missing = series.dropna()
    empty = int((non_missing.astype(str).str.strip() == "").sum())
    missing = int(series.isna().sum()) + empty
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
        finite = numeric[np.isfinite(numeric.fillna(np.nan))]
        report["type_mismatches"] = int(len(values) - len(finite))
        clean = finite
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
    elif expected == "date":
        parsed = pd.to_datetime(values, errors="coerce", format="ISO8601")
        report["type_mismatches"] = int(parsed.isna().sum())
    elif expected == "email":
        report["type_mismatches"] = int((~values.str.match(_EMAIL_RE)).sum())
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


class _ColumnAccumulator:
    """Streaming per-column aggregates with bounded memory.

    Exact: row/missing counts, unique values (set of distinct values),
    type-pattern counts, mean/variance (Welford), min/max.
    Approximate: median and outlier counts use a fixed-size reservoir
    sample of numeric values (documented in the report as
    ``stats_approximate`` when the sample is smaller than the data).
    """

    RESERVOIR_SIZE = 10_000

    def __init__(self) -> None:
        self.missing = 0
        self.total = 0
        self.unique: set[str] = set()
        self.numeric_ok = 0
        self.date_like = 0
        self.email_like = 0
        self.non_missing = 0
        self._n = 0
        self._mean = 0.0
        self._m2 = 0.0
        self._min = float("inf")
        self._max = float("-inf")
        self._reservoir: list[float] = []
        self._rng = np.random.default_rng(42)
        self._case_map: dict[str, set[str]] = {}

    def update(self, series: pd.Series) -> None:
        self.total += len(series)
        values = series.dropna().astype(str).str.strip()
        empty = int((values == "").sum())
        self.missing += int(series.isna().sum()) + empty
        values = values[values != ""]
        self.non_missing += len(values)
        self.unique.update(values.tolist())
        for v in values.tolist():
            self._case_map.setdefault(v.lower(), set()).add(v)
        numeric = pd.to_numeric(values, errors="coerce")
        finite = numeric[np.isfinite(numeric.fillna(np.nan))]
        self.numeric_ok += len(finite)
        self.date_like += int(values.str.match(_DATE_RE).sum())
        self.email_like += int(values.str.match(_EMAIL_RE).sum())
        for x in finite.tolist():
            self._n += 1
            delta = x - self._mean
            self._mean += delta / self._n
            self._m2 += delta * (x - self._mean)
            self._min = min(self._min, x)
            self._max = max(self._max, x)
            if len(self._reservoir) < self.RESERVOIR_SIZE:
                self._reservoir.append(x)
            else:
                j = int(self._rng.integers(0, self._n))
                if j < self.RESERVOIR_SIZE:
                    self._reservoir[j] = x

    def report(self, outlier_method: str) -> dict[str, Any]:
        if self.non_missing == 0:
            expected = "empty"
        elif self.numeric_ok / self.non_missing >= 0.9:
            expected = "numeric"
        elif self.date_like / self.non_missing >= 0.9:
            expected = "date"
        elif self.email_like / self.non_missing >= 0.9:
            expected = "email"
        else:
            expected = "text"
        report: dict[str, Any] = {
            "dtype": "object",
            "expected_type": expected,
            "missing": self.missing,
            "missing_pct": round(100 * self.missing / max(self.total, 1), 2),
            "unique": len(self.unique),
        }
        if expected == "numeric":
            report["type_mismatches"] = self.non_missing - self.numeric_ok
            if self._n:
                sample = pd.Series(self._reservoir)
                report["stats"] = {
                    "mean": round(self._mean, 4),
                    "median": round(float(sample.median()), 4),
                    "std": round(float(np.sqrt(self._m2 / self._n)), 4),
                    "min": self._min,
                    "max": self._max,
                }
                report["stats_approximate"] = self._n > len(self._reservoir)
                outliers_sample = (
                    _outliers_iqr(sample)
                    if outlier_method == "iqr"
                    else _outliers_zscore(sample)
                )
                # Scale sample outlier count to the full column (estimate).
                report["outliers"] = round(
                    outliers_sample * self._n / max(len(sample), 1)
                )
        elif expected == "date":
            report["type_mismatches"] = self.non_missing - self.date_like
        elif expected == "email":
            report["type_mismatches"] = self.non_missing - self.email_like
        else:
            report["type_mismatches"] = 0
            report["case_variants"] = sum(
                1 for variants in self._case_map.values() if len(variants) > 1
            )
        return report


def _check_csv_streaming(path: Path, outlier_method: str,
                         chunksize: int) -> QualityReport:
    """Bounded-memory CSV check: one chunk in memory at a time.

    Memory grows with the number of *distinct* values/rows (needed for
    exact unique and duplicate counts), not with file size. Median and
    outlier counts are reservoir-sample estimates for very large columns.
    """
    accumulators: dict[str, _ColumnAccumulator] = {}
    seen_rows: set[int] = set()
    rows = 0
    duplicates = 0
    columns: list[str] = []
    reader = pd.read_csv(path, chunksize=chunksize, dtype=str,
                         keep_default_na=False)
    for chunk in reader:
        chunk = chunk.replace("", np.nan)
        if not columns:
            columns = [str(c) for c in chunk.columns]
            accumulators = {c: _ColumnAccumulator() for c in columns}
        rows += len(chunk)
        for row_hash in pd.util.hash_pandas_object(chunk, index=False):
            if row_hash in seen_rows:
                duplicates += 1
            else:
                seen_rows.add(int(row_hash))
        for col in columns:
            accumulators[col].update(chunk[col])
    if not columns:
        raise ValueError(f"CSV file has no columns: {path}")
    return QualityReport(
        source=str(path),
        rows=rows,
        columns=len(columns),
        duplicate_rows=duplicates,
        column_reports={c: accumulators[c].report(outlier_method)
                        for c in columns},
    )


def check_csv(
    path: str | Path, outlier_method: str = "iqr", chunksize: int | None = None
) -> QualityReport:
    """Run quality checks on a CSV file.

    With ``chunksize`` set, the file is processed in a streaming,
    bounded-memory mode (see :func:`_check_csv_streaming`); counts are
    exact, median/outliers are sample estimates for very large columns.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"CSV file not found: {path}")
    if path.suffix.lower() != ".csv":
        raise ValueError(f"Expected a .csv file, got: {path.name}")
    if outlier_method not in {"iqr", "zscore"}:
        raise ValueError("outlier_method must be 'iqr' or 'zscore'")
    try:
        if chunksize:
            return _check_csv_streaming(path, outlier_method, chunksize)
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        df = df.replace("", np.nan)
    except pd.errors.EmptyDataError as exc:
        raise ValueError(f"CSV file is empty: {path}") from exc
    except pd.errors.ParserError as exc:
        raise ValueError(f"Could not parse CSV {path}: {exc}") from exc
    if df.empty and len(df.columns) == 0:
        raise ValueError(f"CSV file has no columns: {path}")
    return check_dataframe(df, source=str(path), outlier_method=outlier_method)
