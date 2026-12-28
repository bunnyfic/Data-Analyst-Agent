from __future__ import annotations

import pandas as pd
import pandera.pandas as pa

from data_analyst_agent.profiling import DataProfile


def validate_cleaned_data(data: pd.DataFrame, profile: DataProfile) -> list[str]:
    """Validate cleaned columns against the inferred schema and return readable failures."""
    schema_columns: dict[str, pa.Column] = {}
    for column in profile.columns:
        checks = None
        if column.semantic_type == "numeric":
            checks = pa.Check(
                lambda values: pd.to_numeric(values, errors="coerce").notna() | values.isna(),
                error="values must be numeric or missing",
            )
        elif column.semantic_type == "date":
            checks = pa.Check(
                lambda values: pd.api.types.is_datetime64_any_dtype(values),
                error="values must be parsed dates",
            )
        schema_columns[column.name] = pa.Column(
            checks=checks,
            nullable=True,
            required=True,
        )

    schema = pa.DataFrameSchema(schema_columns, strict=True)
    try:
        schema.validate(data, lazy=True)
    except pa.errors.SchemaErrors as error:
        return [
            f"{failure.get('column', 'dataset')}: {failure.get('check', 'validation failed')}"
            for failure in error.failure_cases.to_dict(orient="records")
        ]
    except pa.errors.SchemaError as error:
        return [str(error)]
    return []
