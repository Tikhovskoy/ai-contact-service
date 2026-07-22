import json
from typing import Any, cast

import anyio
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from contact_service.config import AppEnvironment, Settings
from contact_service.main import create_app


class Payload(BaseModel):
    value: str


def build_test_app(*, max_body_bytes: int = 1024) -> FastAPI:
    app = create_app(
        Settings(
            app_environment=AppEnvironment.TEST,
            cors_origins=("https://allowed.example",),
            trusted_hosts=("testserver",),
            max_request_body_bytes=max_body_bytes,
            _env_file=None,
        )
    )

    @app.post("/test/echo")
    async def echo(payload: Payload) -> Payload:
        return payload

    @app.get("/test/failure")
    async def failure() -> None:
        raise RuntimeError("private failure detail")

    return app


@pytest.mark.asyncio
async def test_liveness_has_request_id_and_access_event(
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = build_test_app()
    transport = ASGITransport(app=app)
    supplied_request_id = "request_12345678"

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(
            "/api/health/live", headers={"X-Request-ID": supplied_request_id}
        )

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["X-Request-ID"] == supplied_request_id
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]
    record = cast(Any, next(event for event in events if event["event"] == "request_completed"))
    assert record["request_id"] == supplied_request_id
    assert record["route"] == "/api/health/live"
    assert "body" not in record
    file_events = await anyio.Path("logs/app.jsonl").read_text(encoding="utf-8")
    assert supplied_request_id in file_events


@pytest.mark.asyncio
async def test_cors_allows_only_configured_origin_and_logs_preflight(
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = build_test_app()
    transport = ASGITransport(app=app)
    request_id = "preflight_123456"
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        allowed = await client.options(
            "/test/echo",
            headers={
                "Origin": "https://allowed.example",
                "Access-Control-Request-Method": "POST",
                "X-Request-ID": request_id,
            },
        )
        denied = await client.get("/api/health/live", headers={"Origin": "https://denied.example"})

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "https://allowed.example"
    assert allowed.headers["X-Request-ID"] == request_id
    assert "access-control-allow-origin" not in denied.headers
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]
    preflight = cast(
        Any,
        next(
            event
            for event in events
            if event["event"] == "request_completed" and event["method"] == "OPTIONS"
        ),
    )
    assert preflight["request_id"] == request_id
    assert preflight["status_code"] == 200


@pytest.mark.asyncio
async def test_malformed_json_returns_public_problem() -> None:
    app = build_test_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/test/echo",
            content=b'{"value":',
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "malformed_json"
    assert response.json()["request_id"] == response.headers["X-Request-ID"]


@pytest.mark.asyncio
async def test_oversized_body_is_rejected_before_parsing() -> None:
    app = build_test_app(max_body_bytes=1024)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/test/echo",
            content=b"x" * 1025,
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == 413
    assert response.json()["code"] == "request_too_large"


@pytest.mark.asyncio
async def test_cors_wraps_early_and_error_responses() -> None:
    app = build_test_app(max_body_bytes=1024)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    origin = "https://allowed.example"
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        oversized = await client.post(
            "/test/echo",
            content=b"x" * 1025,
            headers={"Content-Type": "application/json", "Origin": origin},
        )
        invalid = await client.post(
            "/test/echo",
            json={},
            headers={"Origin": origin},
        )
        unsupported = await client.post(
            "/api/contact",
            content=(
                '{"name":"Анна Иванова","phone":"+79991234567",'
                '"email":"anna@example.com","comment":"Нужна оценка API."}'
            ),
            headers={"Content-Type": "text/plain", "Origin": origin},
        )
        failed = await client.get("/test/failure", headers={"Origin": origin})

    assert oversized.status_code == 413
    assert invalid.status_code == 422
    assert unsupported.status_code == 415
    assert failed.status_code == 500
    for response in (oversized, invalid, unsupported, failed):
        assert response.headers["access-control-allow-origin"] == origin


@pytest.mark.asyncio
async def test_unexpected_exception_does_not_leak_details() -> None:
    app = build_test_app()
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/test/failure")

    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert "private failure detail" not in response.text


@pytest.mark.asyncio
async def test_untrusted_host_is_rejected() -> None:
    app = build_test_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://malicious.example") as client:
        response = await client.get("/api/health/live")

    assert response.status_code == 400
