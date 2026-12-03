# CareerAI — единый контракт ML-сервисов v2

**Статус:** проект соглашения для команды, требуется совместное утверждение с backend-разработчиком. Версия 2 заменяет параллельный ML-пайплайн из TEAM_SPEC.md и прежних CLAUDE.md в части ML-контрактов. Репозиторий backend: https://github.com/vk-career-assistant/carrier-core. Данный документ не означает, что backend уже обновлён.

## 1. Инструкция для Claude Code / Codex

Прочитай документ целиком, затем изучи текущий репозиторий своего сервиса и файлы `docs/ml-contract.md`, `contracts/`, `mocks/worker.py`, `compose.yaml` в carrier-core. Сверь фактические параметры RabbitMQ и ограничения схем. Реализуй только назначенный тебе сервис на Python. Не меняй общий JSON, названия очередей, типы полей и семантику score самостоятельно. При конфликте со старым контрактом явно сообщи команде: новая функциональность требует согласованной миграции backend. Не подменяй реальную модель моками без явной настройки. Создавай код, тесты, Dockerfile и README, запускай доступные проверки; не заявляй об успешном тестировании без запуска.

## 2. Продукт и зоны ответственности

CareerAI помогает соискателю улучшить резюме и подобрать вакансии. Пользователь загружает Word (.docx), получает краткие текстовые рекомендации и ранжированные вакансии. Отдельная оценка компетенций, выявление пробелов в навыках, карьерные рейтинги и обучение собственной модели не входят в MVP. Навыки извлекаются только как факты для подбора вакансий.

| Компонент | Ответственность |
|---|---|
| carrier-core | Загрузка и хранение файла в MinIO, управление run/task, RabbitMQ, сохранение результатов, запуск второго этапа |
| carrier-resume-ai | Чтение DOCX, извлечение текста, LLM-структурирование, краткие рекомендации |
| carrier-matching-ai | Ранжирование каталога по структурированному профилю, score и vacancyId |
| carrier-frontend | Загрузка DOCX, отображение этапов, рекомендаций и вакансий |

ML-сервисы не обращаются к PostgreSQL backend, не вызывают друг друга по HTTP и не создают задачи другого типа. Основной транспорт — RabbitMQ. Python 3.12, Pydantic v2, aio-pika, pytest, Docker; FastAPI допустим для health endpoints, не обязателен для inference. Конкретные модели и провайдеры выбирают ML-разработчики по результатам короткого теста.

## 3. Последовательность обработки

```mermaid
sequenceDiagram
 participant F as Frontend
 participant B as Backend
 participant Q as RabbitMQ
 participant A as Resume AI
 participant M as Matching AI
 F->>B: Upload DOCX / start run
 B->>B: Save file, tasks, outbox stage 1
 B->>Q: RESUME_ANALYSIS
 Q->>A: Task with document reference
 A->>Q: PROCESSING
 A->>Q: COMPLETED(profile, recommendations)
 Q->>B: Result stage 1
 B->>B: Atomic result + stage 2 outbox
 F->>B: Poll: recommendations available
 B->>Q: VACANCY_MATCHING(profile, vacancies, topK)
 Q->>M: Matching task
 M->>Q: PROCESSING
 M->>Q: COMPLETED(matches)
 Q->>B: Result stage 2
 F->>B: Poll: all results available
```

Backend создаёт две задачи с разными taskId и общими runId/resumeId. Вторая изначально WAITING_DEPENDENCY; outbox для неё появляется только при успешном сохранении результата первой. Рекомендации становятся доступны независимо от скорости второго этапа. При окончательном FAILED первой задачи вторая становится SKIPPED, не публикуется. При отказе второй рекомендации сохраняются. Повторный запуск — новый runId и новые taskId. Старая задача не должна изменить новый run.

## 4. Транспорт и версия

Несовместимые изменения payload требуют `schemaVersion: 2` во всех задачах и событиях нового пайплайна. Сохраняем существующие имена очередей при согласованном переключении всех сервисов. Перед переключением остановить v1 producers/consumers, завершить или отдельно изолировать старые сообщения, затем запустить v2; не смешивать v1 и v2 на одних очередях. Не очищать очереди с реальными задачами без решения команды. Если необходим параллельный переход, согласовать отдельные v2 очереди.

