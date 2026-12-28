from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Literal

import pandas as pd

SemanticType = Literal["numeric", "categorical", "date", "id", "text"]
_ID_NAME_PARTS = {"id", "key", "uuid", "code"}


@dataclass(frozen=True)
class ColumnProfile:
    name: str
    semantic_type: SemanticType
    dtype: str
    missing_count: int
    missing_percent: float
    distinct_count: int
    outlier_count: int
    outlier_lower_bound: float | None = None
    outlier_upper_bound: float | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class DataProfile:
    row_count: int
    column_count: int
    duplicate_rows: int
    missing_cells: int
    columns: list[ColumnProfile]

    def to_dict(self) -> dict[str, object]:
        return {
            "row_count": self.row_count,
            "column_count": self.column_count,
            "duplicate_rows": self.duplicate_rows,
            "missing_cells": self.missing_cells,
            "columns": [column.to_dict() for column in self.columns],
        }


def _is_id_name(name: str) -> bool:
    spaced_name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name.strip())
    parts = set(re.findall(r"[a-z0-9]+", spaced_name.casefold()))
    if name.casefold().startswith("unnamed:") or parts & _ID_NAME_PARTS:
        return True
    if "no" in parts and parts & {"invoice", "order", "transaction", "record"}:
        return True
    return "index" in parts or {"row", "number"} <= parts


def display_column_name(name: str) -> str:
    name = name.replace("ng/dL", "ng/dl").replace("NG/DL", "ng/dl")
    spaced_name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    spaced_name = re.sub(r"[_-]+", " ", spaced_name)
    words = spaced_name.split()
    acronyms = {"bmi": "BMI", "id": "ID", "pcos": "PCOS", "ph": "pH"}
    display_name = " ".join(
        acronyms.get(word.casefold(), word[0].upper() + word[1:])
        for word in words
    )
    return re.sub(r"ng/dl", "ng/dL", display_name, flags=re.IGNORECASE)


def _infer_type(series: pd.Series, name: str) -> SemanticType:
    if _is_id_name(name):
        return "id"
    if pd.api.types.is_bool_dtype(series.dtype):
        return "categorical"
    if pd.api.types.is_datetime64_any_dtype(series.dtype):
        return "date"
    if pd.api.types.is_numeric_dtype(series.dtype):
        if series.nunique(dropna=True) <= 2:
            return "categorical"
        return "numeric"

    values = series.dropna()
    if values.empty:
        return "categorical"

    numeric_values = pd.to_numeric(values, errors="coerce")
    if numeric_values.notna().mean() >= 0.85:
        if numeric_values.nunique(dropna=True) <= 2:
            return "categorical"
        return "numeric"

    date_values = pd.to_datetime(values, errors="coerce", format="mixed")
    if date_values.notna().mean() >= 0.85:
        return "date"

    text_values = values.astype(str)
    has_sentence_structure = text_values.str.contains(r"\s", regex=True).mean() >= 0.5
    if has_sentence_structure and (
        text_values.str.len().median() >= 60
        or (text_values.str.len() >= 80).mean() >= 0.2
    ):
        return "text"

    unique_ratio = values.nunique(dropna=True) / len(values)
    if unique_ratio >= 0.95 and (series.dtype == object or isinstance(series.dtype, pd.StringDtype)):
        return "id"
    return "categorical"


def _outlier_stats(series: pd.Series, semantic_type: SemanticType) -> tuple[int, float | None, float | None]:
    if semantic_type != "numeric":
        return 0, None, None
    numeric = pd.to_numeric(series, errors="coerce").dropna()
    if numeric.empty:
        return 0, None, None

    first_quartile = float(numeric.quantile(0.25))
    third_quartile = float(numeric.quantile(0.75))
    spread = third_quartile - first_quartile
    lower_bound = first_quartile - 1.5 * spread
    upper_bound = third_quartile + 1.5 * spread
    count = int(((numeric < lower_bound) | (numeric > upper_bound)).sum())
    return count, lower_bound, upper_bound


def profile_data(data: pd.DataFrame) -> DataProfile:
    """Summarize schema and common data-quality signals without modifying data."""
    if not isinstance(data, pd.DataFrame):
        raise TypeError("Expected a pandas DataFrame.")
    if data.empty and len(data.columns) == 0:
        raise ValueError("Cannot profile a dataset with no columns.")
    if not data.columns.is_unique:
        raise ValueError("Cannot profile a dataset with duplicate column names.")
    if not all(isinstance(name, str) for name in data.columns):
        raise ValueError("Column names must be strings.")

    columns: list[ColumnProfile] = []
    for name in data.columns:
        series = data[name]
        semantic_type = _infer_type(series, str(name))
        missing_count = int(series.isna().sum())
        outlier_count, lower_bound, upper_bound = _outlier_stats(series, semantic_type)
        columns.append(
            ColumnProfile(
                name=str(name),
                semantic_type=semantic_type,
                dtype=str(series.dtype),
                missing_count=missing_count,
                missing_percent=(missing_count / len(data) * 100) if len(data) else 0.0,
                distinct_count=int(series.nunique(dropna=True)),
                outlier_count=outlier_count,
                outlier_lower_bound=lower_bound,
                outlier_upper_bound=upper_bound,
            )
        )

    return DataProfile(
        row_count=len(data),
        column_count=len(data.columns),
        duplicate_rows=int(data.duplicated().sum()),
        missing_cells=int(data.isna().sum().sum()),
        columns=columns,
    )
