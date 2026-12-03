"""Bounded DOCX validation and text extraction, preserving document order."""

import re
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from defusedxml import ElementTree
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from contracts import MAX_BYTES
from errors import AnalysisError

MAX_ENTRIES = 2000
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_TEXT_CHARS = 100_000
MAIN_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)
CONTENT_TYPES_NS = "{http://schemas.openxmlformats.org/package/2006/content-types}"
CONTACT = re.compile(
    r"[\w.+-]+@[\w.-]+\.\w+|https?://\S+|"
    r"(?<!\d)(?:\+7|8)[ (\-]*\d{3}[ )\-]*\d{3}[ -]*\d{2}[ -]*\d{2}(?!\d)",
    re.I,
)
PRIVATE_LINE = re.compile(
    r"^(?:ФИО|дата рождения|адрес проживания|гражданство|телефон|e-?mail)\s*:",
    re.I,
)


def _validate_archive(data: bytes) -> None:
    try:
        with ZipFile(BytesIO(data)) as archive:
            parts = archive.infolist()
            if len(parts) > MAX_ENTRIES or sum(p.file_size for p in parts) > MAX_UNCOMPRESSED_BYTES:
                raise AnalysisError("DOCUMENT_TOO_LARGE", "Превышен лимит распакованного DOCX.")
            if any(p.flag_bits & 1 for p in parts):
                raise ValueError("encrypted ZIP entry")
            if any(p.filename.lower().endswith("vbaproject.bin") for p in parts):
                raise ValueError("macro-enabled DOCX")
            names = archive.namelist()
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise ValueError("missing OOXML parts")
            content_types = ElementTree.fromstring(
                archive.read("[Content_Types].xml"), forbid_dtd=True
            )
            main_parts = [
                node.get("ContentType")
                for node in content_types.iter(CONTENT_TYPES_NS + "Override")
                if node.get("PartName") == "/word/document.xml"
            ]
            if main_parts != [MAIN_CONTENT_TYPE]:
                raise ValueError("unsupported OOXML main part")
            actual_total = 0
            for part in parts:
                with archive.open(part) as stream:
                    while chunk := stream.read(64 * 1024):
                        actual_total += len(chunk)
                        if actual_total > MAX_UNCOMPRESSED_BYTES:
                            raise AnalysisError(
                                "DOCUMENT_TOO_LARGE", "Превышен лимит распакованного DOCX."
                            )
            for name in names:
                if name.endswith((".xml", ".rels")):
                    ElementTree.fromstring(archive.read(name), forbid_dtd=True)
    except AnalysisError:
        raise
    except Exception:
        raise AnalysisError("INVALID_DOCUMENT", "Не удалось прочитать документ Word (.docx).") from None


def _paragraphs(container):
    for item in container.iter_inner_content():
        if isinstance(item, Paragraph):
            yield item
        elif isinstance(item, Table):
            seen_cells = set()
            for row in item.rows:
                for cell in row.cells:
                    identity = cell._tc
                    if identity not in seen_cells:
                        seen_cells.add(identity)
                        yield from _paragraphs(cell)


def extract_text(data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise AnalysisError("DOCUMENT_TOO_LARGE", "Размер файла превышает 10 МБ.")
    _validate_archive(data)
    try:
        document = Document(BytesIO(data))
        lines: list[str] = []
        length = 0
        for paragraph in _paragraphs(document):
            line = paragraph.text.replace("\t", " ").replace("\n", " ").strip()
            if not line or PRIVATE_LINE.match(line):
                continue
            line = CONTACT.sub("", line).strip()
            if line:
                length += len(line) + 1
                if length > MAX_TEXT_CHARS:
                    raise AnalysisError("DOCUMENT_TOO_LARGE", "Текст резюме длиннее 100 000 символов.")
                lines.append(line)
    except AnalysisError:
        raise
    except Exception:
        raise AnalysisError("INVALID_DOCUMENT", "Не удалось прочитать документ Word (.docx).") from None
    if not lines:
        raise AnalysisError("EMPTY_DOCUMENT", "В документе нет текста для анализа.")
    return "\n".join(lines)
