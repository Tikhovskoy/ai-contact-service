# AI Contact Service v1.0.0

Первый стабильный release portfolio-проекта на FastAPI. Сервис принимает обращение,
классифицирует его через заменяемый AI adapter и надёжно проводит owner/user delivery через
transactional outbox и отдельный worker.

## Highlights

- PostgreSQL source of truth, Redis distributed rate limit;
- idempotent HTTP и provider delivery;
- retry, lease, `SKIP LOCKED` и fencing token;
- graceful AI fallback и честные partial states;
- network-free sandbox без ключей и настоящих писем;
- PII-minimized demo storage с TTL cleanup;
- OpenAPI, tests, branch coverage, dependency/secret scans;
- multi-stage non-root image и reproducible Compose smoke.

## Быстрая проверка

```powershell
docker compose -f compose.yaml -f compose.demo.yaml up --build --wait --detach
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\smoke_demo.ps1
```

## Ограничения

Sandbox подтверждает application/outbox semantics, но не доступность OpenAI-compatible или Resend
accounts. Публичный deployment не входит в release evidence, пока владелец не выберет hosting,
создаст ресурсы и отдельно выполнит remote smoke.
