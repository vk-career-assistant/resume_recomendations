import asyncio
import json
from io import BytesIO
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from docx import Document

from contracts import Analysis, DOCX_TYPE, TaskEvent
from errors import AnalysisError
from worker import handle


RESULT = {"profile": {"desiredPosition": "Аналитик", "experienceYears": None,
          "skills": ["SQL"], "workExperience": [], "education": [],
          "languages": [], "location": None, "employmentType": None},
          "recommendations": ["Опыт: уточните задачи по SQL."]}


def sample_doc():
    doc = Document()
    doc.add_paragraph("Аналитик")
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()


class Model:
    def __init__(self, error=None):
        self.error = error

    async def analyze(self, text):
        if self.error:
            raise self.error
        return Analysis.model_validate(RESULT)


def setup(attempt=1, *, bucket="resumes", size=None):
    data = sample_doc()
    task = {key: str(uuid4()) for key in ("messageId", "taskId", "runId", "resumeId")}
    task.update(schemaVersion=2, taskType="RESUME_ANALYSIS", attempt=attempt,
                createdAt="2026-12-01T10:00:00Z",
                payload={"document": {"bucket": bucket, "objectKey": "sample.docx",
                                      "contentType": DOCX_TYPE,
                                      "sizeBytes": len(data) if size is None else size}})
    message = AsyncMock()
    message.body = json.dumps(task).encode()
    events, retries, storage = AsyncMock(), AsyncMock(), Mock()
    storage.get_object.return_value.read.return_value = data
    return task, message, events, retries, storage


def emitted(exchange):
    return [TaskEvent.model_validate_json(call.args[0].body) for call in exchange.publish.await_args_list]


def test_completed_event_and_ack():
    task, message, events, retries, storage = setup()
    asyncio.run(handle(message, events, retries, storage, "resumes", Model()))
    out = emitted(events)
    assert [event.status for event in out] == ["PROCESSING", "COMPLETED"]
    assert out[-1].payload.profile.desiredPosition == "Аналитик"
    assert str(out[-1].taskId) == task["taskId"]
    message.ack.assert_awaited_once()
    retries.publish.assert_not_awaited()


def test_redelivery_event_id_is_stable():
    task, message, events, retries, storage = setup()
    asyncio.run(handle(message, events, retries, storage, "resumes", Model()))
    first = [str(event.eventId) for event in emitted(events)]
    events.publish.reset_mock()
    asyncio.run(handle(message, events, retries, storage, "resumes", Model()))
    assert first == [str(event.eventId) for event in emitted(events)]


def test_error_event_id_is_stable_if_provider_message_changes():
    _, message, events, retries, storage = setup(attempt=3)
    asyncio.run(handle(message, events, retries, storage, "resumes",
                       Model(AnalysisError("MODEL_UNAVAILABLE", "first", True))))
    first = str(emitted(events)[-1].eventId)
    events.publish.reset_mock()
    asyncio.run(handle(message, events, retries, storage, "resumes",
                       Model(AnalysisError("MODEL_UNAVAILABLE", "second", True))))
    assert str(emitted(events)[-1].eventId) == first


@pytest.mark.parametrize("error,attempt,status", [
    (AnalysisError("RATE_LIMITED", "slow", True), 1, "RETRYING"),
    (AnalysisError("INVALID_DOCUMENT", "bad"), 1, "FAILED"),
    (AnalysisError("RATE_LIMITED", "slow", True), 3, "FAILED"),
])
def test_retry_or_fail(error, attempt, status):
    task, message, events, retries, storage = setup(attempt)
    asyncio.run(handle(message, events, retries, storage, "resumes", Model(error)))
    assert emitted(events)[-1].status == status
    if status == "RETRYING":
        body = json.loads(retries.publish.await_args.args[0].body)
        assert body["attempt"] == 2
        message.ack.assert_awaited_once()
    else:
        message.reject.assert_awaited_once_with(requeue=False)
        message.ack.assert_not_awaited()


def test_bucket_mismatch_fails_before_download():
    _, message, events, retries, storage = setup(bucket="other")
    asyncio.run(handle(message, events, retries, storage, "resumes", Model()))
    assert emitted(events)[-1].error.code == "INVALID_DOCUMENT"
    storage.get_object.assert_not_called()


def test_publish_failure_does_not_ack():
    _, message, events, retries, storage = setup()
    events.publish.side_effect = ConnectionError("broker down")
    with pytest.raises(ConnectionError):
        asyncio.run(handle(message, events, retries, storage, "resumes", Model()))
    message.ack.assert_not_awaited()


def test_invalid_task_rejected():
    _, message, events, retries, storage = setup()
    message.body = b"{}"
    asyncio.run(handle(message, events, retries, storage, "resumes", Model()))
    message.reject.assert_awaited_once_with(requeue=False)
    events.publish.assert_not_awaited()
