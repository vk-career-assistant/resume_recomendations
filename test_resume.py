import json
import os
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import httpx
from docx import Document

from contracts import Analysis, DOCX_TYPE
from resume import AnalysisError, analyze_file, extract_text
from worker import handle


EXAMPLE = (Path(__file__).parent / "examples/analysis.json").read_text(encoding="utf-8")


def document():
    doc = Document()
    doc.add_paragraph("Python-разработчик")
    doc.add_paragraph("resume@example.org")
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "Python, SQL"
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()


class AnalysisTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.data = document()
        self.answer = EXAMPLE
        self.status = 200
        self.env = patch.dict(os.environ, {"GIGACHAT_CREDENTIALS": "example"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.respond))
        self.addAsyncCleanup(self.client.aclose)

    def respond(self, request):
        if request.url.path.endswith("/oauth"):
            self.assertEqual(request.headers["Authorization"], "Basic example")
            return httpx.Response(200, json={"access_token": "test-token"})
        self.assertEqual(request.url.path, "/v1/chat/completions")
        self.assertEqual(request.headers["Authorization"], "Bearer test-token")
        messages = json.loads(request.content)["messages"]
        self.assertEqual(messages[1]["role"], "user")
        self.assertIn("Python-разработчик\nPython, SQL", messages[1]["content"])
        return httpx.Response(self.status, json={"choices": [
            {"finish_reason": "stop", "message": {"content": self.answer}}
        ]})

    async def test_cli_writes_readable_json(self):
        with TemporaryDirectory() as folder, patch("resume.http_client", return_value=self.client):
            source = Path(folder) / "resume.docx"
            target = Path(folder) / "result.json"
            source.write_bytes(self.data)
            await analyze_file(source, target)
            self.assertEqual(Analysis.model_validate_json(target.read_bytes()), Analysis.model_validate_json(EXAMPLE))

    async def run_worker(self, attempt=1, publish_error=False):
        task = {key: str(uuid4()) for key in ("messageId", "taskId", "runId", "resumeId")}
        task.update(schemaVersion=2, taskType="RESUME_ANALYSIS", attempt=attempt, createdAt="2026-12-01T10:00:00Z",
                    payload={"document": {"bucket": "resumes", "objectKey": "a.docx",
                                          "contentType": DOCX_TYPE, "sizeBytes": len(self.data)}})
        message = AsyncMock()
        message.body = json.dumps(task).encode()
        events, retries, storage = AsyncMock(), AsyncMock(), Mock()
        storage.get_object.return_value.read.return_value = self.data
        if publish_error:
            events.publish.side_effect = [True, ConnectionError()]
            with self.assertRaises(ConnectionError):
                await handle(message, events, retries, storage, "resumes", self.client)
            message.ack.assert_not_awaited()
            return
        await handle(message, events, retries, storage, "resumes", self.client)
        bodies = [json.loads(call.args[0].body) for call in events.publish.await_args_list]
        self.assertTrue(all(b["taskId"] == task["taskId"] for b in bodies))
        return message, bodies, retries

    async def test_completed_contains_profile_and_advice(self):
        msg, events, retries = await self.run_worker()
        self.assertEqual([e["status"] for e in events], ["PROCESSING", "COMPLETED"])
        self.assertEqual(events[-1]["payload"], json.loads(EXAMPLE))
        msg.ack.assert_awaited_once()
        retries.publish.assert_not_awaited()

    async def test_invalid_advice_is_rejected(self):
        self.answer = json.dumps({**json.loads(EXAMPLE), "recommendations": []})
        msg, events, _ = await self.run_worker(attempt=3)
        self.assertEqual(events[-1]["error"]["code"], "INVALID_MODEL_OUTPUT")
        msg.reject.assert_awaited_once_with(requeue=False)
        msg.ack.assert_not_awaited()

    async def test_rate_limit_retries(self):
        self.status = 429
        msg, events, retries = await self.run_worker()
        self.assertEqual(events[-1]["status"], "RETRYING")
        self.assertEqual(json.loads(retries.publish.await_args.args[0].body)["attempt"], 2)
        msg.ack.assert_awaited_once()

    async def test_no_ack_when_publish_fails(self):
        await self.run_worker(publish_error=True)

    def test_bad_document(self):
        with self.assertRaises(AnalysisError) as error:
            extract_text(b"broken")
        self.assertEqual(error.exception.code, "INVALID_DOCUMENT")
