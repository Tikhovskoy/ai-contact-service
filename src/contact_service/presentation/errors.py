"""Централизованное преобразование исключений в публичные ошибки."""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import Response

from contact_service.domain.models import (
    IdempotencyConflict,
    PersistenceUnavailable,
    RateLimitExceeded,
    RateLimitUnavailable,
)
from contact_service.presentation.problems import problem_response

LOGGER = logging.getLogger("contact_service.errors")


def _request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", "unavailable")
    return value if isinstance(value, str) else "unavailable"


def unexpected_problem(request_id: str) -> Response:
    """Залогировать безопасную диагностику и построить единый ответ 500."""
    LOGGER.exception(
        "unexpected_request_error",
        extra={"request_id": request_id, "error_code": "internal_error"},
    )
    return problem_response(
        status=500,
        code="internal_error",
        title="Внутренняя ошибка сервера",
        detail="Произошла непредвиденная ошибка.",
        request_id=request_id,
    )


def install_exception_handlers(app: FastAPI) -> None:
    """Установить единую публичную границу преобразования исключений."""

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError) -> Response:
        malformed_json = any(error["type"] == "json_invalid" for error in exc.errors())
        if malformed_json:
            return problem_response(
                status=400,
                code="malformed_json",
                title="Некорректный JSON",
                detail="Тело запроса не является корректным JSON.",
                request_id=_request_id(request),
            )

        errors: list[dict[str, Any]] = []
        for error in exc.errors():
            location = error.get("loc", ())
            field = ".".join(str(item) for item in location if item != "body")
            errors.append(
                {
                    "field": field or "body",
                    "code": str(error["type"]),
                    "message": str(error["msg"]),
                }
            )
        return problem_response(
            status=422,
            code="validation_error",
            title="Ошибка валидации",
            detail="Проверьте поля запроса.",
            request_id=_request_id(request),
            errors=errors,
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(request: Request, exc: HTTPException) -> Response:
        return problem_response(
            status=exc.status_code,
            code="http_error",
            title="Ошибка HTTP",
            detail="Не удалось обработать запрос.",
            request_id=_request_id(request),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> Response:
        return unexpected_problem(_request_id(request))

    @app.exception_handler(IdempotencyConflict)
    async def handle_idempotency_conflict(request: Request, exc: IdempotencyConflict) -> Response:
        return problem_response(
            status=409,
            code="idempotency_conflict",
            title="Конфликт идемпотентности",
            detail="Ключ идемпотентности уже использован для другого запроса.",
            request_id=_request_id(request),
        )

    @app.exception_handler(PersistenceUnavailable)
    async def handle_persistence_unavailable(
        request: Request, exc: PersistenceUnavailable
    ) -> Response:
        return problem_response(
            status=503,
            code="persistence_unavailable",
            title="Сервис недоступен",
            detail="Сейчас невозможно безопасно принять обращение.",
            request_id=_request_id(request),
        )

    @app.exception_handler(RateLimitExceeded)
    async def handle_rate_limit(request: Request, exc: RateLimitExceeded) -> Response:
        response = problem_response(
            status=429,
            code="rate_limit_exceeded",
            title="Слишком много запросов",
            detail="Повторите попытку позже.",
            request_id=_request_id(request),
        )
        response.headers["Retry-After"] = str(exc.retry_after_seconds)
        return response

    @app.exception_handler(RateLimitUnavailable)
    async def handle_rate_limit_unavailable(
        request: Request, exc: RateLimitUnavailable
    ) -> Response:
        return problem_response(
            status=503,
            code="rate_limit_unavailable",
            title="Сервис недоступен",
            detail="Сейчас невозможно безопасно принять запрос.",
            request_id=_request_id(request),
        )
