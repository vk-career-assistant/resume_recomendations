# Анализ резюме

Модуль читает текст и таблицы Word-резюме, отправляет их в GigaChat и проверяет JSON по схеме в [contracts.py](contracts.py). Один запрос к модели возвращает профиль для подбора вакансий и от одного до пяти советов для пользователя. [Пример результата](examples/analysis.json) содержит синтетические данные.

## Запуск с одним файлом

Нужны Python 3.11+ и ключ авторизации проекта GigaChat API. Установите зависимости в PowerShell.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:GIGACHAT_CREDENTIALS = Read-Host "Ключ авторизации GigaChat" -MaskInput
.\.venv\Scripts\python.exe resume.py "резюме.docx" result.json
```

`-MaskInput` доступен в PowerShell 7.1+. В Windows PowerShell 5.1 можно задать переменную через настройки среды Windows и открыть новый терминал. По умолчанию используются модель `GigaChat` и scope `GIGACHAT_API_PERS`. Для другого тарифа задайте `GIGACHAT_SCOPE`, для другой модели — `GIGACHAT_MODEL`. Если сертификат Минцифры не установлен в системе, задайте путь к доверенному PEM-файлу через `GIGACHAT_CA_BUNDLE_FILE`. [Авторизация](https://developers.sber.ru/docs/ru/gigachat/api/reference/rest/gigachat-api) · [Сертификаты](https://developers.sber.ru/docs/ru/gigachat/certificates)

Вход — текстовый `.docx` до 10 МБ. Извлекаются абзацы, в том числе внутри таблиц. Сканы и старые файлы `.doc` требуют предварительной конвертации. Перед отправкой удаляются распознаваемые контактные строки, email, ссылки и российские телефоны. Имена и другие персональные сведения могут сохраниться. Для демонстрации используйте вымышленное резюме.

После успешной проверки файл результата записывается в UTF-8. Пример чтения в другом Python-модуле:

```python
from pathlib import Path
from contracts import Analysis

result = Analysis.model_validate_json(Path("result.json").read_bytes())
profile_for_matching = result.profile.model_dump()
advice_for_user = result.recommendations
```

Для вызова из async-кода используйте `result = await analyze(docx_bytes, client)` из `resume.py`, где `client` открыт через `async with http_client() as client`.

## Передача бэкенду

[ML_CONTRACT.md](ML_CONTRACT.md) — присланный командный контракт v2. [ТЗ первого модуля](docs/ML_1.md) сохранено для справки. В опубликованной документации [carrier-core](https://github.com/vk-career-assistant/carrier-core) описан v1 с PDF и параллельными задачами. Для сквозного запуска нужен бэкенд, который принимает DOCX, публикует задачи v2 и сохраняет оба поля результата.

Для режима очереди задайте `RABBITMQ_URL`, `MINIO_ENDPOINT` (хост и порт), `MINIO_BUCKET`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY` и те же параметры GigaChat. По умолчанию соединение с MinIO использует HTTPS. Для локального HTTP-хранилища задайте `MINIO_SECURE=false`. Затем выполните:

```powershell
.\.venv\Scripts\python.exe worker.py
```

1. Воркер принимает `RESUME_ANALYSIS` из `resume.analysis.tasks` и читает DOCX по ссылке MinIO.
2. По завершении он публикует событие `COMPLETED` в `careerai.events` с ключом `ml.task.completed`. В `payload` находится тот же JSON, что и при локальном запуске.
3. Бэкенд сохраняет `payload.recommendations` для интерфейса и передаёт `payload.profile` следующему модулю. Вторую задачу создаёт бэкенд.

Очереди, привязки, TTL для retry и DLQ создаёт бэкенд по контракту. Воркер подтверждает обработку после подтверждения публикации брокером. При временной ошибке возможны три логические попытки. При обрыве связи до ACK доставка и обращение к модели могут повториться.

## Проверка без ключа

```powershell
.\.venv\Scripts\python.exe -m unittest -v
```

Тесты извлекают текст из синтетического документа, подставляют HTTP-ответ GigaChat и проверяют результат и сообщения воркера. Для проверки качества самих рекомендаций нужен запуск с реальной моделью.
