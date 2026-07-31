"""Операционные HTTP-маршруты и маршруты обращений."""

import hashlib
import hmac
import json
import re
from typing import Annotated, cast

from fastapi import APIRouter, Header, Path, Request
from fastapi.responses import JSONResponse

from contact_service.application.get_contact_status import GetContactStatus
from contact_service.application.submit_contact import SubmitContact, SubmitContactCommand
from contact_service.config import AppEnvironment, Settings
from contact_service.domain.models import (
    AIAnalysis,
    Contact,
    DeliveryStatus,
    EmailKind,
)
from contact_service.domain.ports import RateLimiter
from contact_service.infrastructure.metrics import Metrics
from contact_service.presentation.problems import problem_response
from contact_service.presentation.schemas import (
    ContactRequest,
    ContactResponse,
    ContactResponseData,
    Problem,
    PublicAIStatus,
    PublicDeliveryStatus,
    PublicProcessingStatus,
)

router = APIRouter(prefix="/api")


def _public_ai(analysis: AIAnalysis | None, *, simulated: bool) -> PublicAIStatus:
    if analysis is None:
        return PublicAIStatus(status="pending", simulated=simulated)
    return PublicAIStatus(
        status=analysis.status.value,
        simulated=simulated,
        category=analysis.category.value if analysis.category else None,
        urgency=analysis.urgency.value if analysis.urgency else None,
        sentiment=analysis.sentiment.value if analysis.sentiment else None,
        summary=analysis.summary,
        tags=analysis.tags,
    )


def _delivery_state(
    owner: DeliveryStatus | None,
    user: DeliveryStatus | None,
    *,
    simulated: bool,
) -> tuple[PublicProcessingStatus, PublicDeliveryStatus, str]:
    statuses = (owner, user)
    pending_jobs = sum(
        status not in {DeliveryStatus.SENT, DeliveryStatus.FAILED} for status in statuses
    )
    if statuses == (DeliveryStatus.SENT, DeliveryStatus.SENT):
        public_status = PublicProcessingStatus.ACCEPTED
        delivery_status = "simulated" if simulated else "sent"
        message = (
            "Обращение принято. AI-анализ и обе доставки симулированы."
            if simulated
            else "Обращение принято. Подтверждение отправлено на email."
        )
    elif DeliveryStatus.RETRY_REQUIRED in statuses or None in statuses:
        public_status = PublicProcessingStatus.PROCESSING
        delivery_status = "queued" if statuses == (None, None) else "retry_scheduled"
        message = (
            "Обращение принято. Simulated delivery обрабатывается demo worker."
            if simulated
            else "Обращение принято. Повторная доставка запланирована."
        )
    else:
        public_status = PublicProcessingStatus.PARTIAL
        delivery_status = "failed"
        message = (
            "Обращение сохранено, но simulated delivery завершилась ошибкой."
            if simulated
            else "Обращение сохранено, но отправить подтверждение не удалось."
        )
    return (
        public_status,
        PublicDeliveryStatus(
            status=delivery_status,
            simulated=simulated,
            owner=(
                "simulated"
                if simulated and owner is DeliveryStatus.SENT
                else owner.value
                if owner
                else "pending"
            ),
            user=(
                "simulated"
                if simulated and user is DeliveryStatus.SENT
                else user.value
                if user
                else "pending"
            ),
            pending_jobs=pending_jobs,
        ),
        message,
    )


def _contact_data(contact: Contact, settings: Settings) -> ContactResponseData:
    simulated = settings.app_environment is AppEnvironment.DEMO
    owner = contact.deliveries.get(EmailKind.OWNER)
    user = contact.deliveries.get(EmailKind.USER)
    status, delivery, message = _delivery_state(
        owner.status if owner else None,
        user.status if user else None,
        simulated=simulated,
    )
    return ContactResponseData(
        id=contact.id,
        status=status,
        message=message,
        mode="demo" if simulated else "live",
        ai=_public_ai(contact.analysis, simulated=simulated),
        delivery=delivery,
        created_at=contact.created_at,
        expires_at=contact.expires_at if simulated else None,
    )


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


@router.get(
    "/contact/{contact_id}/status",
    operation_id="get_contact_status",
    tags=["contacts"],
    response_model=ContactResponse,
    responses={
        404: {"model": Problem, "description": "Обращение не найдено или удалено по TTL"},
        503: {"model": Problem, "description": "Критическая зависимость недоступна"},
    },
)
async def get_contact_status(
    request: Request,
    contact_id: Annotated[
        str,
        Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9-]+$"),
    ],
) -> JSONResponse:
    query = cast(GetContactStatus, request.app.state.contact_status)
    contact = await query.execute(contact_id)
    if contact is None:
        return problem_response(
            status=404,
            code="contact_not_found",
            title="Обращение не найдено",
            detail="Проверьте идентификатор или срок хранения demo-записи.",
            request_id=request.state.request_id,
        )
    settings = cast(Settings, request.app.state.settings)
    response = ContactResponse(
        data=_contact_data(contact, settings),
        request_id=request.state.request_id,
    )
    return JSONResponse(response.model_dump(mode="json"))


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
    retry_scheduled = DeliveryStatus.RETRY_REQUIRED in delivery_statuses
    permanently_failed = DeliveryStatus.FAILED in delivery_statuses and not (
        retry_scheduled or None in delivery_statuses
    )
    if retry_scheduled:
        await metrics.increment("delivery_retry_total")
    if permanently_failed:
        await metrics.increment("delivery_failed_total")
    simulated = settings.app_environment is AppEnvironment.DEMO
    public_status, public_delivery, message = _delivery_state(
        result.owner_delivery_status,
        result.user_delivery_status,
        simulated=simulated,
    )
    response_status = 202 if public_status is PublicProcessingStatus.PROCESSING else 201
    response = ContactResponse(
        data=ContactResponseData(
            id=result.contact_id,
            status=public_status,
            message=message,
            mode="demo" if simulated else "live",
            ai=_public_ai(result.analysis, simulated=simulated),
            delivery=public_delivery,
            created_at=result.created_at,
        ),
        request_id=request.state.request_id,
    )
    return JSONResponse(
        response.model_dump(mode="json"),
        status_code=response_status,
    )
