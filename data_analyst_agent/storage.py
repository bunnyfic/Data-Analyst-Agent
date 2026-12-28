from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from data_analyst_agent.models import AnalysisPlan
from data_analyst_agent.profiling import DataProfile


def _database_path() -> Path:
    configured_path = os.getenv("DATA_ANALYST_DB_PATH")
    if configured_path:
        return Path(configured_path).expanduser()
    return Path(__file__).resolve().parent.parent / "data_analyst_agent.db"


def _ensure_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS analysis_runs (
            run_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            file_name TEXT NOT NULL,
            business_goal TEXT NOT NULL,
            row_count INTEGER NOT NULL,
            column_count INTEGER NOT NULL,
            plan_json TEXT NOT NULL
        )
        """
    )


def save_run(
    run_id: str,
    file_name: str,
    business_goal: str,
    profile: DataProfile,
    plan: AnalysisPlan,
) -> None:
    """Persist run metadata only; uploaded row-level data is never stored."""
    path = _database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        _ensure_schema(connection)
        connection.execute(
            """
            INSERT INTO analysis_runs
                (run_id, created_at, file_name, business_goal, row_count, column_count, plan_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                datetime.now(timezone.utc).isoformat(),
                file_name,
                business_goal,
                profile.row_count,
                profile.column_count,
                json.dumps(asdict(plan), default=str),
            ),
        )


def recent_runs(limit: int = 5) -> list[dict[str, object]]:
    if limit < 1:
        raise ValueError("Run history limit must be at least one.")
    path = _database_path()
    if not path.exists():
        return []

    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        _ensure_schema(connection)
        rows = connection.execute(
            """
            SELECT run_id, created_at, file_name, row_count, column_count, business_goal
            FROM analysis_runs
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]