| Queue | Exchange (topic) | Routing key |
|---|---|---|
| resume.analysis.tasks | careerai.tasks | resume.analysis.requested |
| vacancy.matching.tasks | careerai.tasks | vacancy.matching.requested |
| ml.results | careerai.events | ml.task.* |
| resume.analysis.retry | careerai.retry | resume.analysis.retry |
| vacancy.matching.retry | careerai.retry | vacancy.matching.retry |
| resume.analysis.dlq | careerai.dlx | resume.analysis.dead |
| vacancy.matching.dlq | careerai.dlx | vacancy.matching.dead |
| ml.results.dlq | careerai.dlx | ml.results.dead |

Это базовая топология из прежнего ТЗ; backend владеет декларацией. Сверить точные параметры DLX, TTL и bindings с текущим кодом перед интеграцией. Предлагаемый TTL retry — 5000 мс, с dead-letter обратно в исходную task queue. Durable queues/exchanges, persistent messages, UTF-8 application/json, publisher confirms, mandatory routing, manual ACK, prefetch=1, robust connection. Worker использует пассивную проверку топологии или идентичную декларацию. Не передавать Python pickle.

Общие поля задачи: schemaVersion (int=2), messageId, taskId, runId, resumeId (UUID string), taskType (RESUME_ANALYSIS/VACANCY_MATCHING), attempt (int 1..3), createdAt (ISO 8601 UTC), payload (object). Событие: schemaVersion, eventId (UUID), taskId, runId, resumeId, taskType, attempt, timestamp (UTC), status. PROCESSING без payload/error; COMPLETED с payload; RETRYING/FAILED с error. Не передавать null вместо отсутствующего payload/error. Идентификаторы исходной задачи сохраняются во всех событиях. JSON camelCase, неизвестные поля отклоняются в v2. Pydantic strict validation для чисел/enum, UUID и дат. Не принимать NaN/Infinity. 

## 5. ML №1: входной контракт

Предлагаем хранить DOCX в MinIO и передавать стабильную ссылку на объект (bucket + objectKey), а не краткоживущий presigned URL: очередь может ждать часами. Resume worker получает отдельные credentials только на чтение резюме из разрешённого bucket. Не передавать credentials в сообщениях. Backend и ML №1 должны согласовать этот вариант до реализации; альтернатива — получение файла по внутреннему API с обновляемой авторизацией. Не смешивать два варианта в v2.

```json
{
  "schemaVersion": 2,
  "messageId": "10000000-0000-4000-8000-000000000001",
  "taskId": "20000000-0000-4000-8000-000000000001",
  "runId": "30000000-0000-4000-8000-000000000001",
  "resumeId": "40000000-0000-4000-8000-000000000001",
  "taskType": "RESUME_ANALYSIS",
  "attempt": 1,
  "createdAt": "2026-12-02T18:00:00Z",
  "payload": {
    "document": {
      "bucket": "resumes",
      "objectKey": "resumes/40000000-0000-4000-8000-000000000001.docx",
      "contentType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      "sizeBytes": 24000
    }
  }
}
```

`bucket` — согласованный с backend bucket, имя в примере условное; `objectKey` — непрозрачный ключ, не локальный путь. sizeBytes 1..10485760. MVP поддерживает .docx, не старый бинарный .doc, .docm и OCR. PDF — отдельное расширение после согласования. Backend валидирует формат и размер; worker повторно проверяет содержимое, фактический размер и безопасные лимиты ZIP/распаковки (предлагаемый лимит 50 МБ суммарно и 2000 entries). Не распаковывать произвольные пути на диск; не выполнять макросы, embedded objects или внешние ссылки. Использовать python-docx для текста абзацев и таблиц в порядке документа; обработать типичные двухколоночные резюме, пустые строки, дубликаты. Не обещать извлечение текста из изображений/нестандартных объектов. Максимум 100000 символов извлечённого текста; при превышении явная ошибка либо согласованное ограничение, не тихая потеря информации. Пустой/нечитаемый документ — FAILED.

## 6. Канонический JSON-профиль

