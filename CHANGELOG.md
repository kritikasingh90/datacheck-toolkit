# Changelog

## Unreleased

- Disk-backed (temporary SQLite) streaming: RAM bounded by chunk size,
  exact unique/duplicate counts, collision-safe row fingerprints
  (SHA-256 + full serialized row), guaranteed temp-file cleanup.
- Shared strict ISO date validation in both modes (leap years and invalid
  calendar dates such as 2026-13-45 are type mismatches).
- Invalid calendar dates and non-finite numbers (inf/NaN) count as type
  mismatches.
- Quality-score methodology documented and expanded (missing 40,
  duplicates 25, type mismatches 25, outliers 10).
- `chunksize` validation, `--encoding` CLI option, strict JSON output
  (`allow_nan=False`).
- Fixed an O(n^2) case-variant check that made in-memory mode very slow
  on high-cardinality text columns.
- 16 tests including streaming-vs-exact equivalence, date consistency,
  unicode/case variants, and a streaming memory-bound test.

## v0.1.0 — 2026-12-25

- Initial release: missing values, duplicates, type inference and mismatches,
  inconsistent casing, statistical summaries, IQR/z-score outliers.
- CLI (`datacheck check`) with JSON and HTML reports.
- Chunked reading for large CSV files.
- 9 automated tests.
