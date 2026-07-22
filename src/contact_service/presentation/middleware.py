"""Middleware безопасности и корреляции HTTP-запросов."""

import logging
import re
import time
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from contact_service.presentation.errors import unexpected_problem
from contact_service.presentation.problems import problem_response

LOGGER = logging.getLogger("contact_service.access")
REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,128}$")


def request_id_from_scope(scope: Scope) -> str:
    """Получить request ID, заданный ``RequestContextMiddleware``."""
    state = scope.get("state", {})
    request_id = state.get("request_id")
    return request_id if isinstance(request_id, str) else "unavailable"


class RequestContextMiddleware:
    """Коррелировать и логировать каждый HTTP-запрос без чтения его тела."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        supplied_id = Headers(scope=scope).get("x-request-id", "")
        request_id = supplied_id if REQUEST_ID_PATTERN.fullmatch(supplied_id) else uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.perf_counter()
        status_code = 500

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            route = scope.get("route")
            route_path = getattr(route, "path", "<unmatched>")
            LOGGER.info(
                "request_completed",
                extra={
                    "request_id": request_id,
                    "method": scope["method"],
                    "route": route_path,
                    "status_code": status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                },
            )


class BodyLimitMiddleware:
    """Отклонять объявленные и потоковые тела запросов сверх лимита."""

    def __init__(self, app: ASGIApp, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        if scope["method"] == "POST" and scope["path"] == "/api/contact":
            content_type = headers.get("content-type", "").split(";", 1)[0].lower()
            if content_type != "application/json":
                response = problem_response(
                    status=415,
                    code="unsupported_media_type",
                    title="Неподдерживаемый тип данных",
                    detail="Content-Type должен быть application/json.",
                    request_id=request_id_from_scope(scope),
                )
                await response(scope, _empty_receive, send)
                return

        content_length = headers.get("content-length")
        if content_length is not None:
            try:
                declared_size = int(content_length)
            except ValueError:
                declared_size = self.max_body_bytes + 1
            if declared_size > self.max_body_bytes:
                await self._send_too_large(scope, send)
                return

        consumed = 0
        exhausted = False

        async def limited_receive() -> Message:
            nonlocal consumed, exhausted
            if exhausted:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                consumed += len(message.get("body", b""))
                if consumed > self.max_body_bytes:
                    exhausted = True
                    raise RequestBodyTooLarge
            return message

        try:
            await self.app(scope, limited_receive, send)
        except RequestBodyTooLarge:
            await self._send_too_large(scope, send)

    async def _send_too_large(self, scope: Scope, send: Send) -> None:
        response = problem_response(
            status=413,
            code="request_too_large",
            title="Слишком большое тело запроса",
            detail="Тело запроса превышает установленный лимит.",
            request_id=request_id_from_scope(scope),
        )
        await response(scope, _empty_receive, send)


class UnexpectedErrorMiddleware:
    """Преобразовывать неожиданные ошибки внутри CORS-обёртки без утечки деталей."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        response_started = False

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, tracked_send)
        except Exception:
            if response_started:
                raise
            request_id = request_id_from_scope(scope)
            response = unexpected_problem(request_id)
            await response(scope, _empty_receive, send)


class RequestBodyTooLarge(Exception):
    """Внутренний сигнал о превышении размера потокового тела."""


async def _empty_receive() -> Message:
    return {"type": "http.request", "body": b"", "more_body": False}
