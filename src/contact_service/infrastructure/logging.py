"""JSON-логирование без PII в ротируемый файл и stdout."""

import json
import logging
import sys
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

SAFE_FIELDS = (
    "request_id",
    "contact_id",
    "method",
    "route",
    "status_code",
    "duration_ms",
    "dependency",
    "attempt",
    "error_code",
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname.lower(),
            "event": record.getMessage(),
        }
        for field in SAFE_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def configure_logging(log_file: Path, max_bytes: int, backup_count: int) -> None:
    """Идемпотентно настроить только логгеры сервиса с заменой handlers."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    formatter = JsonFormatter()
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setFormatter(formatter)
    for name in ("contact_service.access", "contact_service.errors", "contact_service.events"):
        logger = logging.getLogger(name)
        for handler in logger.handlers:
            handler.close()
        logger.handlers = [file_handler, stdout_handler]
        logger.setLevel(logging.INFO)
        logger.propagate = False
