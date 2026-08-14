"""Serves agent-authored HTML documents, and nothing else.

This app deliberately exposes no API routes. Everything it returns was
written by a coding agent, so it runs on its own origin with a CSP that
forbids outbound calls — an agent must not be able to reach the dashboard
API from inside a document a human opened in order to look at it.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from . import config, store
from .errors import NotFound


def build_csp(dashboard_port: int) -> str:
    """Content-Security-Policy for a preview response.

    connect-src blocks fetch/XHR/WebSocket/EventSource/sendBeacon.
    form-action blocks the submission path connect-src does NOT cover.
    frame-ancestors is built from the configured port, never hardcoded.
    """
    return "; ".join(
        (
            "default-src 'self' https: data:",
            "script-src 'unsafe-inline' 'unsafe-eval' https: data:",
            "style-src 'unsafe-inline' https: data:",
            "img-src https: data: blob:",
            "font-src https: data:",
            "connect-src 'none'",
            "form-action 'none'",
            f"frame-ancestors http://localhost:{dashboard_port} "
            f"http://127.0.0.1:{dashboard_port}",
        )
    )


def create_preview_app(eyeball_dir: Path, dashboard_port: int) -> FastAPI:
    eyeball_dir = Path(eyeball_dir)
    db = config.db_path(eyeball_dir)
    csp = build_csp(dashboard_port)
    # openapi_url=None (alongside docs_url/redoc_url=None) keeps the raw
    # schema route from existing at all — not just hidden behind a UI. A
    # machine-readable listing of everything on this origin is precisely
    # what an app with nothing worth reaching must not have.
    app = FastAPI(
        title="Eyeball Previews", docs_url=None, redoc_url=None, openapi_url=None
    )

    # Headers are stamped here, once, for every response this app returns —
    # success, 404, or anything added later — rather than being something
    # each handler has to remember to opt into. That is what let
    # /openapi.json ship unhardened before this fix: hardening was
    # per-instance, not per-class.
    @app.middleware("http")
    async def _security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = csp
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(NotFound)
    async def _not_found(_: Request, exc: NotFound):
        return PlainTextResponse(str(exc), status_code=404)

    def _render(task_id: int, version: int | None) -> HTMLResponse:
        conn = store.connect(db)
        try:
            preview = store.get_preview(conn, task_id, version)
        finally:
            conn.close()
        return HTMLResponse(preview["html"])

    @app.get("/p/{task_id}", response_class=HTMLResponse)
    def latest(task_id: int):
        return _render(task_id, None)

    @app.get("/p/{task_id}/{version}", response_class=HTMLResponse)
    def at_version(task_id: int, version: int):
        return _render(task_id, version)

    return app
