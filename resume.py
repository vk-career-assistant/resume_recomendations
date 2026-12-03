"""Shared DOCX analysis pipeline and local command line entry point."""

import argparse
import asyncio
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Protocol

import httpx

from contracts import Analysis, MAX_BYTES
from document_parser import extract_text
from errors import AnalysisError
from gigachat_client import GigaChatClient, http_client
from quality import remove_false_date_advice


class ResumeModel(Protocol):
    async def analyze(self, text: str) -> Analysis: ...


async def analyze(data: bytes, model: ResumeModel | httpx.AsyncClient) -> Analysis:
    text = await asyncio.to_thread(extract_text, data)
    if isinstance(model, httpx.AsyncClient):
        model = GigaChatClient(model)
    result = await model.analyze(text)
    return remove_false_date_advice(text, result)


async def analyze_file(source: Path, target: Path, *, model: ResumeModel | None = None) -> None:
    if source.suffix.lower() != ".docx" or target.suffix.lower() != ".json":
        raise ValueError("Укажите входной .docx и выходной .json.")
    with source.open("rb") as file:
        data = file.read(MAX_BYTES + 1)
    if model is None:
        async with http_client() as client:
            result = await analyze(data, GigaChatClient(client))
    else:
        result = await analyze(data, model)
    with NamedTemporaryFile(dir=target.parent, delete=False) as temp:
        path = Path(temp.name)
    try:
        path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        path.replace(target)
    finally:
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="Анализ Word-резюме через GigaChat")
    cli.add_argument("docx", type=Path)
    cli.add_argument("json", type=Path)
    args = cli.parse_args()
    try:
        asyncio.run(analyze_file(args.docx, args.json))
    except (AnalysisError, ValueError, OSError) as exc:
        cli.exit(1, f"{exc}\n")
