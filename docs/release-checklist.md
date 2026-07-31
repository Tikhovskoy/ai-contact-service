# Release checklist v1.0.0

## Source и качество

- [ ] working tree чистый, автор коммитов `Tikhovskoy`;
- [ ] Ruff format/check, mypy и pytest проходят;
- [ ] branch coverage не ниже 80%;
- [ ] PostgreSQL integration tests не пропущены в CI;
- [ ] Alembic upgrade/check проходит на пустой БД;
- [ ] OpenAPI export не меняет Git;
- [ ] pip-audit OSV и gitleaks проходят.

## Containers и demo

- [ ] image собирается и запускается non-root;
- [ ] migration service завершается успешно;
- [ ] API и worker healthy, PostgreSQL volume persistent;
- [ ] demo Compose запускается без ключей;
- [ ] smoke проверяет AI, две deliveries, outbox и idempotency;
- [ ] container logs не содержат synthetic email/phone/comment или secrets;
- [ ] stack корректно завершается.

## Документация и публикация

- [ ] README/OpenAPI/Postman соответствуют реализации;
- [ ] backup/rollback и production variables проверены;
- [ ] changelog и release notes финализированы;
- [ ] screenshot/video созданы из реального локального или публичного запуска;
- [ ] выбран hosting и выполнен отдельный remote smoke, если публикуется URL;
- [ ] владелец отдельно подтвердил push, tag и GitHub Release.

Команды публикации, tag, push и GitHub Release намеренно не выполняются автоматически.
