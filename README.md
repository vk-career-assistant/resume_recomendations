# Анализ резюме

Сервис принимает DOCX до 10 МиБ, извлекает абзацы и таблицы, удаляет распознаваемые контактные строки, email, ссылки и российские телефоны, затем запрашивает у GigaChat профиль и 1–5 советов. Советы ориентируются на желаемую должность из резюме. Очистка не гарантирует удаление всех персональных данных.

Результат `Analysis` состоит из `profile` с восемью полями контракта v2 и массива `recommendations`. Профиль предназначен сервису подбора вакансий; советы — пользователю. Схемы и вымышленные примеры лежат в `contracts/`, командный контракт — в [ML_CONTRACT.md](ML_CONTRACT.md).

Подробная схема взаимодействия с backend, MinIO, RabbitMQ, GigaChat, подбором вакансий и frontend, а также расхождения с текущим v1 описаны в [документе интеграции](docs/integration.md).


## Локальный запуск

Нужны Python 3.12 и ключ GigaChat API. В PowerShell из этой папки:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:GIGACHAT_CREDENTIALS = Read-Host 'Authorization Key' -MaskInput
$env:GIGACHAT_MODEL = 'GigaChat-3-Ultra'
.\.venv\Scripts\python.exe resume.py 'резюме.docx' result.json
```

Проверьте `python --version`: требуется 3.12. Если `python` не указывает на нужную версию, замените его в первой команде полным путём к установленному `python.exe` версии 3.12.

Переменные, заданные через `$env:`, действуют только в текущем PowerShell. Если сертификат GigaChat не доверен системой, задайте `GIGACHAT_CA_BUNDLE_FILE` с путём к доверенному PEM-файлу; проверку TLS не отключайте. `GIGACHAT_STRUCTURED_OUTPUT=true` включает `response_format: json_schema` после проверки поддержки на вашем scope и модели; по умолчанию используется инструкция с локальной строгой проверкой JSON. При неверном формате допустима одна попытка исправления ответа.

CLI пишет валидный JSON атомарно и не печатает содержимое резюме. Старый `.doc` нужно конвертировать в `.docx`; сканы и изображения не поддерживаются.

## Worker

Переменные окружения перечислены в `.env.example`. `python worker.py` читает задачу `RESUME_ANALYSIS` v2 из `resume.analysis.tasks`, скачивает DOCX из MinIO и публикует `PROCESSING`, затем `COMPLETED`, `RETRYING` или `FAILED` через RabbitMQ. `COMPLETED.payload` содержит тот же `Analysis`, что и CLI. Бэкенд передаёт `payload.profile` сервису подбора вакансий и сохраняет `payload.recommendations` для пользователя.

Очереди, маршруты, retry TTL и DLQ создаёт бэкенд. Worker подтверждает сообщение после подтверждения публикации; возможны повторные доставки. `eventId` стабилен для пары `(taskId, attempt, status)`, чтобы бэкенд мог дедуплицировать событие. После трёх попыток задача завершается `FAILED`. Полный сквозной запуск требует миграции `carrier-core` с PDF/v1 на DOCX/v2.

Состояние на 3 декабря 2026 года: локальный CLI с реальным DOCX и GigaChat проверен, unit/contract tests проходят, Docker-образ собирался. Поток RabbitMQ + MinIO с настоящим backend v2 ещё не проверен. Текущий `vacancy_parser` не реализует matching worker, поэтому готовность нашего сервиса не означает готовность всего пользовательского сценария.

## Проверка и Docker

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
docker build -t resume-recommendations:local .
```

Docker запускает worker от непривилегированного пользователя. Локальный CLI работает без RabbitMQ и MinIO. Скрипт `scripts/test_gigachat.ps1` делает отдельный пробный запрос к API; ключ берётся только из текущего окружения.
