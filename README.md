# Сервис обратной связи

[![quality](https://github.com/Tikhovskoy/ai-contact-service/actions/workflows/quality.yml/badge.svg)](https://github.com/Tikhovskoy/ai-contact-service/actions/workflows/quality.yml)

Асинхронный FastAPI backend для формы обратной связи лендинга. Сервис проверяет и сохраняет
обращение до вызова best-effort AI-анализа. Две независимые email-доставки проходят через
transactional outbox: задачи создаются в той же транзакции, что и состояние обращения, а API
и отдельный worker безопасно продолжают незавершённую обработку.

![Форма обратной связи](docs/images/contact-form.png)

## Проверить за 2 минуты

```powershell
docker compose up --build --wait
Start-Process http://localhost:8000/
Start-Process http://localhost:8000/docs
docker compose down
```

По умолчанию внешние провайдеры отключены, поэтому этот сценарий безопасно проверяет frontend,
валидацию, сохранение, rate limiting, OpenAPI и graceful fallback без API-ключей. Полная
демонстрация AI и email описана в разделе «Демонстрация полного цикла».

## Стек технологий

- Python 3.12, FastAPI и Pydantic v2;
- SQLAlchemy 2, Alembic и async PostgreSQL; SQLite для простого локального запуска;
- Redis и атомарный Lua-скрипт для распределённого rate limiting;
- OpenAI-compatible API со structured output для AI-анализа;
- Resend HTTPS API для транзакционных писем;
- Jinja2 для безопасных text/HTML-шаблонов;
- Pytest, Ruff, mypy, pip-audit и gitleaks;
- Docker, Docker Compose и GitHub Actions.

FastAPI выбран из-за типизированной валидации, асинхронного I/O и OpenAPI из одного контракта.
PostgreSQL служит надёжным source of truth, а Redis хранит только краткоживущую координацию.
Resend работает по HTTPS и не требует открывать SMTP-порты. Порты и адаптеры изолируют AI, email,
БД и rate limiter от бизнес-логики и позволяют тестировать отказы без реальных провайдеров.
Модульный монолит сохраняет эти границы без операционной сложности микросервисов.

## Быстрый запуск

Требования: Python 3.12 и [uv](https://docs.astral.sh/uv/).

```powershell
Copy-Item .env.example .env
uv sync --locked --all-groups
uv run alembic upgrade head
uv run uvicorn contact_service.main:create_app --factory --host 0.0.0.0 --port 8000
```

Пользовательский интерфейс доступен по адресу `http://localhost:8000/`, Swagger — по адресу
`http://localhost:8000/docs`, readiness — по адресу `http://localhost:8000/api/health/ready`.
Форма проверяет данные в браузере, показывает фактический статус обработки и использует уникальный
idempotency key, поэтому безопасный повтор запроса не создаёт дубликат. AI и email по умолчанию
отключены: локально обращение
надёжно сохраняется, а API честно возвращает `partial` и `delivery.status=failed`, не обещая
невозможную доставку. Полный цикл с реальными провайдерами описан ниже.

Для Bash или Git Bash:

```bash
curl -i http://localhost:8000/api/contact \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: demo-request-0001" \
  -d '{"name":"Анна Иванова","phone":"+79991234567","email":"anna@example.com","comment":"Нужна оценка разработки API."}'
```

Пример ответа при успешном AI-анализе и двух доставках:

```json
{
  "data": {
    "id": "b3d9a7ce-6eb2-4e1b-97dc-c49534eb54b6",
    "status": "accepted",
    "message": "Обращение принято. Подтверждение отправлено на email.",
    "ai": {
      "status": "completed"
    },
    "delivery": {
      "status": "sent"
    },
    "created_at": "2026-07-23T08:30:00Z"
  },
  "request_id": "0fbad8f1-b49e-4ec3-9c9b-cae6e767d6ef"
}
```

Импортируемая [Postman-коллекция](docs/contact-api.postman_collection.json) и публикуемая
[OpenAPI-схема](docs/openapi.json) содержат тот же контракт.

## API

| Метод | Путь | Назначение |
|---|---|---|
| `GET` | `/` | Адаптивная пользовательская форма обратной связи |
| `POST` | `/api/contact` | Проверить, сохранить, проанализировать обращение и запустить две email-доставки |
| `GET` | `/api/health/live` | Liveness процесса и event loop |
| `GET` | `/api/health/ready` | Readiness: БД критична всегда, Redis — в production |
| `GET` | `/api/metrics` | Защищённые bearer-токеном агрегаты; endpoint выключен по умолчанию |
| `GET` | `/docs`, `/redoc`, `/openapi.json` | Интерактивная и сгенерированная документация |

Обязательные поля: Unicode-имя (2–100), телефон с нормализацией в E.164, валидный email
(до 254 символов) и комментарий (10–4 000). Лишние поля и управляющие символы запрещены.
Максимальное тело запроса — 16 КиБ. Необязательный `Idempotency-Key` содержит 16–128 безопасных
символов; повторное использование с другим payload возвращает `409`.

Статусы: `201 accepted`, когда оба письма отправлены; `202 processing` и
`delivery.status=retry_scheduled`, когда durable worker повторит доставку; `201 partial` и
`delivery.status=failed` для terminal failure без ложного обещания retry; `400` для malformed JSON;
`413` для превышения body limit; `415` для неверного Content-Type;
`422` для validation; `429` для rate limit; `503` только когда критическая зависимость не позволяет
безопасно принять обращение. Ошибки используют `application/problem+json` и корреляционный
`X-Request-ID`.

Пример ошибки валидации:

```json
{
  "type": "https://contact-service.example/problems/validation_error",
  "title": "Ошибка валидации",
  "status": 422,
  "code": "validation_error",
  "detail": "Проверьте поля запроса.",
  "request_id": "0fbad8f1-b49e-4ec3-9c9b-cae6e767d6ef",
  "errors": [
    {
      "field": "email",
      "code": "value_error",
      "message": "value is not a valid email address: An email address must have an @-sign."
    }
  ]
}
```

## Архитектура

Проект — модульный монолит с dependency inversion только на реальных внешних границах:

```text
presentation (FastAPI schemas/routes/middleware + статический web-интерфейс)
        -> application (политика SubmitContact)
        -> domain (сущности, ошибки, порты)
        <- infrastructure (SQLAlchemy, OpenAI-compatible HTTP, Resend, Redis, logging)
```

Основной поток:

```text
HTTP safety -> validation -> HMAC rate key -> SubmitContact -> DB create
  -> AI adapter/fallback -> DB transaction(contact + two outbox jobs)
  -> immediate outbox attempt -> 201/202 -> JSONL access event
background worker -> just-in-time claim with lease + fencing token
  -> provider idempotency key -> sent | bounded exponential retry | terminal failure
```

База данных — source of truth. Понятия provider SDK не проникают в domain/application.

## Конфигурация

Все переменные имеют префикс `CONTACT_` и загружаются один раз в composition root.

| Переменная | Значение по умолчанию | Секрет | Назначение |
|---|---|---:|---|
| `CONTACT_APP_ENVIRONMENT` | `local` | нет | `local`, `test` или `production` |
| `CONTACT_DATABASE_URL` | async SQLite URL | возможно | Production требует `postgresql+asyncpg` |
| `CONTACT_REDIS_URL` | пусто | возможно | Обязателен в production; memory limiter — только local/test |
| `CONTACT_HMAC_SECRET` | пусто | да | Защищает хэши IP/email/idempotency; в production обязателен случайный секрет длиной не менее 32 символов |
| `CONTACT_CORS_ORIGINS` | JSON-список localhost | нет | Явный allowlist; wildcard запрещён в production |
| `CONTACT_TRUSTED_HOSTS` | JSON-список local hosts | нет | Wildcard запрещён в production |
| `CONTACT_TRUST_PROXY_HEADERS` | `false` | нет | Требует явного `CONTACT_TRUSTED_PROXY_IPS` |
| `CONTACT_AI_ENABLED` | `false` | нет | Разрешает реальный вызов AI-провайдера |
| `CONTACT_AI_API_KEY` | пусто | да | Bearer key OpenAI-compatible провайдера |
| `CONTACT_AI_BASE_URL` | OpenAI API | нет | Заменяемый совместимый endpoint |
| `CONTACT_AI_MODEL` | `gpt-4.1-mini` | нет | Имя модели провайдера |
| `CONTACT_EMAIL_ENABLED` | `false` | нет | Разрешает доставку через Resend |
| `CONTACT_EMAIL_API_KEY` | пусто | да | Bearer key Resend |
| `CONTACT_EMAIL_FROM` | sandbox sender Resend | нет | В production нужен подтверждённый отправитель |
| `CONTACT_OWNER_EMAIL` | placeholder | конфигурационные PII | Получатель owner-уведомления |
| `CONTACT_EMAIL_MAX_ATTEMPTS` | `5` | нет | Максимум попыток durable-доставки |
| `CONTACT_EMAIL_RETRY_BASE_SECONDS` | `5` | нет | Начальная задержка exponential backoff |
| `CONTACT_EMAIL_RETRY_MAX_SECONDS` | `300` | нет | Верхняя граница задержки retry |
| `CONTACT_EMAIL_DELIVERY_LEASE_SECONDS` | `30` | нет | Lease захваченной worker-задачи |
| `CONTACT_METRICS_ENABLED` | `false` | нет | Включает агрегированный endpoint |
| `CONTACT_METRICS_TOKEN` | пусто | да | Авторизация metrics endpoint |
| `CONTACT_LOG_FILE` | `logs/app.jsonl` | нет | Ротируемый JSONL с копией в stdout |

`.env` нельзя коммитить. Production-профиль запрещает debug, wildcard host/origin, неявные trusted
proxy, отсутствие HMAC/Redis и БД без `postgresql+asyncpg`.

## AI-анализ и fallback

Один структурированный вызов возвращает категорию, срочность, тональность, краткое резюме и не
более пяти тегов. Провайдеру передаётся только комментарий. System prompt объявляет комментарий
недоверенными данными, запрещает выполнять инструкции из него, не включает tools, требует strict
JSON schema и ограничивает output 300 токенами.

Timeout по умолчанию — 5 секунд, не более двух попыток. Retry разрешён только для network/timeout,
`429` и transient `5xx`. Отключение провайдера, DNS/network error, `429`, `5xx`, authentication,
markdown или schema-invalid output превращаются в `analysis.status=unavailable` и не отклоняют уже
сохранённое обращение. Внешний output валидируется и экранируется на HTML-границе.

## Email, хранение, rate limit и логи

Владелец и пользователь получают разные text+HTML письма. Owner-письмо содержит экранированные
данные и проверенный Reply-To. User-письмо не раскрывает owner address и AI metadata. Provider calls
используют стабильный idempotency key. Outbox хранит число попыток, время следующей попытки, lease,
fencing token и terminal state. Worker захватывает задачу только непосредственно перед обработкой;
устаревший владелец lease не может записать результат. Итоговый статус обращения пересчитывается
под DB-блокировкой из обеих delivery-записей. Retryable failure получает bounded exponential
backoff, permanent provider `4xx` — `failed`. Повтор HTTP-запроса с тем же ключом также возобновляет
due-этапы, не создавая второе обращение.

SQLite удобен локально, PostgreSQL обязателен для production. Схемой управляет Alembic. Redis
выполняет атомарный fixed window через Lua. Ключ limiter — HMAC(IP,email), raw identifiers не
хранятся. Forwarded headers игнорируются, пока явно не доверены и адрес клиента не входит в
`trusted_proxy_ips`.

Каждый HTTP-запрос создаёт JSONL/stdout event: timestamp, request ID, нормализованный route, status и
duration. Body, email, телефон, комментарий, authorization и API keys не являются полями логов.
Метрики содержат только агрегированные counters.

## Проверки качества

```powershell
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run pytest --cov --cov-report=term-missing
uv run alembic check
uv run python scripts/export_openapi.py
uv run pip-audit --vulnerability-service osv
```

Тесты покрывают domain transitions, application partial failures, async repository и unique
idempotency, AI/email contracts, injection/escaping, concurrent rate limit, HTTP errors,
CORS/TrustedHost/body guard, полный endpoint flow, readiness, metrics и OpenAPI. Минимальный порог
branch-aware coverage — 80%.

## Docker и локальное развёртывание

```powershell
docker compose up --build --wait
Invoke-RestMethod http://localhost:8000/api/health/ready
docker compose down
```

Multi-stage image запускается non-root пользователем и содержит locked runtime dependencies.
Одноразовый Compose-сервис `migrate` применяет Alembic до запуска API и worker, исключая гонку DDL.
Compose также предоставляет PostgreSQL и Redis с healthchecks и persistent DB volume. Профиль
`mail-debug` поднимает Mailpit для ручной проверки; production-доставка использует HTTPS-адаптер
Resend.

### Демонстрация полного цикла

Секреты не хранятся в репозитории. Скопируйте `.env.demo.example` в `.env.demo`, укажите ключи,
подтверждённого Resend-отправителя и реальный адрес владельца, затем запустите:

```powershell
Copy-Item .env.demo.example .env.demo
# заполнить .env.demo локальными значениями
$recipient = Read-Host "Реальный email получателя"
.\scripts\smoke_demo.ps1 -Recipient $recipient
```

Параметр `Recipient` обязателен и должен содержать реальный адрес; домены `example.*` отклоняются.
Скрипт применяет `compose.demo.yaml`, включает обоих провайдеров, выполняет один POST с новым
`Idempotency-Key` и ожидает в PostgreSQL состояния `ai.status=completed`, двух доставок `sent`.
Период ожидания задаётся через `-TimeoutSeconds` (60 секунд по умолчанию), поэтому polling не
расходует API rate limit. По умолчанию скрипт удаляет тестовый стек и том в
`finally`; ключ `-KeepRunning` оставляет окружение для ручной проверки двух записей в Resend.

Публичный deploy URL не заявляется без реального remote smoke. Проверенный local Compose является
воспроизводимым вариантом демонстрации. Для production потребуются PostgreSQL, Redis, API key
OpenAI-compatible провайдера, Resend key и подтверждённый sender/domain.

## Известные ограничения

Метрики хранятся в памяти и расходятся между несколькими API workers; для масштабируемого deployment
следует подключить Prometheus/OpenTelemetry или durable aggregation. Реальный demo-вызов провайдеров
требует пользовательских API keys, подтверждённого домена и доступной квоты.

## Traceability требований

| Требование | Реализация | Доказательство |
|---|---|---|
| Contact endpoint и validation | presentation schemas/routes | endpoint/schema tests, OpenAPI |
| Два отдельных письма | Resend gateway, templates, transactional outbox и worker | adapter/outbox/partial-failure tests |
| AI и graceful fallback | structured adapter + SubmitContact | adapter/application failure tests |
| Persistence/idempotency | async SQLAlchemy + unique constraint | repository/endpoint repeat tests |
| Rate limiting | Redis Lua / memory test adapter | concurrency, expiry, Redis-down и HTTP 429 tests |
| File logs/global errors/CORS | middleware, logging, handlers | HTTP tests и container log scan |
| Swagger/examples | OpenAPI + Postman/curl | OpenAPI contract test |
| Воспроизводимый запуск | uv lock, Alembic, Docker/Compose | clean build/start/migrate/smoke |

## Использование AI при разработке

Ниже приведены воспроизводимые промпты, использованные как инженерные задания. Ответы AI не
принимались автоматически: код сверялся с архитектурой, запускались Ruff, mypy, pytest, Alembic,
security-аудит и container smoke.

1. Архитектура: «Спроектируй backend формы обратной связи на FastAPI как модульный монолит.
   Presentation зависит от application, application — только от domain ports; SQLAlchemy, Redis,
   OpenAI-compatible API и Resend должны быть сменными адаптерами. Сравни прямую доставку и
   transactional outbox, учитывая падение процесса между внешним эффектом и commit».
   Принято разделение слоёв и outbox; вручную ограничено число абстракций реальными границами.
2. Безопасность: «Составь adversarial-набор для Unicode-имени, E.164, email/comment с CRLF,
   oversized body, prompt injection, HTML injection, подмены proxy headers и повторного
   Idempotency-Key. В логах не должно быть PII, body, Authorization и секретов».
   Приняты тест-кейсы; конкретные лимиты и публичные problem-коды согласованы вручную.
3. Отказы: «Определи контракт для AI timeout/429/5xx/invalid schema и двух независимых email
   доставок: retryable и permanent failure должны различаться. Предложи bounded exponential
   backoff, lease, max attempts и provider idempotency key; readiness должен учитывать критичность
   Redis в production».
   Приняты failure semantics; значения backoff/lease сделаны типизированной конфигурацией.
4. Ревью: «Проверь реализацию на ложные обещания retry, разрыв DB/provider state, CORS для ранних
   413/415/422/500, отсутствие диагностики и мусор в Git. Для каждого замечания потребуй
   воспроизводимый тест».
   По результату добавлены worker/outbox, безопасные события, CORS-регрессии и repository audit.