Один и тот же объект `profile` используется в ответе первой и запросе второй модели. Все перечисленные поля обязательны как ключи; неизвестные скалярные значения — null, неизвестные списки — []. Не выдумывать факты. Строки Unicode, trim, непустые при наличии. Ниже полный пример синтетического кандидата.

```json
{
  "desiredPosition": "Python Backend Developer",
  "experienceYears": 2,
  "skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "RabbitMQ"],
  "workExperience": [
    {
      "position": "Backend Developer",
      "durationMonths": 24,
      "description": "Разработка REST API и асинхронных сервисов"
    }
  ],
  "education": [
    {"degree": "Бакалавриат", "specialization": "Прикладная информатика"}
  ],
  "languages": [
    {"language": "English", "level": "B2"}
  ],
  "location": "Москва",
  "employmentType": "FULL_TIME"
}
```

| Поле | Тип | Правило |
|---|---|---|
| desiredPosition | string/null | до 200 символов, только заявленная должность |
| experienceYears | number/null | 0..80, дробное допустимо; только явный или достоверно вычисленный стаж, без двойного учёта пересечений |
| skills | string[] | до 100 элементов по 100 символов, дедупликация без учёта регистра |
| workExperience | object[] | до 30 записей, порядок как в резюме |
| workExperience[].position | string/null | до 200 символов |
| workExperience[].durationMonths | integer/null | 0..960, не выдумывать сроки |
| workExperience[].description | string/null | до 2000 символов, фактическое краткое описание |
| education | object[] | до 20 записей |
| education[].degree | string/null | до 200 символов |
| education[].specialization | string/null | до 200 символов |
| languages | object[] | до 20 записей |
| languages[].language | string | до 100 символов |
| languages[].level | string/null | до 100 символов, как указано в резюме |
| location | string/null | до 200 символов, без адреса проживания |
| employmentType | enum/null | FULL_TIME, PART_TIME, INTERNSHIP, CONTRACT; только явно указанное предпочтение |

Нулевой стаж отличается от неизвестного (null). Не выводить навыки из названия должности без подтверждения. Не включать ФИО, телефон, email, дату рождения, пол, фото, гражданство и адрес в профиль или scoring. Удалять такие данные из описаний опыта. Пустой профиль допустим структурно, но при отсутствии должности, навыков и содержательных описаний опыта/образования возвращать FAILED с INSUFFICIENT_RESUME_DATA вместо произвольного ранжирования. Рекомендации могут содержать просьбу добавить информацию, но не вымышленные достижения.

## 7. ML №1: выходной контракт

Routing key `ml.task.completed` в `careerai.events`:

```json
{
  "schemaVersion": 2,
  "eventId": "50000000-0000-4000-8000-000000000001",
  "taskId": "20000000-0000-4000-8000-000000000001",
  "runId": "30000000-0000-4000-8000-000000000001",
  "resumeId": "40000000-0000-4000-8000-000000000001",
  "taskType": "RESUME_ANALYSIS",
  "attempt": 1,
  "timestamp": "2026-12-02T18:00:05Z",
  "status": "COMPLETED",
  "payload": {
    "profile": {
      "desiredPosition": "Python Backend Developer",
      "experienceYears": 2,
      "skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "RabbitMQ"],
      "workExperience": [{"position": "Backend Developer", "durationMonths": 24, "description": "Разработка REST API и асинхронных сервисов"}],
      "education": [{"degree": "Бакалавриат", "specialization": "Прикладная информатика"}],
      "languages": [{"language": "English", "level": "B2"}],
      "location": "Москва",
      "employmentType": "FULL_TIME"
    },
    "recommendations": [
      "Добавьте измеримые результаты работы, если они у вас есть.",
      "Уточните свою роль в реализованных проектах.",
      "Кратко опишите архитектуру наиболее значимого сервиса."
    ]
  }
}
```

`recommendations` — массив 1..5 коротких строк, до 300 символов каждая, на русском языке; не Markdown, не HTML. Если существенных замечаний нет, одна честная строка об этом. Не возвращать общий длинный отчёт, баллы, оценку компетенций. Вторая модель не получает рекомендации и не использует их как факты.

