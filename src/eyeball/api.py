from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import config, store
from .errors import NotFound, PermissionDenied, TransitionError, ValidationError


class VerdictBody(BaseModel):
    verdict: str
    note: str | None = None


class ArchiveBody(BaseModel):
    reason: str


class ConfigBody(BaseModel):
    base_url: str | None = None
    port: int | None = None


def create_app(eyeball_dir: Path) -> FastAPI:
    eyeball_dir = Path(eyeball_dir)
    db = config.db_path(eyeball_dir)
    app = FastAPI(title="Eyeball Tracker")

    def with_conn():
        return store.connect(db)

    @app.exception_handler(NotFound)
    async def _not_found(_: Request, exc: NotFound):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(ValidationError)
    async def _invalid(_: Request, exc: ValidationError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(TransitionError)
    async def _transition(_: Request, exc: TransitionError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(PermissionDenied)
    async def _denied(_: Request, exc: PermissionDenied):
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.get("/api/tasks")
    def list_tasks(
        status: str | None = None,
        feature: str | None = None,
        path_prefix: str | None = None,
        file_prefix: str | None = None,
    ):
        conn = with_conn()
        try:
            return {
                "tasks": store.list_tasks(
                    conn,
                    status=status.split(",") if status else None,
                    feature=feature,
                    path_prefix=path_prefix,
                    file_prefix=file_prefix,
                ),
                "counts": store.counts(conn),
            }
        finally:
            conn.close()

    @app.post("/api/tasks/{task_id}/verdict")
    def set_verdict(task_id: int, body: VerdictBody):
        conn = with_conn()
        try:
            # The dashboard is the only human-facing surface in the system.
            return store.set_verdict(
                conn, task_id, body.verdict, body.note, actor=store.HUMAN
            )
        finally:
            conn.close()

    @app.post("/api/tasks/{task_id}/archive")
    def archive(task_id: int, body: ArchiveBody):
        conn = with_conn()
        try:
            return store.archive_task(conn, task_id, body.reason)
        finally:
            conn.close()

    @app.get("/api/config")
    def get_config():
        return config.load(eyeball_dir)

    @app.put("/api/config")
    def put_config(body: ConfigBody):
        values = {k: v for k, v in body.model_dump().items() if v is not None}
        return config.save(eyeball_dir, values)

    _mount_static(app)
    return app


def _mount_static(app: FastAPI) -> None:
    """Serve the built dashboard if it exists. Absent during backend-only dev."""
    from fastapi.staticfiles import StaticFiles

    static_dir = Path(__file__).parent / "static"
    if (static_dir / "index.html").exists():
        app.mount(
            "/", StaticFiles(directory=str(static_dir), html=True), name="dashboard"
        )
