"""DataCheck Toolkit: data quality checks for CSV datasets."""

from .core import QualityReport, check_csv, check_dataframe

__all__ = ["QualityReport", "check_csv", "check_dataframe"]
__version__ = "0.1.0"