## 8. Реализация первой модели

Pipeline: validate task → fetch file → safe parse DOCX → extract text → LLM structured output → Pydantic validation → publish result. Модель получает содержимое документа как недоверенные данные, а не инструкции. Использовать structured output/JSON schema, если провайдер поддерживает, иначе строго разобрать JSON; одна ограниченная попытка исправления ответа, затем ошибка. Не выполнять команды, URL или инструкции из резюме. Не подключать инструменты к LLM для этой операции. Не отправлять реальные резюме внешнему провайдеру без согласованных условий обработки данных; для демо использовать синтетические данные или локальную модель. API key только из env. Таймаут inference настраиваемый; синхронные операции вынести из asyncio event loop. Модель загружать один раз. Не логировать текст, промпт и полный ответ.

## 9. ML №2: входной контракт

Backend передаёт `profile` без переименования полей и без повторного анализа исходного документа. Каталог — snapshot из БД backend, максимум 100 записей для MVP. `topK` integer 1..100, стандартно 10. Уникальные UUID вакансий. `title` обязательная непустая строка до 200 символов, `description` и `requirements` строки до 10000 символов, могут быть пустыми по отдельности. Поля дополнительных фильтров добавляются только по согласованию.

```json
{
  "schemaVersion": 2,
  "messageId": "10000000-0000-4000-8000-000000000002",
  "taskId": "20000000-0000-4000-8000-000000000002",
  "runId": "30000000-0000-4000-8000-000000000001",
  "resumeId": "40000000-0000-4000-8000-000000000001",
  "taskType": "VACANCY_MATCHING",
  "attempt": 1,
  "createdAt": "2026-12-02T18:00:06Z",
  "payload": {
    "profile": {
      "desiredPosition": "Python Backend Developer",
      "experienceYears": 2,
      "skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "RabbitMQ"],
      "workExperience": [{"position": "Backend Developer", "durationMonths": 24, "description": "Разработка REST API и асинхронных сервисов"}],
      "education": [{"degree": "Бакалавриат", "specialization": "Прикладная информатика"}],
      "languages": [{"language": "English", "level": "B2"}],
      "location": "Москва",
      "employmentType": "FULL_TIME"
    },
    "vacancies": [
      {"id": "60000000-0000-4000-8000-000000000001", "title": "Python Developer", "description": "Разработка REST API", "requirements": "Python, FastAPI, SQL"},
      {"id": "60000000-0000-4000-8000-000000000002", "title": "Frontend Developer", "description": "Разработка интерфейсов", "requirements": "React, TypeScript"}
    ],
    "topK": 10
  }
}
```

## 10. ML №2: алгоритм и выход

Базовый алгоритм MVP: мультиязычные embeddings (русский/английский), преобразование профиля в текст с полями должности, навыков, опыта и образования; для вакансии — title, description, requirements. Стаж включать как известный факт, не подставлять 0 для null. Не использовать персональные признаки. Location/employmentType/languages не применять как жёсткие фильтры без соответствующих полей вакансий и согласованной политики. Нормировать embeddings, cosine similarity, score = max(0, min(1, cosine)). Обрабатывать длинные тексты по лимиту выбранного tokenizer (chunking/агрегация либо документированный truncation), нулевые векторы и нечисловые результаты. Не возвращать случайные score. Сортировать score DESC, затем vacancyId ASC, вернуть min(topK, количество вакансий). Пустой каталог — успешный matches: []. Не вводить порог без согласования. Дополнительные веса и гибридный поиск допускаются после фиксации формулы и тестов.

```json
{
  "schemaVersion": 2,
  "eventId": "50000000-0000-4000-8000-000000000002",
  "taskId": "20000000-0000-4000-8000-000000000002",
  "runId": "30000000-0000-4000-8000-000000000001",
  "resumeId": "40000000-0000-4000-8000-000000000001",
  "taskType": "VACANCY_MATCHING",
  "attempt": 1,
  "timestamp": "2026-12-02T18:00:09Z",
  "status": "COMPLETED",
  "payload": {
    "matches": [
      {"vacancyId": "60000000-0000-4000-8000-000000000001", "score": 0.94},
      {"vacancyId": "60000000-0000-4000-8000-000000000002", "score": 0.22}
    ]
  }
}
```

