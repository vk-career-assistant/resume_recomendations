# Интеграция Resume AI с CareerAI

Проверено по локальным репозиториям 3 декабря 2026 года: `resume_recomendations` в ветке `feat/resume-ai-v2`, `carrier-core` на `de3ebe4`, `vacancy_parser` на `main`. [ML_CONTRACT.md](../ML_CONTRACT.md) описывает **целевой v2**; [contracts/](../contracts/) содержит схемы и вымышленные примеры, сгенерированные из моделей этого сервиса. Текущий `carrier-core` реализует **v1**. Ниже явно разделены текущий код и требуемые изменения.

## Кто с кем взаимодействует

```mermaid
sequenceDiagram
    participant UI as Frontend
    participant API as carrier-core REST
    participant S3 as MinIO
    participant MQ as RabbitMQ
    participant RA as resume_recomendations
    participant GC as GigaChat API
    participant VM as Vacancy matching
    UI->>API: POST /api/v1/resumes, DOCX (целевой v2)
    API->>S3: Сохранить DOCX
    UI->>API: POST /api/v1/resumes/{resumeId}/analyze
    API->>MQ: RESUME_ANALYSIS v2, payload.document
    MQ->>RA: resume.analysis.tasks
    RA->>MQ: PROCESSING
    RA->>S3: GET object по bucket/objectKey
    RA->>RA: Проверить DOCX, извлечь текст, очистить контакты
    RA->>GC: OAuth, затем chat/completions
    GC-->>RA: JSON profile + recommendations
    RA->>MQ: COMPLETED, payload.profile + recommendations
    MQ->>API: ml.results
    API->>API: Сохранить результат и создать outbox второго этапа
    UI->>API: GET /api/v1/runs/{runId}/analysis
    API->>MQ: VACANCY_MATCHING v2, profile + vacancies + topK
    MQ->>VM: vacancy.matching.tasks
    VM->>MQ: COMPLETED, matches
    MQ->>API: ml.results
    UI->>API: GET /api/v1/runs/{runId}/matches
```

Frontend обращается только к REST backend. Наш сервис не имеет HTTP endpoint для загрузки, не вызывает frontend, сервис подбора или БД backend. Межсервисный транспорт — RabbitMQ; MinIO хранит исходный DOCX. Локальный `python resume.py input.docx output.json` использует тот же разбор и модель без RabbitMQ/MinIO.

## 1. REST API backend ↔ frontend

Это **имеющиеся пути v1** из `carrier-core/docs/api.md`. При миграции backend на v2 их можно сохранить, но формат загрузки и результатов нужно обновить и согласовать с frontend.

| Действие | Метод и путь | Сейчас в backend | Требуется для v2 |
|---|---|---|---|
| Загрузить резюме | `POST /api/v1/resumes`, multipart `file` | Только текстовый PDF, ответ `201` с `id`, `fileName`, `fileSize`, `createdAt` | Принимать DOCX до 10 МиБ, хранить исходный файл в MinIO; согласовать MIME и ошибки |
| Начать обработку | `POST /api/v1/resumes/{resumeId}/analyze` | `202`, создаёт две задачи и два outbox одновременно | `202`, создать Resume AI; задачу matching оставить `WAITING_DEPENDENCY` до профиля |
| Смотреть запуск | `GET /api/v1/runs/{runId}` | Статус запуска и обеих задач | Отразить ожидание второго этапа и терминальный `SKIPPED` при провале первого |
| Смотреть задачу | `GET /api/v1/tasks/{taskId}` | Статус, attempt, error | Сохранить путь, уточнить новые состояния |
| Получить советы | `GET /api/v1/runs/{runId}/analysis` | `result.recommendations` после COMPLETED | Сохранить рекомендации; профиль может остаться внутренним полем backend |
| Получить вакансии | `GET /api/v1/runs/{runId}/matches` | `result.matches` после COMPLETED | Показывать результаты второго этапа, запускать его только после профиля |

UI опрашивает `GET /api/v1/runs/{runId}` каждые 2–3 секунды, затем запрашивает доступный результат. Сейчас `carrier-frontend` в локальной копии пуст; его реальная интеграция не проверена. На v2 рекомендации должны появляться раньше вакансий и оставаться доступными, даже если matching завершился ошибкой.

## 2. Backend → Resume AI: задача RabbitMQ v2

Backend публикует persistent JSON в exchange `careerai.tasks`, routing key `resume.analysis.requested`; worker читает queue `resume.analysis.tasks` с manual ACK и prefetch 1. Полный пример: [task.schema.json](../contracts/task.schema.json) и раздел 5 [ML_CONTRACT.md](../ML_CONTRACT.md).

