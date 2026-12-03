from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from docx import Document

from resume import AnalysisError, extract_text


def make_docx() -> bytes:
    doc = Document()
    doc.add_paragraph("Желаемая должность: ML-инженер")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "2024–2026"
    table.cell(0, 1).text = "Разработка моделей на Python"
    table.cell(1, 0).text = "Навыки"
    table.cell(1, 1).text = "Python, SQL"
    nested = table.cell(1, 1).add_table(rows=1, cols=1)
    nested.cell(0, 0).text = "PyTorch"
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()


def rewrite_zip(data: bytes, *, omit: str | None = None, replace: dict[str, bytes] | None = None) -> bytes:
    output = BytesIO()
    with ZipFile(BytesIO(data)) as original, ZipFile(output, "w", ZIP_DEFLATED) as changed:
        for item in original.infolist():
            if item.filename != omit:
                changed.writestr(item.filename, (replace or {}).get(item.filename, original.read(item)))
    return output.getvalue()


def test_extracts_paragraphs_and_nested_tables_in_reading_order():
    text = extract_text(make_docx())
    assert text.splitlines() == [
        "Желаемая должность: ML-инженер",
        "2024–2026",
        "Разработка моделей на Python",
        "Навыки",
        "Python, SQL",
        "PyTorch",
    ]


def test_rejects_archive_without_content_types():
    with pytest.raises(AnalysisError, match="Word") as error:
        extract_text(rewrite_zip(make_docx(), omit="[Content_Types].xml"))
    assert error.value.code == "INVALID_DOCUMENT"


def test_rejects_macro_enabled_main_part():
    data = make_docx()
    with ZipFile(BytesIO(data)) as archive:
        content_types = archive.read("[Content_Types].xml")
    altered = content_types.replace(
        b"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
        b"application/vnd.ms-word.document.macroEnabled.main+xml",
    )
    with pytest.raises(AnalysisError) as error:
        extract_text(rewrite_zip(data, replace={"[Content_Types].xml": altered}))
    assert error.value.code == "INVALID_DOCUMENT"


def test_removes_existing_contact_patterns():
    doc = Document()
    doc.add_paragraph("Телефон: +7 999 123-45-67")
    doc.add_paragraph("ФИО: Тестовый Кандидат")
    doc.add_paragraph("Навыки: Python, test@example.com, https://example.com")
    stream = BytesIO()
    doc.save(stream)
    text = extract_text(stream.getvalue())
    assert text == "Навыки: Python, ,"


def test_rejects_too_many_zip_entries_before_parsing():
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for number in range(2001):
            archive.writestr(f"extra/{number}", "")
    with pytest.raises(AnalysisError) as error:
        extract_text(output.getvalue())
    assert error.value.code == "DOCUMENT_TOO_LARGE"