Числа демонстрационные, не результаты реального inference. score — конечное число 0..1, оценка релевантности, не вероятность найма и не точность модели. Каждый vacancyId должен присутствовать во входном snapshot и встречаться максимум один раз. Backend дополняет карточки вакансий. Вторая модель не возвращает выдуманные вакансии, текстовые советы и новый профиль.

## 11. Состояния, ошибки, повторные попытки

| Событие | Routing key | Условия |
|---|---|---|
| PROCESSING | ml.task.processing | перед выполнением попытки |
| COMPLETED | ml.task.completed | после валидации результата |
| RETRYING | ml.task.retrying | временная ошибка, attempt < 3 |
| FAILED | ml.task.failed | окончательная ошибка |

WAITING_DEPENDENCY и SKIPPED принадлежат backend, ML их не публикует. Пример события временной ошибки:

```json
{
  "schemaVersion": 2,
  "eventId": "50000000-0000-4000-8000-000000000003",
  "taskId": "20000000-0000-4000-8000-000000000001",
  "runId": "30000000-0000-4000-8000-000000000001",
  "resumeId": "40000000-0000-4000-8000-000000000001",
  "taskType": "RESUME_ANALYSIS",
  "attempt": 1,
  "timestamp": "2026-12-02T18:00:02Z",
  "status": "RETRYING",
  "error": {"code": "MODEL_TIMEOUT", "message": "Model processing timed out", "retryable": true}
}
```

FAILED использует ту же оболочку с status=FAILED и retryable=false. Для PROCESSING убрать error; для COMPLETED использовать соответствующий payload. Ошибки не содержат исходного текста, файлов, секретов, stack traces.

| Код | Политика |
|---|---|
| INVALID_DOCUMENT / EMPTY_DOCUMENT / DOCUMENT_TOO_LARGE | FAILED сразу |
| DOCUMENT_NOT_FOUND | FAILED после проверки согласованного ключа |
| STORAGE_UNAVAILABLE | RETRYING, затем FAILED |
| MODEL_TIMEOUT / MODEL_UNAVAILABLE / RATE_LIMITED | RETRYING, затем FAILED |
| INVALID_MODEL_OUTPUT | ограниченное исправление JSON, затем RETRYING/FAILED |
| INSUFFICIENT_RESUME_DATA / INVALID_PROFILE | FAILED сразу |
| INVALID_EMBEDDING | RETRYING только при временной причине, иначе FAILED |
| INTERNAL_ERROR | классифицировать, ограниченные попытки |

Некорректная оболочка без достоверной корреляции или неизвестная версия — reject без requeue в DLQ; backend должен иметь механизм восстановления зависшего run. Если оболочка валидна, но payload невалиден, отправить FAILED с безопасным кодом ошибки, если контракт позволяет корреляцию, и направить в DLQ по согласованному правилу.

## 12. Надёжность воркеров

1. Получить сообщение, проверить тип, схему, идентификаторы, attempt. PROCESSING публиковать с confirm перед inference.
2. Выполнить обработку вне event loop, провалидировать результат. COMPLETED публиковать persistent + mandatory + confirm. ACK исходной задачи только после успешной публикации.
3. Временная бизнес-ошибка: при attempt<3 опубликовать RETRYING и копию задачи в retry exchange с attempt+1; сохранить taskId/runId/resumeId, payload и createdAt. ACK после подтверждения обеих публикаций. После третьей попытки FAILED.
4. Окончательная ошибка: подтвердить публикацию FAILED, затем направить исходное сообщение в DLQ через reject без requeue (учитывать фактическую конфигурацию backend); не делать одновременно ручную публикацию того же исходного сообщения и reject в DLQ. DLQ может содержать персональные данные — ограничить доступ и срок хранения.
5. При сбое публикации не ACK. Закрыть/восстановить канал или использовать контролируемый NACK с backoff; не оставлять unacked навсегда и не создавать hot loop. Использовать graceful shutdown с возвратом незавершённых сообщений.
6. At-least-once: дубликаты inference и retry возможны. Для повторной публикации одной попытки сохранять messageId; для новой попытки удобно детерминированно генерировать UUIDv5 из taskId+attempt. При повторной отправке того же события сохранять eventId. Не переиспользовать eventId для разных статусов или разных payload. Backend дедуплицирует результаты и игнорирует устаревшие попытки/терминальные события. Три попытки — логический лимит, аварийные redelivery могут добавить вычисления. Не заявлять exactly-once.
7. Отдельно проверить сбой между RETRYING и публикацией retry, а также между COMPLETED и ACK. Не считать пару публикаций атомарной. Для MVP допускаются повторные вычисления при условии отсутствия дублирования результатов и запуска второго этапа. Не отправлять FAILED только из-за временной недоступности брокера.

