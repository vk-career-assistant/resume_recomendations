FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --system app \
    && useradd --system --gid app app

COPY contracts.py document_parser.py errors.py gigachat_client.py quality.py resume.py worker.py ./
USER app
CMD ["python", "worker.py"]
