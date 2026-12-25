"""Core data-quality checks.

The checks are intentionally dependency-light (pandas + numpy) and return
plain dictionaries so reports can be serialised to JSON or rendered to HTML
without custom encoders.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _valid_dates(values: pd.Series) -> pd.Series:
    """Strict ISO calendar-date validation, shared by both modes.

    Accepts only YYYY-MM-DD with a real calendar date (leap years handled
    by the parser); rejects 2026-13-45, 2026-02-30, mixed formats, etc.
    """
    shape = values.str.match(_DATE_RE)
    parsed = pd.to_datetime(values.where(shape), errors="coerce",
                            format="%Y-%m-%d")
    return shape & parsed.notna()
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
        """Documented heuristic score, 0-100 (not a scientific standard).

        Penalties, each capped at its weight:
        - missing cells: up to 40 points (share of all cells)
        - duplicate rows: up to 25 points (share of rows)
        - type mismatches: up to 25 points (share of non-missing cells)
        - outliers: up to 10 points (share of numeric values)
        """
        cells = max(self.rows * self.columns, 1)
        non_missing = max(cells - self.total_missing, 1)
        mismatches = sum(c.get("type_mismatches", 0)
                         for c in self.column_reports.values())
        outliers = sum(c.get("outliers", 0) or 0
                       for c in self.column_reports.values())
        penalty = (self.total_missing / cells) * 40
        penalty += (self.duplicate_rows / max(self.rows, 1)) * 25
        penalty += min(mismatches / non_missing, 1.0) * 25
        penalty += min(outliers / non_missing, 1.0) * 10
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
        report["type_mismatches"] = int((~_valid_dates(values)).sum())
    elif expected == "email":
        report["type_mismatches"] = int((~values.str.match(_EMAIL_RE)).sum())
    else:
        report["type_mismatches"] = 0
        # Inconsistent casing is a common format problem in text columns.
        lowered = values.str.lower()
        variants = values.groupby(lowered).nunique()
        report["case_variants"] = int((variants > 1).sum())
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
    """Streaming per-column aggregates.

    RAM holds only counters, Welford statistics, min/max and a fixed-size
    reservoir sample. Exact unique values and case variants live in a
    temporary SQLite database (disk), so RAM does not grow with the
    number of distinct values.
    """

    RESERVOIR_SIZE = 10_000

    def __init__(self, conn: sqlite3.Connection, col_idx: int) -> None:
        self.conn = conn
        self.col_idx = col_idx
        self.missing = 0
        self.total = 0
        self.numeric_ok = 0
        self.date_like = 0
        self.date_valid = 0
        self.email_like = 0
        self.non_missing = 0
        self._n = 0
        self._mean = 0.0
        self._m2 = 0.0
        self._min = float("inf")
        self._max = float("-inf")
        self._reservoir: list[float] = []
        self._rng = np.random.default_rng(42)

    def update(self, series: pd.Series) -> None:
        self.total += len(series)
        values = series.dropna().astype(str).str.strip()
        empty = int((values == "").sum())
        self.missing += int(series.isna().sum()) + empty
        values = values[values != ""]
        self.non_missing += len(values)
        distinct = values.unique().tolist()
        self.conn.executemany(
            "INSERT OR IGNORE INTO unique_values (col_idx, value)"
            " VALUES (?, ?)",
            [(self.col_idx, v) for v in distinct],
        )
        self.conn.executemany(
            "INSERT OR IGNORE INTO case_variants (col_idx, lower, variant)"
            " VALUES (?, ?, ?)",
            [(self.col_idx, v.lower(), v) for v in distinct],
        )
        numeric = pd.to_numeric(values, errors="coerce")
        finite = numeric[np.isfinite(numeric.fillna(np.nan))]
        self.numeric_ok += len(finite)
        self.date_like += int(values.str.match(_DATE_RE).sum())
        self.date_valid += int(_valid_dates(values).sum())
        self.email_like += int(values.str.match(_EMAIL_RE).sum())
        arr = finite.to_numpy(dtype=float)
        if arr.size:
            # Chan et al. parallel merge of chunk mean/variance (exact).
            chunk_mean = float(arr.mean())
            chunk_m2 = float(((arr - chunk_mean) ** 2).sum())
            if self._n == 0:
                self._mean, self._m2 = chunk_mean, chunk_m2
            else:
                delta = chunk_mean - self._mean
                total_n = self._n + arr.size
                self._mean += delta * arr.size / total_n
                self._m2 += chunk_m2 + delta * delta * self._n * arr.size / total_n
            self._n += int(arr.size)
            self._min = min(self._min, float(arr.min()))
            self._max = max(self._max, float(arr.max()))
            room = self.RESERVOIR_SIZE - len(self._reservoir)
            if room > 0:
                self._reservoir.extend(arr[:room].tolist())
                arr = arr[room:]
            if arr.size:
                # Reservoir replacement, vectorised over the chunk.
                positions = np.arange(self._n - arr.size + 1, self._n + 1)
                draws = self._rng.integers(0, positions)
                hits = draws < self.RESERVOIR_SIZE
                for idx in np.nonzero(hits)[0]:
                    self._reservoir[int(draws[idx])] = float(arr[idx])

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
        unique = self.conn.execute(
            "SELECT COUNT(*) FROM unique_values WHERE col_idx = ?",
            (self.col_idx,),
        ).fetchone()[0]
        report: dict[str, Any] = {
            "dtype": "object",
            "expected_type": expected,
            "missing": self.missing,
            "missing_pct": round(100 * self.missing / max(self.total, 1), 2),
            "unique": int(unique),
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
                report["outliers"] = round(
                    outliers_sample * self._n / max(len(sample), 1)
                )
        elif expected == "date":
            report["type_mismatches"] = self.non_missing - self.date_valid
        elif expected == "email":
            report["type_mismatches"] = self.non_missing - self.email_like
        else:
            report["type_mismatches"] = 0
            report["case_variants"] = int(self.conn.execute(
                "SELECT COUNT(*) FROM (SELECT lower FROM case_variants"
                " WHERE col_idx = ? GROUP BY lower"
                " HAVING COUNT(DISTINCT variant) > 1)",
                (self.col_idx,),
            ).fetchone()[0])
        return report


def _row_fingerprint(row: list[str]) -> tuple[str, str]:
    """Collision-safe row identity: SHA-256 plus the full serialized row."""
    serialized = "\x1f".join(row)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest(), serialized


def _check_csv_streaming(path: Path, outlier_method: str,
                         chunksize: int, encoding: str) -> QualityReport:
    """Memory-efficient CSV check backed by a temporary SQLite database.

    RAM holds one chunk, per-column counters and fixed-size reservoir
    samples. Exact unique/duplicate/case-variant tracking is disk-backed.
    The temporary database is always deleted, including on errors.
    Median and outlier counts are reservoir-sample estimates when a
    numeric column exceeds the reservoir size (flagged in the report).
    """
    fd, tmp_name = tempfile.mkstemp(prefix="datacheck-", suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(tmp_name)
    try:
        conn.executescript(
            """
            PRAGMA journal_mode = OFF;
            PRAGMA synchronous = OFF;
            PRAGMA temp_store = MEMORY;
            CREATE TABLE unique_values (col_idx INTEGER, value TEXT,
                PRIMARY KEY (col_idx, value));
            CREATE TABLE case_variants (col_idx INTEGER, lower TEXT,
                variant TEXT, PRIMARY KEY (col_idx, lower, variant));
            CREATE TABLE seen_rows (fingerprint TEXT, serialized TEXT,
                PRIMARY KEY (fingerprint, serialized));
            """
        )
        accumulators: dict[str, _ColumnAccumulator] = {}
        rows = 0
        duplicates = 0
        columns: list[str] = []
        reader = pd.read_csv(path, chunksize=chunksize, dtype=str,
                             keep_default_na=False, encoding=encoding)
        for chunk in reader:
            chunk = chunk.replace("", np.nan)
            if not columns:
                columns = [str(c) for c in chunk.columns]
                accumulators = {
                    c: _ColumnAccumulator(conn, i)
                    for i, c in enumerate(columns)
                }
            rows += len(chunk)
            records = chunk.fillna("").astype(str).values.tolist()
            fingerprints = [_row_fingerprint(r) for r in records]
            before = conn.total_changes
            conn.executemany(
                "INSERT OR IGNORE INTO seen_rows VALUES (?, ?)", fingerprints
            )
            inserted = conn.total_changes - before
            duplicates += len(fingerprints) - inserted
            for col in columns:
                accumulators[col].update(chunk[col])
            conn.commit()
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
    finally:
        conn.close()
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass


def check_csv(
    path: str | Path,
    outlier_method: str = "iqr",
    chunksize: int | None = None,
    encoding: str = "utf-8",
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
    if chunksize is not None and chunksize <= 0:
        raise ValueError("chunksize must be a positive integer")
    try:
        if chunksize:
            return _check_csv_streaming(path, outlier_method, chunksize, encoding)
        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding=encoding)
        df = df.replace("", np.nan)
    except pd.errors.EmptyDataError as exc:
        raise ValueError(f"CSV file is empty: {path}") from exc
    except pd.errors.ParserError as exc:
        raise ValueError(f"Could not parse CSV {path}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise ValueError(
            f"Could not decode {path} as {encoding}; try encoding='latin-1'"
        ) from exc
    if df.empty and len(df.columns) == 0:
        raise ValueError(f"CSV file has no columns: {path}")
    return check_dataframe(df, source=str(path), outlier_method=outlier_method)
