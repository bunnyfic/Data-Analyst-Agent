from io import BytesIO

import pandas as pd
import pytest
from docx import Document

from data_analyst_agent.ingestion import read_uploaded_data


def test_json_and_jsonl_uploads_become_tables():
    json_data = read_uploaded_data(
        "records.json",
        b'[{"customer":{"name":"Ada"},"amount":12},{"customer":{"name":"Lin"},"amount":18}]',
    )
    jsonl_data = read_uploaded_data(
        "events.jsonl",
        b'{"event":"open","count":1}\n{"event":"close","count":2}\n',
    )

    assert json_data.to_dict(orient="records") == [
        {"customer.name": "Ada", "amount": 12},
        {"customer.name": "Lin", "amount": 18},
    ]
    assert jsonl_data["event"].tolist() == ["open", "close"]


def test_text_documents_are_loaded_as_nonempty_text_records():
    data = read_uploaded_data("notes.md", b"# Findings\n\nRevenue increased this quarter.")

    assert data["text"].tolist() == ["# Findings", "Revenue increased this quarter."]


def test_docx_text_and_table_content_are_extracted():
    document = Document()
    document.add_paragraph("Quarterly summary")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Region"
    table.cell(0, 1).text = "Sales"
    content = BytesIO()
    document.save(content)

    data = read_uploaded_data("report.docx", content.getvalue())

    assert data["text"].tolist() == ["Quarterly summary", "Region | Sales"]


def test_unsupported_file_type_is_rejected():
    with pytest.raises(ValueError, match="Unsupported file type"):
        read_uploaded_data("archive.zip", b"")


def test_parquet_upload_round_trip(tmp_path):
    source = pd.DataFrame({"amount": [12, 18], "region": ["North", "South"]})
    path = tmp_path / "records.parquet"
    source.to_parquet(path, index=False)

    result = read_uploaded_data("records.parquet", path.read_bytes())

    pd.testing.assert_frame_equal(result, source)
