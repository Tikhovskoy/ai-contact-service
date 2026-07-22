# Сервис обратной связи

Асинхронный FastAPI backend для формы обратной связи лендинга. Сервис проверяет и сохраняет
обращение до вызова best-effort AI-анализа и двух независимых транзакционных email-доставок.
Отказы внешних провайдеров сохраняются как деградированные статусы и не приводят к потере
обращения.

## Быстрый запуск

Требования: Python 3.12 и [uv](https://docs.astral.sh/uv/).

```powershell
Copy-Item .env.example .env
uv sync --locked --all-groups
uv run alembic upgrade head
uv run uvicorn contact_service.main:create_app --factory --host 0.0.0.0 --port 8000
```

Swagger доступен по адресу `http://localhost:8000/docs`, readiness — по адресу
`http://localhost:8000/api/health/ready`. AI и email по умолчанию отключены: локально обращение
надёжно сохраняется, а API возвращает `202` со статусом доставки `queued`.

```bash
curl -i http://localhost:8000/api/contact \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: demo-request-0001" \
  -d '{"name":"Анна Иванова","phone":"+79991234567","email":"anna@example.com","comment":"Нужна оценка разработки API."}'
```

Импортируемая [Postman-коллекция](docs/contact-api.postman_collection.json) и публикуемая
[OpenAPI-схема](docs/openapi.json) содержат тот же контракт.

## API

| Метод | Путь | Назначение |
|---|---|---|
| `POST` | `/api/contact` | Проверить, сохранить, проанализировать обращение и запустить две email-доставки |
| `GET` | `/api/health/live` | Liveness процесса и event loop |
| `GET` | `/api/health/ready` | Readiness: БД критична, Redis отражается как degraded |
| `GET` | `/api/metrics` | Защищённые bearer-токеном агрегаты; endpoint выключен по умолчанию |
| `GET` | `/docs`, `/redoc`, `/openapi.json` | Интерактивная и сгенерированная документация |

Обязательные поля: Unicode-имя (2–100), телефон с нормализацией в E.164, валидный email
(до 254 символов) и комментарий (10–4 000). Лишние поля и управляющие символы запрещены.
Максимальное тело запроса — 16 КиБ. Необязательный `Idempotency-Key` содержит 16–128 безопасных
символов; повторное использование с другим payload возвращает `409`.

Статусы: `201`, когда оба письма отправлены; `202`, когда обращение сохранено, но доставке нужен
retry; `400` для malformed JSON; `413` для превышения body limit; `415` для неверного Content-Type;
`422` для validation; `429` для rate limit; `503` только когда критическая зависимость не позволяет
безопасно принять обращение. Ошибки используют `application/problem+json` и корреляционный
`X-Request-ID`.

## Архитектура

Проект — модульный монолит с dependency inversion только на реальных внешних границах:

```text
presentation (FastAPI schemas/routes/middleware)
        -> application (политика SubmitContact)
        -> domain (сущности, ошибки, порты)
        <- infrastructure (SQLAlchemy, OpenAI-compatible HTTP, Resend, Redis, logging)
```

Основной поток:

```text
HTTP safety -> validation -> HMAC rate key -> SubmitContact -> DB create
  -> AI adapter/fallback -> DB status -> owner email -> DB status
  -> user email -> final DB status -> 201/202 -> JSONL access event
```

База данных — source of truth. Понятия provider SDK не проникают в domain/application.
Подробности: [ADR 0001](docs/adr/0001-modular-monolith.md) и
[ADR 0002](docs/adr/0002-partial-failure-policy.md).

## Конфигурация

Все переменные имеют префикс `CONTACT_` и загружаются один раз в composition root.

| Переменная | Значение по умолчанию | Секрет | Назначение |
|---|---|---:|---|
| `CONTACT_APP_ENVIRONMENT` | `local` | нет | `local`, `test` или `production` |
| `CONTACT_DATABASE_URL` | async SQLite URL | возможно | Production требует `postgresql+asyncpg` |
| `CONTACT_REDIS_URL` | пусто | возможно | Обязателен в production; memory limiter — только local/test |
| `CONTACT_HMAC_SECRET` | пусто | да | Защищает хэши IP/email/idempotency; обязателен в production |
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
используют стабильный idempotency key. Retryable failure сохраняется как `retry_required`, permanent
provider `4xx` — как `failed`.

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

Multi-stage image запускается non-root пользователем, содержит locked runtime dependencies и
применяет Alembic migrations до `exec` Uvicorn. Compose предоставляет PostgreSQL и Redis с
healthchecks и persistent DB volume. Профиль `mail-debug` поднимает Mailpit для ручной проверки;
production-доставка использует HTTPS-адаптер Resend.

Публичный deploy URL не заявляется без реального remote smoke. Проверенный local Compose является
воспроизводимым вариантом демонстрации. Для production потребуются PostgreSQL, Redis, API key
OpenAI-compatible провайдера, Resend key и подтверждённый sender/domain.

## Известные ограничения

Статусы email retry сохраняются надёжно, но background worker/outbox пока не выполняет повторную
доставку автоматически. Это первое необязательное production-улучшение. Метрики хранятся в памяти;
для multi-worker deployment следует подключить Prometheus или durable aggregation.

## Traceability требований

| Требование | Реализация | Доказательство |
|---|---|---|
| Contact endpoint и validation | presentation schemas/routes | endpoint/schema tests, OpenAPI |
| Два отдельных письма | Resend gateway и templates | adapter/partial-failure tests |
| AI и graceful fallback | structured adapter + SubmitContact | adapter/application failure tests |
| Persistence/idempotency | async SQLAlchemy + unique constraint | repository/endpoint repeat tests |
| Rate limiting | Redis Lua / memory test adapter | concurrency, expiry, Redis-down и HTTP 429 tests |
| File logs/global errors/CORS | middleware, logging, handlers | HTTP tests и container log scan |
| Swagger/examples | OpenAPI + Postman/curl | OpenAPI contract test |
| Воспроизводимый запуск | uv lock, Alembic, Docker/Compose | clean build/start/migrate/smoke |

## Использование AI при разработке

AI применялся для декомпозиции требований, сравнения архитектурных вариантов, подготовки реализаций
и перечисления тест-кейсов. Промпты акцентировали layered boundaries, partial-failure semantics,
PII-free logging и adversarial cases. Весь принятый код проверен относительно архитектуры,
отформатирован, типизирован и протестирован; предположения, не прошедшие tests/tool checks,
исправлялись вручную.
