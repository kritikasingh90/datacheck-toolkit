# Changelog

## Unreleased

- Genuine streaming CSV processing: bounded-memory chunk handling with exact
  counts and documented sample-based median/outlier estimates.
- Invalid calendar dates and non-finite numbers (inf/NaN) now count as type
  mismatches.
- Larger test suite (12 tests) including streaming-vs-exact equivalence.

## v0.1.0 — 2026-12-25

- Initial release: missing values, duplicates, type inference and mismatches,
  inconsistent casing, statistical summaries, IQR/z-score outliers.
- CLI (`datacheck check`) with JSON and HTML reports.
- Chunked reading for large CSV files.
- 9 automated tests.
