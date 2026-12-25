import pandas as pd
import pytest

from datacheck_toolkit import check_csv, check_dataframe


def sample_df():
    return pd.DataFrame(
        {
            "id": ["1", "2", "2", "4"],
            "age": ["30", "40", "40", None],
            "email": ["a@x.com", "b@x.com", "b@x.com", "bad"],
        }
    )


def test_missing_and_duplicates():
    report = check_dataframe(sample_df())
    assert report.rows == 4
    assert report.duplicate_rows == 1
    assert report.column_reports["age"]["missing"] == 1
    assert 0 <= report.quality_score <= 100


def test_type_inference_and_mismatches():
    report = check_dataframe(sample_df())
    assert report.column_reports["age"]["expected_type"] == "numeric"
    assert report.column_reports["age"]["stats"]["mean"] == pytest.approx(36.6667, abs=0.01)


def test_outlier_methods():
    df = pd.DataFrame({"v": [str(x) for x in [10] * 20 + [10000]]})
    assert check_dataframe(df, outlier_method="iqr").column_reports["v"]["outliers"] >= 1
    with pytest.raises(ValueError):
        check_dataframe(df, outlier_method="nope")


def test_check_csv_roundtrip(tmp_path):
    path = tmp_path / "data.csv"
    path.write_text("a,b\n1,x\n2,\n2,\n")
    report = check_csv(path)
    assert report.rows == 3
    assert report.duplicate_rows == 1
    assert report.total_missing == 2


def test_check_csv_errors(tmp_path):
    with pytest.raises(FileNotFoundError):
        check_csv(tmp_path / "missing.csv")
    bad = tmp_path / "data.txt"
    bad.write_text("a,b\n1,2\n")
    with pytest.raises(ValueError):
        check_csv(bad)
    empty = tmp_path / "empty.csv"
    empty.write_text("")
    with pytest.raises(ValueError):
        check_csv(empty)


def test_chunked_reading(tmp_path):
    path = tmp_path / "big.csv"
    path.write_text("n\n" + "\n".join(str(i) for i in range(100)) + "\n")
    report = check_csv(path, chunksize=10)
    assert report.rows == 100


def test_invalid_dates_and_inf(tmp_path):
    path = tmp_path / "d.csv"
    path.write_text(
        "when,amount\n2026-01-01,10\n2026-13-45,inf\n2026-02-02,20\n"
        "2026-03-03,30\n2026-04-04,40\n2026-05-05,50\n2026-06-06,60\n"
        "2026-07-07,70\n2026-08-08,80\n2026-09-09,90\n"
    )
    report = check_csv(path)
    assert report.column_reports["when"]["expected_type"] == "date"
    assert report.column_reports["when"]["type_mismatches"] == 1
    assert report.column_reports["amount"]["type_mismatches"] == 1


def test_streaming_matches_in_memory(tmp_path):
    rows = ["id,name,score"]
    for i in range(5000):
        rows.append(f"{i % 1000},user{i % 50},{i % 97}")
    rows.append("1,user1,1")  # duplicate across chunks
    rows.append(",,")          # missing values
    path = tmp_path / "large.csv"
    path.write_text("\n".join(rows) + "\n")
    exact = check_csv(path)
    streamed = check_csv(path, chunksize=250)
    assert streamed.rows == exact.rows == 5002
    assert streamed.duplicate_rows == exact.duplicate_rows
    assert streamed.total_missing == exact.total_missing == 3
    for col in exact.column_reports:
        assert streamed.column_reports[col]["unique"] == \
            exact.column_reports[col]["unique"]
        assert streamed.column_reports[col]["missing"] == \
            exact.column_reports[col]["missing"]
    assert streamed.column_reports["score"]["stats"]["mean"] == \
        pytest.approx(exact.column_reports["score"]["stats"]["mean"], abs=0.01)


def test_empty_and_malformed(tmp_path):
    header_only = tmp_path / "h.csv"
    header_only.write_text("a,b,c\n")
    report = check_csv(header_only)
    assert report.rows == 0
    assert report.column_reports["a"]["expected_type"] == "empty"
    bad = tmp_path / "bad.csv"
    bad.write_text('a,b\n"unclosed,2\n')
    with pytest.raises((ValueError, Exception)):
        check_csv(bad)


def test_date_validation_consistent_modes(tmp_path):
    path = tmp_path / "dates.csv"
    path.write_text(
        "d\n2024-02-29\n2023-02-29\n2026-13-01\n2026-04-31\n2026-01-15\n"
        "2026-12-31\n2025-06-15\n2025-07-15\n2025-08-15\n2025-09-15\n"
    )
    exact = check_csv(path)
    streamed = check_csv(path, chunksize=3)
    for rep in (exact, streamed):
        assert rep.column_reports["d"]["expected_type"] == "date"
        assert rep.column_reports["d"]["type_mismatches"] == 3


def test_chunksize_validation(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("a\n1\n")
    with pytest.raises(ValueError):
        check_csv(path, chunksize=0)
    with pytest.raises(ValueError):
        check_csv(path, chunksize=-5)


def test_unicode_and_case_variants_streaming(tmp_path):
    path = tmp_path / "u.csv"
    path.write_text("city\nदिल्ली\nDelhi\ndelhi\nDELHI\nमुंबई\n", encoding="utf-8")
    streamed = check_csv(path, chunksize=2)
    exact = check_csv(path)
    assert streamed.column_reports["city"]["unique"] == 5
    assert streamed.column_reports["city"]["case_variants"] == \
        exact.column_reports["city"]["case_variants"] == 1


def test_streaming_memory_bounded(tmp_path):
    import tracemalloc
    path = tmp_path / "big.csv"
    with path.open("w") as fh:
        fh.write("id,value\n")
        for i in range(60_000):
            fh.write(f"{i},value-{i}\n")
    tracemalloc.start()
    report = check_csv(path, chunksize=1000)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert report.rows == 60_000
    assert report.column_reports["value"]["unique"] == 60_000
    # Disk-backed tracking: peak Python memory stays well below the
    # size of holding all distinct values in RAM sets.
    assert peak < 25 * 1024 * 1024
