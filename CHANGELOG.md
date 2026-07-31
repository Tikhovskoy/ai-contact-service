# Changelog

Все значимые изменения проекта документируются здесь. Формат основан на Keep a Changelog,
версионирование — Semantic Versioning.

## [Unreleased]

Пока нет изменений.

## [1.0.0] - 2026-07-31

### Added

- безопасный network-free `demo` profile с deterministic AI и simulated email adapters;
- публичный status endpoint без PII для наблюдения AI/outbox/worker flow;
- demo metadata, sandbox banner, synthetic form example и polling итогового статуса;
- TTL для demo aggregates, минимизация PII и периодическая worker cleanup;
- безсекретный Compose overlay и полный base-URL smoke-test;
- CI gate для Docker build, Compose healthchecks, smoke и generator cleanliness;
- deployment, rollback, backup, release и portfolio документация.

### Security

- demo startup запрещает реальные provider calls и provider credentials;
- production не может использовать demo adapters или failure controls;
- raw contact data не сохраняются demo repository;
- логи ограничены safe allowlist и не содержат request body, PII или authorization.

### Reliability

- сохранены transactional outbox, independent deliveries, bounded retry, lease, fencing и
  idempotency;
- demo проверяет тот же background worker flow без внешних квот и side effects.
