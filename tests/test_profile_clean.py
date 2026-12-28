import pandas as pd

from data_analyst_agent.cleaning import clean_data
from data_analyst_agent.profiling import profile_data


def test_profile_detects_types_missing_duplicates_and_outliers():
    data = pd.DataFrame(
        {
            "order_id": [1, 2, 3, 4, 5, 6, 7, None, 9, 10, 9],
            "amount": [10, 11, None, 12, 14, 13, 15, 16, 17, 1000, 17],
            "segment": ["A", "B", "A", None, "A", "C", "C", "B", "A", "B", "A"],
            "ordered_at": [
                "2025-01-01",
                "2025-01-02",
                "2025-01-03",
                None,
                "2025-01-05",
                "2025-01-06",
                "2025-01-07",
                "2025-01-08",
                "2025-01-09",
                "2025-01-10",
                "2025-01-09",
            ],
        }
    )

    profile = profile_data(data)
    by_name = {column.name: column for column in profile.columns}

    assert {name: column.semantic_type for name, column in by_name.items()} == {
        "order_id": "id",
        "amount": "numeric",
        "segment": "categorical",
        "ordered_at": "date",
    }
    assert profile.duplicate_rows == 1
    assert profile.missing_cells == 4
    assert by_name["order_id"].missing_count == 1
    assert by_name["amount"].outlier_count == 1
    assert by_name["segment"].missing_count == 1


def test_cleaning_converts_imputes_removes_duplicates_and_retains_outliers():
    data = pd.DataFrame(
        {
            "order_id": ["1", "2", "3", "4", "5", "6", "7", None, "9", "10", "9"],
            "amount": ["10", "11", None, "12", "14", "13", "15", "16", "17", "1000", "17"],
            "segment": ["A", "B", "A", None, "A", "C", "C", "B", "A", "B", "A"],
            "ordered_at": [
                "2025-01-01",
                "2025-01-02",
                "2025-01-03",
                None,
                "2025-01-05",
                "2025-01-06",
                "2025-01-07",
                "2025-01-08",
                "2025-01-09",
                "2025-01-10",
                "2025-01-09",
            ],
        }
    )
    original = data.copy(deep=True)

    result = clean_data(data, profile_data(data))
    by_action = {entry.action for entry in result.change_log}

    assert data.equals(original)
    assert len(result.data) == 10
    assert pd.api.types.is_numeric_dtype(result.data["amount"])
    assert pd.api.types.is_datetime64_any_dtype(result.data["ordered_at"])
    assert result.data["amount"].isna().sum() == 0
    assert result.data["segment"].isna().sum() == 0
    assert result.data["order_id"].isna().sum() == 1
    assert 1000 in result.data["amount"].tolist()
    assert {"convert_type", "remove_duplicates", "impute_missing", "flag_outliers"} <= by_action
    assert any(
        entry.column == "order_id" and entry.action == "leave_missing"
        for entry in result.change_log
    )


def test_free_text_is_profiled_and_missing_values_are_preserved():
    data = pd.DataFrame(
        {
            "comment": [
                "Customers reported that delivery was later than the expected date.",
                None,
                "Several customers asked for more product information before ordering.",
            ]
        }
    )

    profile = profile_data(data)
    cleaned = clean_data(data, profile)

    assert profile.columns[0].semantic_type == "text"
    assert cleaned.data["comment"].isna().sum() == 1
    assert any(
        entry.column == "comment" and entry.action == "leave_missing"
        for entry in cleaned.change_log
    )
