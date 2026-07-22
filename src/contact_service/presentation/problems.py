"""HTTP-ответы об ошибках в стиле RFC 9457."""

from typing import Any

from starlette.responses import JSONResponse

PROBLEM_CONTENT_TYPE = "application/problem+json"


def problem_response(
    *,
    status: int,
    code: str,
    title: str,
    detail: str,
    request_id: str,
    errors: list[dict[str, Any]] | None = None,
) -> JSONResponse:
    """Создать стабильный публичный ответ без внутренних деталей."""
    content: dict[str, Any] = {
        "type": f"https://contact-service.example/problems/{code}",
        "title": title,
        "status": status,
        "code": code,
        "detail": detail,
        "request_id": request_id,
    }
    if errors is not None:
        content["errors"] = errors
    return JSONResponse(content, status_code=status, media_type=PROBLEM_CONTENT_TYPE)
