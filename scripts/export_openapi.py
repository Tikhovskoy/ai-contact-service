"""Детерминированно сгенерировать публикуемый OpenAPI-контракт."""

import json
from pathlib import Path

from contact_service.config import AppEnvironment, Settings
from contact_service.main import create_app


def main() -> None:
    app = create_app(
        Settings(
            app_environment=AppEnvironment.TEST,
            log_file=Path("logs/openapi-export.jsonl"),
            _env_file=None,
        )
    )
    destination = Path("docs/openapi.json")
    destination.write_text(
        json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
