# Материалы для презентации проекта

## GitHub description

Production-minded FastAPI contact service with AI classification, transactional outbox,
idempotency, retry/lease/fencing, and a network-free public sandbox.

## Topics

`fastapi`, `python`, `asyncio`, `sqlalchemy`, `postgresql`, `redis`, `transactional-outbox`,
`idempotency`, `clean-architecture`, `docker`, `openapi`, `pytest`, `ai`

## Короткое описание для профильного README

**AI Contact Service** — законченный FastAPI backend формы обратной связи. Показывает
transactional outbox, две независимые доставки, идемпотентность, retry/lease/fencing, безопасный
AI fallback и network-free sandbox, который запускается одной Compose-командой без API-ключей.

## Видео 45–90 секунд

1. 0–8 сек: открыть форму, приблизить sandbox banner и synthetic fields.
2. 8–20 сек: отправить обращение; показать request ID и состояние demo worker.
3. 20–35 сек: показать simulated AI category/urgency/summary/tags и две simulated deliveries.
4. 35–48 сек: открыть Swagger, POST и status schemas.
5. 48–62 сек: открыть GitHub Actions jobs — quality, container smoke, gitleaks.
6. 62–80 сек: README flow diagram и файлы `application/domain/infrastructure`.
7. Финал: команда запуска и фраза «никаких внешних ключей и настоящих писем».

## Экраны для GIF/screenshots

- sandbox banner + заполненная synthetic form;
- processing state с request ID;
- accepted state с AI analysis и simulated delivery;
- Swagger POST/status schemas;
- зелёный CI run с container smoke;
- README architecture/request flow;
- terminal `PASS` отчёт smoke-test.

Использовать только реальные экраны выполненного local/remote run. Не добавлять фиктивный deploy
URL, provider dashboard или поддельные CI/screenshot evidence.
