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
    app = FastAPI(title="Eyeball Previews", docs_url=None, redoc_url=None)

    @app.exception_handler(NotFound)
    async def _not_found(_: Request, exc: NotFound):
        return PlainTextResponse(str(exc), status_code=404)

    def _render(task_id: int, version: int | None) -> HTMLResponse:
        conn = store.connect(db)
        try:
            preview = store.get_preview(conn, task_id, version)
        finally:
            conn.close()
        return HTMLResponse(
            preview["html"],
            headers={
                "Content-Security-Policy": csp,
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @app.get("/p/{task_id}", response_class=HTMLResponse)
    def latest(task_id: int):
        return _render(task_id, None)

    @app.get("/p/{task_id}/{version}", response_class=HTMLResponse)
    def at_version(task_id: int, version: int):
        return _render(task_id, version)

    return app
