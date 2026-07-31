# ADR 0001: Network-free demo как отдельный deployment profile

- Статус: принято
- Дата: 2026-07-31

## Контекст

Portfolio demo должен воспроизводить AI/outbox/worker flow без ключей, квот и настоящих писем.
Отключённые production adapters показывают fallback, но не успешный сценарий. Неявный fallback на
заглушки опасен: ошибочная production-конфигурация могла бы выглядеть успешной.

## Решение

Добавлен отдельный `AppEnvironment.DEMO`. Composition root выбирает реализации существующих
`ContactAnalyzer`, `EmailGateway`, `ContactRepository` и request-side `DeliveryProcessor` ports:

- deterministic analyzer не использует сеть и не повторяет raw comment в summary;
- email gateway создаёт typed simulated receipt без рендеринга и отправки;
- repository decorator сохраняет placeholders и TTL вместо submitted PII;
- API оставляет outbox jobs отдельному worker, чтобы демонстрировать настоящий background flow.

Demo startup запрещает provider enable flags и provider keys, требует PostgreSQL, Redis и HMAC.
Production startup запрещает demo failure controls. Публичная схема получает только additive
metadata и status endpoint по opaque ID.

## Последствия

Плюсы: воспроизводимость, отсутствие внешних side effects, честный UI, одинаковая application/outbox
логика с production. Минусы: simulated success не доказывает доступность конкретного провайдера;
provider contracts проверяются mock-тестами, а live smoke остаётся отдельной ручной production
операцией.
