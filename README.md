# DataCheck Toolkit

[![Tests](https://github.com/kritikasingh90/datacheck-toolkit/actions/workflows/tests.yml/badge.svg)](https://github.com/kritikasingh90/datacheck-toolkit/actions/workflows/tests.yml)

A Python data-quality toolkit for CSV datasets. Point it at a CSV file and get
a clear quality report: missing values, duplicate rows, wrong data types,
inconsistent formats, statistical summaries, and outliers — in your terminal,
as JSON, or as a shareable HTML report.

Built for developers, data analysts, students, and researchers who want a fast
sanity check before analysis or modelling.

## Features

- Missing-value counts and percentages per column
- Duplicate record detection
- Semantic type inference (numeric / date / email / text) with mismatch counts
- Inconsistent text casing detection
- Statistical summaries (mean, median, std, min, max)
- Outlier detection with configurable method (`iqr` or `zscore`)
- JSON and HTML reports
- Streaming mode for large CSV files (`--chunksize`): one chunk in RAM at a
  time with exact unique/duplicate tracking in a temporary SQLite database
  (deleted afterwards); row/missing/duplicate/unique counts and
  mean/std/min/max are exact, while median and outlier counts are
  reservoir-sample estimates for very large columns (flagged as
  `stats_approximate` in reports)
- Simple CLI and a small Python API

## Installation

Not yet published to PyPI — install from source:

```bash
git clone https://github.com/kritikasingh90/datacheck-toolkit
cd datacheck-toolkit
pip install -e .
```

## Usage

```bash
datacheck check examples/sample_customers.csv
datacheck check data.csv --html report.html --json report.json
datacheck check big.csv --chunksize 50000 --outliers zscore
```

Python API:

```python
from datacheck_toolkit import check_csv

report = check_csv("data.csv")
print(report.quality_score, report.duplicate_rows, report.total_missing)
print(report.to_dict())
```

## Example output

```
Source: examples/sample_customers.csv
Rows: 8  Columns: 5
Duplicate rows: 1
Missing cells: 2
Quality score: 94.61/100
  customer_id: type=numeric missing=0 unique=7 mismatches=0 outliers=0
  ...
```

## Known limitations

- CSV input only (Excel/Parquet planned).
- Streaming mode uses temporary disk space proportional to distinct
  values/rows; RAM stays bounded by chunk size plus fixed-size samples.
  Measured peak RSS (synthetic CSV, all-distinct names, chunksize 5,000;
  includes ~78 MB Python/pandas baseline): 50k rows — 84.0 MB in-memory
  vs 77.7 MB streaming; 200k rows — 128.2 MB in-memory vs 77.9 MB
  streaming. Streaming is slower (disk-backed exact tracking).
- Quality score is a documented heuristic (penalties: missing cells 40,
  duplicate rows 25, type mismatches 25, outliers 10), not a universal
  standard.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).
Please report security issues as described in [SECURITY.md](SECURITY.md).

## License

MIT — see [LICENSE](LICENSE).
