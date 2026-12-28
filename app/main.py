"""FastAPI-Anwendung."""
from __future__ import annotations

import contextlib
import hashlib
import threading
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import (routes_admin, routes_ai, routes_audit, routes_auth, routes_backup, routes_categories, routes_doc_types,
               routes_docs, routes_filters, routes_home, routes_mail, routes_virus)
from .backup import cleanup as cleanup_backups
from .config import Settings, load_settings
from .context import AppContext
from .limits import BODY, OWN_BODY
from .sessions import COOKIE

STATIC = Path(__file__).parent / "static"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}

CSP = (
    "default-src 'self'; img-src 'self' blob: data:; style-src 'self'; script-src 'self'; "
    "object-src 'none'; frame-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)


def create_app(settings: Settings | None = None, start_scheduler: bool = True) -> FastAPI:
    settings = settings or load_settings()
    app = FastAPI(title="SlipSnap", version=settings.version, docs_url=None, redoc_url=None, openapi_url=None,
                  max_body_size=BODY)
    cleanup_backups(settings)  # vor dem Öffnen der Datenbank: das gelingt auf einer vollen Platte nicht
    app.state.ctx = AppContext.create(settings)
    if start_scheduler:
        app.state.ctx.start()
        # verbesserte Felderkennung auf bestehende „für alle“-Dokumente anwenden (private beim Anmelden)
        threading.Thread(target=app.state.ctx.ocr.refresh_shared, name="refresh", daemon=True).start()

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        # Ohne die Eingabe: FastAPI schickt sonst zu jedem Fehler die ganze Anfrage zurück und hält dabei den Server an
        return JSONResponse({"detail": [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()[:10]]},
                            status_code=422)

    @app.middleware("http")
    async def security(request: Request, call_next):
        # Schutz vor Cross-Site-Anfragen: schreibende API-Aufrufe nur von der eigenen Origin
        if request.method in UNSAFE and request.url.path.startswith("/api/") and request.url.path != "/api/inbox":
            if request.headers.get("origin") != settings.origin:
                return JSONResponse({"detail": "Ungültige Herkunft der Anfrage"}, status_code=403)
        session = app.state.ctx.sessions.get(request.cookies.get(COOKIE)) if request.url.path.startswith("/api/") else None
        async with session.gate if session else contextlib.nullcontext():
            response = await call_next(request)  # bis die Antwort beginnt, nicht bis der Browser sie gelesen hat
        response.headers.setdefault("Content-Security-Policy", CSP)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.url.path.startswith("/api/") and "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        # App-Dateien immer beim Server nachfragen (ETag), damit Handys nach einem Update
        # nicht die alte Version aus dem Browser-Cache weiterverwenden
        if request.url.path.startswith("/static/") and "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.include_router(routes_auth.router)
    app.include_router(routes_admin.router)
    app.include_router(routes_categories.router)
    app.include_router(routes_doc_types.router)
    app.include_router(routes_docs.inbox_router)
    app.include_router(routes_docs.router)
    app.include_router(routes_backup.router)
    app.include_router(routes_mail.router)
    app.include_router(routes_ai.router)
    app.include_router(routes_virus.router)
    app.include_router(routes_audit.router)
    app.include_router(routes_filters.router)
    app.include_router(routes_home.router)

    @app.get("/healthz", include_in_schema=False)
    async def healthz():  # ohne Thread: antwortet auch, wenn alle belegt sind
        return {"ok": True, "version": settings.version}

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        return FileResponse(STATIC / "sw.js", media_type="text/javascript",
                            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

    @app.post("/share", include_in_schema=False, max_body_size=OWN_BODY)  # liest den Inhalt nicht
    def share_fallback():
        # Normalerweise fängt der Service Worker das ab; ohne ihn einfach zum Erfassen
        return RedirectResponse("/#/erfassen", status_code=303)

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # index.html mit Versions-Kennung an den App-Dateien: jede neue Version hat eine neue URL
    shell = ("styles.css", "widgets.css", "en.js", "widgets.js", "start.js", "app.js")
    build = hashlib.sha256(b"".join((STATIC / f).read_bytes() for f in shell)).hexdigest()[:12]
    index_html = (STATIC / "index.html").read_text(encoding="utf-8")
    for f in shell:
        index_html = index_html.replace(f'/static/{f}"', f'/static/{f}?v={build}"')

    @app.get("/", include_in_schema=False)
    def index():
        return HTMLResponse(index_html, headers={"Cache-Control": "no-cache"})

    return app
