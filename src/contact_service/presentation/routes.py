"""Операционные HTTP-маршруты и маршруты обращений."""

import hashlib
import hmac
import json
import re
from typing import Annotated, cast

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

from contact_service.application.submit_contact import SubmitContact, SubmitContactCommand
from contact_service.config import Settings
from contact_service.domain.models import ContactStatus, DeliveryStatus
from contact_service.domain.ports import RateLimiter
from contact_service.infrastructure.metrics import Metrics
from contact_service.presentation.problems import problem_response
from contact_service.presentation.schemas import (
    ContactRequest,
    ContactResponse,
    ContactResponseData,
    Problem,
    PublicDependencyStatus,
    PublicProcessingStatus,
)

router = APIRouter(prefix="/api")


@router.get("/health/live", operation_id="get_liveness", tags=["health"])
async def get_liveness() -> dict[str, str]:
    """Подтвердить работоспособность процесса и event loop."""
    return {"status": "ok"}


@router.get("/health/ready", operation_id="get_readiness", tags=["health"])
async def get_readiness(request: Request) -> JSONResponse:
    ready, dependencies = await request.app.state.health_checker.check()
    return JSONResponse(
        {"status": "ok" if ready else "unavailable", "dependencies": dependencies},
        status_code=200 if ready else 503,
    )


@router.get("/metrics", operation_id="get_metrics", tags=["operations"])
async def get_metrics(
    request: Request, authorization: Annotated[str | None, Header()] = None
) -> JSONResponse:
    settings = cast(Settings, request.app.state.settings)
    expected = settings.metrics_token.get_secret_value() if settings.metrics_token else None
    if not settings.metrics_enabled:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    if expected is None or not hmac.compare_digest(authorization or "", f"Bearer {expected}"):
        return problem_response(
            status=401,
            code="unauthorized",
            title="Требуется авторизация",
            detail="Необходим корректный bearer-токен.",
            request_id=request.state.request_id,
        )
    metrics = cast(Metrics, request.app.state.metrics)
    return JSONResponse(await metrics.snapshot())


@router.post(
    "/contact",
    operation_id="submit_contact",
    tags=["contacts"],
    status_code=201,
    response_model=ContactResponse,
    responses={
        202: {"model": ContactResponse, "description": "Принято с запланированной доставкой"},
        400: {"model": Problem, "description": "Некорректный JSON"},
        409: {"model": Problem, "description": "Конфликт идемпотентности"},
        413: {"model": Problem, "description": "Слишком большое тело запроса"},
        415: {"model": Problem, "description": "Неподдерживаемый тип данных"},
        422: {"model": Problem, "description": "Ошибка валидации"},
        429: {"model": Problem, "description": "Превышен rate limit"},
        500: {"model": Problem, "description": "Непредвиденная ошибка сервера"},
        503: {"model": Problem, "description": "Критическая зависимость недоступна"},
    },
)
async def submit_contact(
    payload: ContactRequest,
    request: Request,
    idempotency_key: Annotated[
        str | None,
        Header(alias="Idempotency-Key", min_length=16, max_length=128),
    ] = None,
) -> JSONResponse:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
    if content_type != "application/json":
        return problem_response(
            status=415,
            code="unsupported_media_type",
            title="Неподдерживаемый тип данных",
            detail="Content-Type должен быть application/json.",
            request_id=request.state.request_id,
        )
    if idempotency_key and not re.fullmatch(r"[A-Za-z0-9_.:-]+", idempotency_key):
        return problem_response(
            status=422,
            code="invalid_idempotency_key",
            title="Ошибка валидации",
            detail="Idempotency-Key содержит недопустимые символы.",
            request_id=request.state.request_id,
        )

    settings = cast(Settings, request.app.state.settings)
    hmac_key = (
        settings.hmac_secret.get_secret_value().encode()
        if settings.hmac_secret
        else b"local-development-only-key"
    )
    canonical = json.dumps(payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    fingerprint = hmac.new(hmac_key, canonical.encode(), hashlib.sha256).hexdigest()
    key_hash = (
        hmac.new(hmac_key, idempotency_key.encode(), hashlib.sha256).hexdigest()
        if idempotency_key
        else None
    )
    client_host = request.client.host if request.client else "unknown"
    if settings.trust_proxy_headers and client_host in settings.trusted_proxy_ips:
        forwarded = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
        if forwarded:
            client_host = forwarded
    limiter_key = hmac.new(
        hmac_key,
        f"{client_host}\0{str(payload.email).lower()}".encode(),
        hashlib.sha256,
    ).hexdigest()
    limiter = cast(RateLimiter, request.app.state.rate_limiter)
    await limiter.check(limiter_key)
    use_case = cast(SubmitContact, request.app.state.submit_contact)
    result = await use_case.execute(
        SubmitContactCommand(
            name=payload.name,
            phone=payload.phone,
            email=str(payload.email),
            comment=payload.comment,
            request_fingerprint=fingerprint,
            idempotency_key_hash=key_hash,
        )
    )
    metrics = cast(Metrics, request.app.state.metrics)
    await metrics.increment("contacts_total")
    if result.analysis_status and result.analysis_status.value == "unavailable":
        await metrics.increment("ai_fallback_total")
    delivery_statuses = (result.owner_delivery_status, result.user_delivery_status)
    fully_processed = result.status is ContactStatus.ACCEPTED
    retry_scheduled = (
        DeliveryStatus.RETRY_REQUIRED in delivery_statuses or None in delivery_statuses
    )
    permanently_failed = DeliveryStatus.FAILED in delivery_statuses and not retry_scheduled
    if retry_scheduled:
        await metrics.increment("delivery_retry_total")
    if permanently_failed:
        await metrics.increment("delivery_failed_total")
    if fully_processed:
        public_status = PublicProcessingStatus.ACCEPTED
        public_delivery = "sent"
        message = "Обращение принято. Подтверждение отправлено на email."
        response_status = 201
    elif retry_scheduled:
        public_status = PublicProcessingStatus.PROCESSING
        public_delivery = "retry_scheduled"
        message = "Обращение принято. Повторная доставка запланирована."
        response_status = 202
    else:
        public_status = PublicProcessingStatus.PARTIAL
        public_delivery = "failed"
        message = "Обращение сохранено, но отправить подтверждение не удалось."
        response_status = 201
    response = ContactResponse(
        data=ContactResponseData(
            id=result.contact_id,
            status=public_status,
            message=message,
            ai=PublicDependencyStatus(
                status=result.analysis_status.value if result.analysis_status else "pending"
            ),
            delivery=PublicDependencyStatus(status=public_delivery),
            created_at=result.created_at,
        ),
        request_id=request.state.request_id,
    )
    return JSONResponse(
        response.model_dump(mode="json"),
        status_code=response_status,
    )
