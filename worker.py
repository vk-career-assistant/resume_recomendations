import asyncio
import json
import os
from datetime import datetime, timezone
from uuid import uuid5

import aio_pika
import urllib3
from minio import Minio
from minio.error import MinioException, S3Error
from pydantic import ValidationError

from contracts import DocumentPayload, Task, TaskEvent
from errors import AnalysisError
from gigachat_client import GigaChatClient, http_client
from resume import analyze


def download(storage, bucket, doc):
    if doc.bucket != bucket:
        raise AnalysisError("INVALID_DOCUMENT", "Указан другой бакет.")
    try:
        response = storage.get_object(bucket, doc.objectKey)
        try:
            data = response.read(doc.sizeBytes + 1)
        finally:
            response.close()
            response.release_conn()
    except S3Error as exc:
        if exc.code in ("NoSuchKey", "NoSuchObject"):
            raise AnalysisError("DOCUMENT_NOT_FOUND", "Документ не найден.") from None
        raise AnalysisError("STORAGE_UNAVAILABLE", "Ошибка MinIO.", True) from None
    except (MinioException, urllib3.exceptions.HTTPError, OSError):
        raise AnalysisError("STORAGE_UNAVAILABLE", "Ошибка чтения из MinIO.", True) from None
    if len(data) != doc.sizeBytes:
        raise AnalysisError("INVALID_DOCUMENT", "Размер файла отличается от указанного.")
    return data


async def publish(exchange, route, body, message_id):
    message = aio_pika.Message(
        body=json.dumps(body, ensure_ascii=False).encode(), message_id=message_id,
        content_type="application/json", delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
    )
    await exchange.publish(message, routing_key=route, mandatory=True, timeout=15)


async def event(events, task, status, **fields):
    body = task.model_dump(mode="json", include={"schemaVersion", "taskId", "runId", "resumeId", "taskType", "attempt"})
    # One logical event per task attempt and status, regardless of timestamp or provider wording.
    event_id = str(uuid5(task.taskId, f"{task.attempt}:{status}"))
    body.update(eventId=event_id, timestamp=datetime.now(timezone.utc).isoformat(), status=status, **fields)
    validated = TaskEvent.model_validate_json(json.dumps(body, ensure_ascii=False))
    await publish(events, "ml.task." + status.lower(), validated.to_wire(), event_id)


async def handle(message, events, retries, storage, bucket, client):
    try:
        task = Task.model_validate_json(message.body)
    except ValidationError:
        await message.reject(requeue=False)
        return
    try:
        try:
            doc = DocumentPayload.model_validate(task.payload).document
        except ValidationError:
            raise AnalysisError("INVALID_DOCUMENT", "Неверная ссылка на документ.") from None
        await event(events, task, "PROCESSING")
        data = await asyncio.to_thread(download, storage, bucket, doc)
        result = await analyze(data, client)
    except AnalysisError as exc:
        retry = exc.retryable and task.attempt < 3
        error = {"code": exc.code, "message": str(exc), "retryable": retry}
        await event(events, task, "RETRYING" if retry else "FAILED", error=error)
        if not retry:
            await message.reject(requeue=False)
            return
        attempt = task.attempt + 1
        message_id = str(uuid5(task.taskId, f"attempt:{attempt}"))
        body = task.model_dump(mode="json")
        body.update(attempt=attempt, messageId=message_id)
        await publish(retries, "resume.analysis.retry", body, message_id)
    else:
        await event(events, task, "COMPLETED", payload=result.model_dump())
    await message.ack()


async def main():
    if not os.getenv("GIGACHAT_CREDENTIALS"):
        raise SystemExit("Задайте GIGACHAT_CREDENTIALS.")
    bucket = os.environ["MINIO_BUCKET"]
    storage = Minio(
        os.environ["MINIO_ENDPOINT"], access_key=os.environ["MINIO_ACCESS_KEY"],
        secret_key=os.environ["MINIO_SECRET_KEY"],
        secure=os.getenv("MINIO_SECURE", "true").lower() == "true",
        http_client=urllib3.PoolManager(timeout=urllib3.Timeout(connect=5, read=30), retries=False),
    )
    connection = await aio_pika.connect_robust(os.environ["RABBITMQ_URL"])
    async with connection, http_client() as client:
        model = GigaChatClient(client)
        channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
        await channel.set_qos(prefetch_count=1)
        queue = await channel.get_queue("resume.analysis.tasks")
        events = await channel.get_exchange("careerai.events")
        retries = await channel.get_exchange("careerai.retry")
        async with queue.iterator() as messages:
            async for message in messages:
                await handle(message, events, retries, storage, bucket, model)


if __name__ == "__main__":
    asyncio.run(main())
