"""Раздача встроенного пользовательского интерфейса без смешивания с API-логикой."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

FRONTEND_ROOT = Path(__file__).with_name("web")
FRONTEND_ASSETS = FRONTEND_ROOT / "assets"
LANDING_HEADERS = {
    "Cache-Control": "no-cache",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'self'; "
        "frame-ancestors 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


def install_frontend(app: FastAPI) -> None:
    """Подключить landing page и его статические ресурсы к приложению."""
    app.mount("/assets", StaticFiles(directory=FRONTEND_ASSETS), name="frontend-assets")

    @app.get("/", include_in_schema=False)
    async def landing_page() -> FileResponse:
        return FileResponse(FRONTEND_ROOT / "index.html", headers=LANDING_HEADERS)
