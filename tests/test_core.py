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
