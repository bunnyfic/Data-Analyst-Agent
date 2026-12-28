from __future__ import annotations

import io
import json
from pathlib import Path
from zipfile import BadZipFile

import pandas as pd
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from pypdf import PdfReader
from pypdf.errors import PdfReadError, PdfStreamError


SUPPORTED_UPLOAD_TYPES = {
    ".csv",
    ".tsv",
    ".xlsx",
    ".xls",
    ".json",
    ".jsonl",
    ".ndjson",
    ".parquet",
    ".txt",
    ".md",
    ".pdf",
    ".docx",
}


def _read_json(content: bytes, lines: bool) -> pd.DataFrame:
    if lines:
        return pd.read_json(io.BytesIO(content), lines=True)

    value = json.loads(content.decode("utf-8-sig"))
    if isinstance(value, list):
        if not value or all(isinstance(item, dict) for item in value):
            return pd.json_normalize(value)
        return pd.DataFrame({"value": value})
    if isinstance(value, dict):
        return pd.json_normalize(value)
    raise ValueError("JSON files must contain an object or array.")


def _read_document(suffix: str, content: bytes) -> pd.DataFrame:
    if suffix in {".txt", ".md"}:
        text = content.decode("utf-8-sig")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        return pd.DataFrame({"text": lines})

    if suffix == ".pdf":
        pages = PdfReader(io.BytesIO(content)).pages
        rows = [
            {"page": index, "text": page.extract_text() or ""}
            for index, page in enumerate(pages, start=1)
        ]
        rows = [row for row in rows if row["text"].strip()]
        return pd.DataFrame(rows)

    document = Document(io.BytesIO(content))
    paragraphs = [paragraph.text.strip() for paragraph in document.paragraphs]
    table_rows = [
        " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
        for table in document.tables
        for row in table.rows
    ]
    return pd.DataFrame(
        {"text": [text for text in [*paragraphs, *table_rows] if text]}
    )


def read_uploaded_data(file_name: str, content: bytes) -> pd.DataFrame:
    """Load supported table and text-document formats into an analysis-ready table."""
    suffix = Path(file_name).suffix.lower()
    if suffix not in SUPPORTED_UPLOAD_TYPES:
        supported = ", ".join(sorted(SUPPORTED_UPLOAD_TYPES))
        raise ValueError(f"Unsupported file type {suffix or '(none)'}. Supported types: {supported}.")

    try:
        if suffix in {".txt", ".md", ".pdf", ".docx"}:
            frame = _read_document(suffix, content)
        elif suffix == ".csv":
            frame = pd.read_csv(io.BytesIO(content))
        elif suffix == ".tsv":
            frame = pd.read_csv(io.BytesIO(content), sep="\t")
        elif suffix in {".json", ".jsonl", ".ndjson"}:
            frame = _read_json(content, lines=suffix in {".jsonl", ".ndjson"})
        elif suffix == ".parquet":
            frame = pd.read_parquet(io.BytesIO(content))
        else:
            frame = pd.read_excel(io.BytesIO(content))
    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        pd.errors.ParserError,
        pd.errors.EmptyDataError,
        ValueError,
        OSError,
        ImportError,
        BadZipFile,
        PdfReadError,
        PdfStreamError,
        PackageNotFoundError,
    ) as error:
        raise ValueError(f"Invalid or unreadable {suffix} file: {error}") from error

    if frame.empty or len(frame.columns) == 0:
        raise ValueError("The uploaded file has no extractable data rows or columns.")
    if not frame.columns.is_unique:
        raise ValueError("The uploaded file contains duplicate column names. Rename them and try again.")
    if not all(isinstance(column, str) for column in frame.columns):
        raise ValueError("Column names must be text values.")
    return frame
