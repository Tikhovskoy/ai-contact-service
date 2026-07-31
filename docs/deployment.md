# Container deployment guide

## Процессы

Один image используется тремя отдельными командами:

```text
release/migrate: alembic upgrade head
api:             uvicorn contact_service.main:create_app --factory --host 0.0.0.0 --port 8000
worker:          python -m contact_service.worker
```

Migration должен успешно завершиться до старта новой версии API/worker. Одновременный запуск
Alembic несколькими replicas запрещён.

## Build и runtime

```powershell
docker build --tag ai-contact-service:1.0.0 .
docker run --rm --entrypoint id ai-contact-service:1.0.0
```

Runtime user — `app`. Image не содержит `.env`, provider keys или dev dependencies. PostgreSQL
volume/managed database — persistent; Redis может быть ephemeral, но должен быть общим для всех API
replicas.

## Production configuration

Обязательны:

```text
CONTACT_APP_ENVIRONMENT=production
CONTACT_DATABASE_URL=postgresql+asyncpg://...
CONTACT_REDIS_URL=redis://...
CONTACT_HMAC_SECRET=<random 32+ characters>
CONTACT_TRUSTED_HOSTS=["contact.example.com"]
CONTACT_CORS_ORIGINS=["https://contact.example.com"]
```

Provider variables перечислены в README. Debug и wildcard host/origin запрещены validator-ом.
Timeout AI/email ограничен 10 секундами, retry и lease также валидируются при старте.

## Reverse proxy

TLS завершается на доверенном ingress/load balancer. По умолчанию forwarded headers игнорируются
application limiter-ом. Включайте `CONTACT_TRUST_PROXY_HEADERS=true` только вместе с точным
`CONTACT_TRUSTED_PROXY_IPS`; первый `X-Forwarded-For` принимается только когда socket peer входит в
этот allowlist. Proxy должен:

- перезаписывать, а не дополнять пользовательские forwarded headers;
- передавать исходный `Host`, входящий в `CONTACT_TRUSTED_HOSTS`;
- ограничивать request body не выше application limit;
- иметь timeout больше максимального application provider timeout.

## Health и rollout

- liveness: `GET /api/health/live`;
- readiness: `GET /api/health/ready`;
- API ready только при доступной БД и production Redis;
- worker health проверяется supervisor-ом по process state; Compose проверяет PID 1 command.

Рекомендуемый rollout:

1. создать DB backup;
2. собрать immutable image tag;
3. выполнить migration job один раз;
4. запустить worker и API с новым image;
5. дождаться readiness;
6. выполнить synthetic smoke без реальных адресов;
7. только затем направить traffic.

## Backup

Минимальная политика: ежедневный encrypted PostgreSQL backup, retention согласно требованиям
владельца данных и регулярный restore drill. Пример logical backup вне application container:

```bash
pg_dump --format=custom --no-owner --file=contact-YYYYMMDD.dump "$DATABASE_URL"
pg_restore --list contact-YYYYMMDD.dump
```

Backup должен храниться отдельно от database host. Redis и application log files не являются
source of truth. Секреты и provider credentials резервируются средствами secret manager, не вместе
с dump.

## Rollback

Application rollback:

1. остановить traffic к новой версии;
2. оставить worker остановленным, если schema compatibility не доказана;
3. развернуть предыдущий immutable image;
4. проверить readiness и безопасный status query;
5. возобновить worker и traffic.

DB migration rollback выполняется только после проверки downgrade на копии backup. Для additive
`expires_at` v1.0.0 предыдущий application image игнорирует колонку, поэтому предпочтителен
application rollback без `alembic downgrade`. Если destructive migration появится позднее, release
должен применять expand/migrate/contract вместо синхронного удаления колонок.

## Incident checks

- `503 readiness`: DB/Redis connectivity и pool exhaustion;
- растущий `retry_scheduled`: provider latency/429/5xx, credentials и quota;
- истёкшие processing jobs: worker availability, clock skew, lease settings;
- stale claim events: ожидаемы при lease expiry, но рост требует проверки worker latency;
- cleanup errors: demo DB privileges и размер cleanup batch.