```json
{
  "schemaVersion": 2,
  "messageId": "10000000-0000-4000-8000-000000000001",
  "taskId": "20000000-0000-4000-8000-000000000001",
  "runId": "30000000-0000-4000-8000-000000000001",
  "resumeId": "40000000-0000-4000-8000-000000000001",
  "taskType": "RESUME_ANALYSIS",
  "attempt": 1,
  "createdAt": "2026-12-03T10:00:00Z",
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

`messageId`, `taskId`, `runId`, `resumeId` — UUID; `createdAt` — UTC; `attempt` — 1..3. `bucket` должен совпадать с `MINIO_BUCKET`, `sizeBytes` — с фактическим размером объекта (1..10 МиБ), MIME — строго DOCX. Worker отвергает некорректный envelope в DLQ без события; при валидном envelope и плохой ссылке публикует `FAILED` с `INVALID_DOCUMENT`. Credentials MinIO передаются через окружение, не в сообщении. Объект должен оставаться доступен до конца всех попыток и возможных redelivery.

## 3. Resume AI → GigaChat API

После проверки ZIP/OOXML worker извлекает абзацы и таблицы по порядку, удаляет распознаваемые контактные строки, email, URL и российские телефоны. Имена и другие персональные сведения могут сохраниться. Затем один логический вызов GigaChat получает одновременно `profile` и `recommendations`:

1. `POST https://ngw.devices.sberbank.ru:9443/api/v2/oauth`: заголовки `Authorization: Basic <GIGACHAT_CREDENTIALS>`, `RqUID: <UUID>`; form body `scope=GIGACHAT_API_PERS` по умолчанию. Токен кешируется в worker примерно 25 минут.
2. `POST https://api.giga.chat/v1/chat/completions`: Bearer token, `model=GigaChat-3-Ultra` по умолчанию, system prompt плюс схема `Analysis`, отдельное user-сообщение с текстом DOCX, `max_tokens=4096`, `stream=false`.
3. Ответ проверяется Pydantic. При корректно завершённом, но невалидном JSON допускается **один** repair-запрос; обрезанный ответ сразу отклоняется. Общий бюджет попытки — 90 секунд. `GIGACHAT_STRUCTURED_OUTPUT=true` включает `response_format: json_schema`; по умолчанию он выключен, поскольку поддержка для личного scope не подтверждена реальным тестом.

Текст резюме не передаётся сервису подбора. API key, текст и полный ответ модели не пишутся в логи. Проверка TLS включена; для дополнительного CA есть `GIGACHAT_CA_BUNDLE_FILE`. Правила в промпте не гарантируют фактическую точность рекомендаций: на реальном тесте GigaChat один раз советовал убрать допустимые пересечения опыта вопреки запрету. Нужна оценка качества на синтетических и разрешённых к обработке примерах.

Если worker запускается в Docker, доверенный сертификат GigaChat должен быть доступен **внутри контейнера**: системное доверие Windows в образ `python:3.12-slim` не переносится. При использовании дополнительного CA смонтируйте PEM-файл read-only и задайте `GIGACHAT_CA_BUNDLE_FILE` с путём внутри контейнера. TLS-проверку не отключайте; до приёмки проверьте OAuth и chat/completions именно из контейнера.

## 4. Resume AI → backend: события RabbitMQ v2

Worker публикует persistent UTF-8 JSON в `careerai.events` с `mandatory=true`, publisher confirms и ключом `ml.task.<status lowercase>`. Backend читает `ml.results`. Полный пример: [resume-analysis-completed.json](../contracts/examples/resume-analysis-completed.json); схема: [event.schema.json](../contracts/event.schema.json).

| Событие | Routing key | Поля сверх envelope | Действие worker |
|---|---|---|---|
| `PROCESSING` | `ml.task.processing` | Нет `payload` и `error` | Перед чтением MinIO и моделью |
| `COMPLETED` | `ml.task.completed` | `payload: {profile, recommendations}` | После проверки JSON; ACK исходной задачи после confirm |
| `RETRYING` | `ml.task.retrying` | `error: {code, message, retryable: true}` | Временная ошибка при attempt < 3, затем новая задача в `careerai.retry` |
| `FAILED` | `ml.task.failed` | `error: {code, message, retryable: false}` | Постоянная ошибка или исчерпание попыток; reject без requeue в DLQ |

В каждом событии неизменны `taskId`, `runId`, `resumeId`, `taskType`, `attempt`; есть `schemaVersion: 2`, UUID `eventId`, UTC `timestamp`, `status`. `eventId` детерминирован для `(taskId, attempt, status)`, чтобы backend дедуплицировал повторную доставку. Если модель при redelivery вернёт иной `COMPLETED.payload`, первый принятый backend результат должен остаться окончательным; это режим at-least-once, не exactly-once. Если broker не подтвердил публикацию, исходная задача не ACKается. При сбое между `RETRYING` и публикацией retry возможна повторная публикация события; backend обязан дедуплицировать.

Ошибки этого сервиса: `INVALID_DOCUMENT`, `DOCUMENT_NOT_FOUND`, `DOCUMENT_TOO_LARGE`, `EMPTY_DOCUMENT`, `STORAGE_UNAVAILABLE`, `MODEL_UNAVAILABLE`, `MODEL_TIMEOUT`, `RATE_LIMITED`, `INVALID_MODEL_OUTPUT`, `INSUFFICIENT_RESUME_DATA`. Временные ошибки идут в retry максимум до attempt 3. Текст `error.message` — диагностический; backend должен показывать пользователю безопасное сообщение по `code`, а не слепо выводить текст ML-сервиса.

