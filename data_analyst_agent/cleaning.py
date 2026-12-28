from __future__ import annotations

from dataclasses import asdict, dataclass

import pandas as pd

from data_analyst_agent.profiling import DataProfile


@dataclass(frozen=True)
class ChangeLogEntry:
    action: str
    column: str | None
    details: str
    affected_rows: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class CleanResult:
    data: pd.DataFrame
    change_log: list[ChangeLogEntry]


def clean_data(data: pd.DataFrame, profile: DataProfile | None = None) -> CleanResult:
    """Return a cleaned copy and an operation-level audit log; outliers are retained."""
    if not isinstance(data, pd.DataFrame):
        raise TypeError("Expected a pandas DataFrame.")
    if profile is None:
        from data_analyst_agent.profiling import profile_data

        profile = profile_data(data)

    cleaned = data.copy(deep=True)
    log: list[ChangeLogEntry] = []

    for column_profile in profile.columns:
        name = column_profile.name
        if name not in cleaned.columns:
            continue
        series = cleaned[name]
        if column_profile.semantic_type == "numeric" and not pd.api.types.is_numeric_dtype(series):
            converted = pd.to_numeric(series, errors="coerce")
            newly_missing = int((series.notna() & converted.isna()).sum())
            cleaned[name] = converted
            log.append(
                ChangeLogEntry(
                    action="convert_type",
                    column=name,
                    details=f"Converted to numeric; {newly_missing} unparseable value(s) became missing.",
                    affected_rows=int(series.notna().sum()),
                )
            )
        elif column_profile.semantic_type == "date" and not pd.api.types.is_datetime64_any_dtype(series):
            converted = pd.to_datetime(series, errors="coerce", format="mixed")
            newly_missing = int((series.notna() & converted.isna()).sum())
            cleaned[name] = converted
            log.append(
                ChangeLogEntry(
                    action="convert_type",
                    column=name,
                    details=f"Converted to date; {newly_missing} unparseable value(s) became missing.",
                    affected_rows=int(series.notna().sum()),
                )
            )

    duplicate_count = int(cleaned.duplicated().sum())
    if duplicate_count:
        cleaned = cleaned.drop_duplicates().reset_index(drop=True)
        log.append(
            ChangeLogEntry(
                action="remove_duplicates",
                column=None,
                details="Removed exact duplicate rows.",
                affected_rows=duplicate_count,
            )
        )

    for column_profile in profile.columns:
        name = column_profile.name
        if name not in cleaned.columns:
            continue
        missing_count = int(cleaned[name].isna().sum())
        if missing_count == 0:
            continue

        if column_profile.semantic_type in {"id", "text"}:
            log.append(
                ChangeLogEntry(
                    action="leave_missing",
                    column=name,
                    details=(
                        "Missing IDs and free-text values were left unchanged to avoid "
                        "inventing identifiers or altering text."
                    ),
                    affected_rows=missing_count,
                )
            )
            continue

        series = cleaned[name]
        if column_profile.semantic_type == "numeric":
            fill_value = series.median()
            if pd.isna(fill_value):
                log.append(
                    ChangeLogEntry(
                        action="leave_missing",
                        column=name,
                        details="No non-missing numeric values are available for imputation.",
                        affected_rows=missing_count,
                    )
                )
                continue
            cleaned[name] = series.fillna(fill_value)
            strategy = f"Filled missing values with median ({fill_value:g})."
        elif column_profile.semantic_type == "date":
            fill_value = series.mode().iloc[0] if not series.mode().empty else pd.NaT
            if pd.isna(fill_value):
                log.append(
                    ChangeLogEntry(
                        action="leave_missing",
                        column=name,
                        details="No non-missing date values are available for imputation.",
                        affected_rows=missing_count,
                    )
                )
                continue
            cleaned[name] = series.fillna(fill_value)
            strategy = f"Filled missing values with most frequent date ({fill_value})."
        else:
            modes = series.mode(dropna=True)
            if modes.empty:
                fill_value = "Unknown"
                strategy = 'Filled missing values with "Unknown"; no category was available.'
            else:
                fill_value = modes.iloc[0]
                strategy = f"Filled missing values with mode ({fill_value})."
            cleaned[name] = series.fillna(fill_value)

        log.append(
            ChangeLogEntry(
                action="impute_missing",
                column=name,
                details=strategy,
                affected_rows=missing_count,
            )
        )

    outlier_columns = [
        f"{column.name}: {column.outlier_count}"
        for column in profile.columns
        if column.outlier_count
    ]
    if outlier_columns:
        log.append(
            ChangeLogEntry(
                action="flag_outliers",
                column=None,
                details="Outliers retained; IQR counts: " + ", ".join(outlier_columns) + ".",
                affected_rows=sum(
                    column.outlier_count
                    for column in profile.columns
                    if column.outlier_count
                ),
            )
        )

    return CleanResult(data=cleaned, change_log=log)
