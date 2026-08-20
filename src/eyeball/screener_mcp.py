"""The screener's report surface. One tool, one batch, ceiling = screened.

Deliberately a separate module from mcp_server.py: that file's test asserts
the verdict path is never named there, and this one gets the same test. The
tool here is scoped to a single batch id at process start — a screener
session cannot report tasks outside the batch a human clicked together.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from fastmcp import FastMCP

from . import config, store


def batch_dir(eyeball_dir: Path, batch_id: int) -> Path:
    """Where the screener's browser writes screenshots for this batch."""
    return Path(eyeball_dir) / "screenings" / f"batch-{batch_id}"


def collect_screenshots(eyeball_dir: Path, batch_id: int, screening: dict) -> dict:
    """Move referenced screenshots into the screening's evidence directory.

    Only plain files directly inside the batch output dir are accepted —
    `Path(name).name` strips any traversal, and a name that is not sitting
    in the batch dir is dropped (screenshot -> None) rather than failing
    the report: the text finding is still evidence worth keeping.
    """
    source_dir = batch_dir(eyeball_dir, batch_id)
    dest_dir = (Path(eyeball_dir) / "screenings"
                / str(screening["task_id"]) / str(screening["id"]))
    cleaned = []
    for finding in screening["findings"]:
        shot = finding.get("screenshot")
        if shot is not None:
            name = Path(shot).name
            source = source_dir / name
            if name and source.is_file():
                dest_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(dest_dir / name))
                shot = name
            else:
                shot = None
        cleaned.append({"text": finding["text"], "screenshot": shot})
    if cleaned != screening["findings"]:
        conn = store.connect(config.db_path(Path(eyeball_dir)))
        try:
            # store._writing is private, but this is the one sanctioned
            # cross-module use: rewriting findings after screenshots move
            # is a store-shaped write, not something screener_mcp should
            # duplicate its own transaction helper for.
            with store._writing(conn):
                conn.execute(
                    "UPDATE screenings SET findings = ? WHERE id = ?",
                    (json.dumps(cleaned), screening["id"]),
                )
        finally:
            conn.close()
    return {**screening, "findings": cleaned}


def report_screening(
    start: Path,
    batch_id: int,
    *,
    task_id: int,
    verdict: str,
    summary: str,
    findings: list[dict] | None = None,
    preview_version: int | None = None,
    url: str | None = None,
) -> dict:
    eyeball_dir = config.require_dir(Path(start))
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        screening = store.record_screening(
            conn,
            batch_id=batch_id,
            task_id=task_id,
            verdict=verdict,
            summary=summary,
            findings=findings,
            preview_version=preview_version,
            url=url,
        )
    finally:
        conn.close()
    applied = screening.pop("applied")
    screening = collect_screenshots(eyeball_dir, batch_id, screening)
    screening["applied"] = applied
    return screening


# Terminal service states the poll can stop on without waiting out the clock.
_SETTLED_STATES = ("up", "exited")


def ensure_service(
    name: str,
    dashboard_port: int,
    *,
    client=None,
    poll_seconds: float = 2.0,
    timeout: float = 120.0,
) -> dict:
    """Start a declared service through the dashboard and wait for its probe.

    This goes through the serve process's own /api/services route — the
    exact machinery behind the human's Start button — rather than spawning
    a second Supervisor in this process, so there is exactly one owner of
    service state. The installed skill forbids *coding agents* from
    reaching these routes because their clicks would be recorded as
    eyeball's without a human behind them; here the human's dispatch click
    is the click, and "started by eyeball" is the plain truth. Start only:
    eyeball never reverses something it was not told how to reverse.

    Returns the service's last-seen row (plus `timed_out` when the clock
    ran out) instead of raising: whatever happened, the screener turns it
    into an honest report.
    """
    import httpx

    base = f"http://127.0.0.1:{dashboard_port}"
    headers = {"X-Eyeball-Dashboard": "1"}
    own_client = client is None
    if own_client:
        client = httpx.Client()
    try:
        response = client.post(
            f"{base}/api/services/{name}/start", headers=headers, timeout=10,
        )
        if response.status_code not in (200, 202):
            detail = response.json().get("detail", response.text)
            return {"name": name, "state": "unknown", "error": str(detail)}
        deadline = time.monotonic() + timeout
        row = {"name": name, "state": "starting"}
        while True:
            body = client.get(f"{base}/api/services", timeout=10).json()
            for service in body.get("services", []):
                if service.get("name") == name:
                    row = service
            if row.get("state") in _SETTLED_STATES:
                return row
            if time.monotonic() >= deadline:
                return {**row, "timed_out": True}
            time.sleep(poll_seconds)
    finally:
        if own_client:
            client.close()


def build_server(
    start: Path, batch_id: int, dashboard_port: int | None = None
) -> FastMCP:
    start = Path(start)
    mcp = FastMCP("eyeball-screener")

    @mcp.tool(name="report_screening")
    def report_screening_tool(
        task_id: int,
        verdict: str,
        summary: str,
        findings: list[dict] | None = None,
        preview_version: int | None = None,
        url: str | None = None,
    ) -> dict:
        """Report the result of screening one task from this batch.

        verdict: looks_right | looks_wrong | could_not_check
        summary: one paragraph, your own words, written for the human
        findings: [{"text": ..., "screenshot": "<filename you saved>"}]
                  — screenshot filenames are the ones the browser's
                  screenshot tool reported saving
        preview_version: the version you were shown, for a hosted preview
        url: the URL you actually loaded

        Report EVERY task in the batch, even one you could not check —
        could_not_check with the reason beats silence.
        """
        return report_screening(
            start, batch_id,
            task_id=task_id, verdict=verdict, summary=summary,
            findings=findings, preview_version=preview_version, url=url,
        )

    @mcp.tool(name="ensure_service")
    def ensure_service_tool(name: str) -> dict:
        """Bring a declared service up before checking a task that needs it.

        Runs the repo's declared start sequence — the same thing the
        human's Start button does; their dispatch click authorized it —
        and waits until the service answers its probe (state "up"),
        dies ("exited"), or the wait times out. Never stops anything.
        """
        if dashboard_port is None:
            return {"name": name, "state": "unknown",
                    "error": "no dashboard port configured for this batch"}
        return ensure_service(name, dashboard_port)

    return mcp


# The name Task 3's tests import.
build_screener_server = build_server
