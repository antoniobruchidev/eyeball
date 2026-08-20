"""The screener's report surface. One tool, one batch, ceiling = screened.

Deliberately a separate module from mcp_server.py: that file's test asserts
the verdict path is never named there, and this one gets the same test. The
tool here is scoped to a single batch id at process start — a screener
session cannot report tasks outside the batch a human clicked together.
"""

from __future__ import annotations

import json
import shutil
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


def build_server(start: Path, batch_id: int) -> FastMCP:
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

    return mcp


# The name Task 3's tests import.
build_screener_server = build_server