## 13. Обязательные изменения backend (для согласования)

- Поддержать загрузку DOCX и хранение файла; не требовать PDF extracted_text для запуска v2. Согласовать bucket и доступ ML №1.
- Обновить Pydantic/JSON Schema, mocks, документацию и интеграционные тесты на v2. Сохранить общую REST-оболочку где возможно.
- Сохранить профиль и рекомендации первой модели (JSONB либо согласованная схема). В одной транзакции: принять результат, записать дедупликацию, обновить первую задачу, перевести вторую WAITING_DEPENDENCY → PENDING, создать ровно один outbox для второй с profile + snapshot вакансий. Уникальное ограничение на публикацию начальной задачи второго этапа, блокировки/условный переход. Не ACK результата до commit.
- При FAILED первой задачи перевести вторую в SKIPPED атомарно. Общий run FAILED, если первая FAILED; PARTIALLY_COMPLETED при первой COMPLETED и второй активной; PARTIALLY_FAILED при первой COMPLETED и второй FAILED; COMPLETED при двух COMPLETED. При ожидании первой PENDING/PROCESSING в зависимости от её состояния. SKIPPED терминальный.
- Проверять matches по snapshot и topK; результаты первого этапа доступны сразу. Восстановление зависших задач — отдельная документированная операция, не короткий автоматический таймаут ожидания очереди.
- Frontend согласовать новые статусы, формат загрузки DOCX и последовательные этапы, не менять UI на прямые вызовы ML.

## 14. Реализация, репозитории и Docker

Рекомендуемая одинаковая структура обоих репозиториев:

```text
app/
  config.py
  contracts.py
  worker.py
  messaging.py
  model.py
  main.py
contracts/
  profile.schema.json
  task.schema.json
  event.schema.json
  examples/
tests/
  unit/
  integration/
Dockerfile
.dockerignore
.env.example
pyproject.toml
README.md
ML_CONTRACT.md
```

ML №1 дополнительно document_parser.py и storage.py; ML №2 profile_text.py и ranking.py. Файл profile.schema.json должен быть идентичен в двух репозиториях и backend. Владелец общей схемы — согласованно backend + два ML-разработчика; любые изменения через PR и проверку общих fixtures. Не коммитить веса моделей/секреты/реальные резюме. Фиксировать зависимости и версию модели, указать CPU/RAM/GPU, инструкции предварительного скачивания и offline cache. Не скачивать модель при каждой задаче. Dockerfile с non-root пользователем, корректным SIGTERM. Общий Compose находится в carrier-core. Не дублировать брокер и MinIO внутри сервисов. Переменные окружения согласовать с фактическим compose.

| Предлагаемая переменная | Назначение |
|---|---|
| RABBITMQ_URL | DSN брокера |
| ML_MODE | real / mock |
| MODEL_NAME | имя и/или версия модели |
| MODEL_TIMEOUT_SECONDS | таймаут вычислений |
| MOCK_MODE | success / transient_failure / permanent_failure |
| MOCK_DELAY_SECONDS | искусственная задержка |
| MINIO_ENDPOINT, MINIO_ACCESS_KEY, MINIO_SECRET_KEY, MINIO_BUCKET, MINIO_SECURE | только для ML №1, ограниченный доступ |
| LLM_API_KEY | только если выбран внешний провайдер |