## 5. Backend → Vacancy matching: передача профиля

Наш сервис публикует **весь** `COMPLETED.payload`, но сервису подбора backend передаёт **только** `payload.profile` без переименования восьми полей. `recommendations` остаются для UI. Целевой запрос `VACANCY_MATCHING` v2 содержит другой `taskId`, те же `runId`/`resumeId`, `payload.profile`, `payload.vacancies` (snapshot каталога) и `payload.topK`. Пример и ограничения — разделы 6, 9–10 [ML_CONTRACT.md](../ML_CONTRACT.md). Ни один ML-сервис не вызывает другой напрямую.

Backend должен сохранить результат первого этапа и создать outbox задачи второго **в одной транзакции**, чтобы повторный `COMPLETED` не запустил matching дважды. При окончательном `FAILED` первого этапа matching становится `SKIPPED`. Профиль не содержит контакты; неизвестные скаляры — `null`, списки — `[]`. Например, `experienceYears: null` нельзя превращать в нулевой стаж.

Репозиторий `vacancy_parser` в текущей локальной копии содержит только README-заглушку. Работающий matching worker, его контрактные тесты и обработка `VACANCY_MATCHING` пока не подтверждены.

## 6. RabbitMQ и MinIO: согласуемые параметры

| Ресурс | Имя/параметр | Владелец |
|---|---|---|
| Задачи первой модели | `careerai.tasks` → `resume.analysis.requested` → `resume.analysis.tasks` | backend объявляет топологию |
| События ML | `careerai.events` → `ml.task.*` → `ml.results` | backend объявляет и читает |
| Повтор | `careerai.retry` → `resume.analysis.retry` → одноимённая queue, TTL 5000 мс, DLX обратно в task queue | backend объявляет |
| Окончательный отказ | `careerai.dlx` → `resume.analysis.dead` → `resume.analysis.dlq` | backend объявляет |
| Исходный документ | MinIO bucket `resumes`, объект по `objectKey` | backend пишет, Resume AI читает |

При запуске вне Docker Compose нужно задать адреса, достижимые **из процесса worker**. В `carrier-core/compose.yaml` сервисы используют `rabbitmq:5672`, `minio:9000`, demo пользователя RabbitMQ `careerai`; с Windows host MinIO доступен на `localhost:9010`, RabbitMQ на `localhost:5672`. Значения `.env.example` — шаблон, их надо заменить на параметры текущего окружения. Не помещайте реальные секреты в Git.

Перед запуском v2 нельзя смешивать старые сообщения v1 и новые v2 в одной очереди. Нужен согласованный cutover либо отдельные очереди; удалять реальные сообщения без решения команды нельзя.

## 7. Что требуется для интеграции

**В `carrier-core`:** принимать и хранить DOCX; публиковать `RESUME_ANALYSIS` v2 с MinIO reference вместо `payload.resumeText`; принимать v2 событие с `profile` и `recommendations`; хранить профиль; после фиксации результата атомарно создавать `VACANCY_MATCHING` v2 по профилю и snapshot вакансий; добавить `WAITING_DEPENDENCY`/`SKIPPED`, дедупликацию и тесты. Обновить REST-схемы и документацию, сохранив или согласовав пути frontend. Текущие `carrier-core/docs/ml-contract.md` и `contracts/*.schema.json` относятся к v1.

**В matching-сервисе:** реализовать потребление `VACANCY_MATCHING` v2 и публикацию `matches` из snapshot, затем прогнать контрактные и интеграционные тесты. В текущем `vacancy_parser` этого кода нет.

**В frontend:** выбрать DOCX при загрузке, показывать ожидание второго этапа, советы по завершении первого, результаты вакансий по завершении второго; фактического frontend-кода в локальном репозитории сейчас нет.

**Совместная приёмка:** запустить инфраструктуру, загрузить синтетический DOCX через REST; проверить в RabbitMQ `PROCESSING → COMPLETED`, что backend сохранил оба поля, matching получил **ровно тот же** `profile`, а UI/REST показывает советы и вакансии. Затем проверить 429/timeout GigaChat, `RETRYING → COMPLETED`, окончательный `FAILED → DLQ`, redelivery `COMPLETED` до ACK и отсутствие второго matching-outbox. Отдельно проверить неверный DOCX, недоступный MinIO, остановку worker и backend, восстановление после перезапуска. До этих прогонов утверждение «полная интеграция готова» преждевременно.

Сейчас наш сервис проверен unit/contract тестами, локальным DOCX → GigaChat → JSON на предоставленном резюме и сборкой Docker. Сквозной тест с настоящими RabbitMQ/MinIO и обновлённым backend ещё не выполнен.
