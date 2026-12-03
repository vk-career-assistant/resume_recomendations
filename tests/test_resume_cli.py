import asyncio
import json
from io import BytesIO

import pytest
from docx import Document

from contracts import Analysis
from errors import AnalysisError
from resume import analyze, analyze_file


ANALYSIS = {
    "profile": {
        "desiredPosition": "ML-инженер", "experienceYears": None,
        "skills": ["Python"], "workExperience": [], "education": [],
        "languages": [], "location": None, "employmentType": None,
    },
    "recommendations": ["Проекты: уточните вашу роль."],
}


def document() -> bytes:
    doc = Document()
    doc.add_paragraph("Телефон: +7 999 123-45-67")
    doc.add_paragraph("Желаемая должность: ML-инженер")
    doc.add_paragraph("Навыки: Python")
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()


class FakeModel:
    def __init__(self):
        self.received = None

    async def analyze(self, text: str) -> Analysis:
        self.received = text
        return Analysis.model_validate(ANALYSIS)


def test_analyze_passes_cleaned_text_to_model():
    model = FakeModel()
    result = asyncio.run(analyze(document(), model))
    assert result.profile.desiredPosition == "ML-инженер"
    assert model.received == "Желаемая должность: ML-инженер\nНавыки: Python"


def test_cli_writes_valid_json_atomically(tmp_path):
    source = tmp_path / "sample.docx"
    target = tmp_path / "analysis.json"
    source.write_bytes(document())
    asyncio.run(analyze_file(source, target, model=FakeModel()))
    value = json.loads(target.read_text(encoding="utf-8"))
    assert value == ANALYSIS
    assert not list(tmp_path.glob("tmp*"))


def test_invalid_document_does_not_replace_existing_result(tmp_path):
    source = tmp_path / "sample.docx"
    target = tmp_path / "analysis.json"
    source.write_bytes(b"not a docx")
    target.write_text("previous", encoding="utf-8")
    with pytest.raises(AnalysisError):
        asyncio.run(analyze_file(source, target, model=FakeModel()))
    assert target.read_text(encoding="utf-8") == "previous"