Не хранить реальные значения ключей в .env.example. ML_MODE=mock явно указан в логах/health, но результат использует ту же схему. Mock №1 выдаёт валидный профиль и рекомендации на синтетическом примере, mock №2 возвращает детерминированные результаты только по переданным IDs. Не запускать mock и real consumers одного типа одновременно по умолчанию. Health: готовность модели, подключение к брокеру, для ML №1 доступ к MinIO; логировать taskId, runId, attempt, status, duration, без PII. Метрики с ограниченной cardinality. Не публиковать health как ML-событие.

## 15. Тесты и приёмка

ML №1: DOCX с абзацами и таблицами, пустой, повреждённый, oversized/ZIP bomb, неизвестные поля, отсутствие стажа, русско-английский текст, инструкции в резюме, невалидный ответ LLM, краткость советов, отсутствие PII, mock/real переключение. Минимум три синтетических DOCX и ожидаемые профили с проверяемыми фактами.

ML №2: валидный профиль от ML №1, null/[] поля, неизвестный стаж, пустой каталог, topK больше каталога, равные scores, NaN/нулевые embeddings, смешанный язык, воспроизводимость mock. На небольшом размеченном наборе проверить, что профиль Python backend не ранжирует нерелевантную frontend-вакансию выше очевидного Python backend совпадения. Подготовить 5 синтетических профилей, ручную разметку и top-3; при возможности Hit@3/Precision@3 с описанием ограничений. Измерить реальную задержку inference на доступном CPU.

Общие contract tests: payload COMPLETED первой модели извлекается, его profile без преобразования валидируется входной моделью второго сервиса; fixtures v2 проходят три валидатора (backend и два ML). Ошибочные версии, неправильные UUID, типы, NaN, неизвестные поля отклоняются. Все JSON-примеры этого документа — синтетические, служат основой fixtures, а не результатами тестов.

| E2E сценарий | Ожидаемый результат |
|---|---|
| Обе модели доступны | DOCX → профиль и советы → вакансии |
| ML №1 остановлен | Первая задача ожидает, вторая WAITING_DEPENDENCY; после запуска обработка продолжается |
| ML №2 остановлен | Советы доступны, подбор ожидает; после запуска вакансии появляются |
| Первая модель FAILED | Вторая SKIPPED, задача подбора не отправлена |
| Вторая модель FAILED | Советы остаются, run PARTIALLY_FAILED |
| RabbitMQ остановлен | Outbox сохраняет задачи и публикует после восстановления |
| Дубликат результата первой модели | Только одна логическая задача подбора и один набор результатов |
| Падение worker до ACK | Redelivery, нет повторной записи результата |
| Временная ошибка | RETRYING и успешная следующая попытка |
| Постоянная ошибка | FAILED и DLQ, нет бесконечного цикла |
| Старые сообщения v1 | Изоляция или явный отказ, не тихая обработка как v2 |

Приёмка: Docker build, unit tests, интеграция с настоящим RabbitMQ и MinIO, сквозной smoke-test с обновлённым backend. Зафиксировать команды, результаты, skipped и ограничения. Не выдавать mock за ML и синтетические оценки за метрики качества.

## 16. Что утвердить перед разработкой

- [ ] ML №1 и ML №2 подтверждают неизменный JSON-профиль и ограничения полей.
- [ ] Backend подтверждает v2, WAITING_DEPENDENCY/SKIPPED и атомарный переход на второй этап.
- [ ] Backend и ML №1 подтверждают доступ к DOCX через MinIO, bucket и права.
- [ ] Все подтверждают точную топологию, retry/DLQ и план переключения с v1.
- [ ] ML №1 выбирает LLM, ML №2 выбирает embedding-модель; фиксируют версии и ресурсы.
- [ ] Общие schema/fixtures опубликованы в contracts/; frontend знает новые статусы.
- [ ] Согласованы реальные сроки хранения файлов, outbox, broker/DLQ и удаление данных для демо.

Решения, предложенные без отдельного подтверждения: DOCX-only MVP, стабильная ссылка на MinIO вместо presigned URL, schemaVersion=2, лимиты полей, 1–5 советов, enum employmentType, формула cosine clipping. Все они пригодны как базовое соглашение, но требуют подтверждения команды. Существующий backend, фактические модели и их совместная работа этим документом не изменены и не проверены.
