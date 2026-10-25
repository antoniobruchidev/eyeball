"""Render the SessionStart digest. Never raises for callers that catch nothing."""

from __future__ import annotations

from . import store
from .store import Connection

MAX_LINES = 10


def render(conn: Connection) -> str:
    tasks = store.list_tasks(conn)  # failed, then pending, then screened
    if not tasks:
        return ""

    c = store.counts(conn)
    headline = (
        f"Eyeball: {c['failed']} FAILED awaiting fix, "
        f"{c['pending']} pending review."
    )
    if c["screened"]:
        headline = headline[:-1] + f", {c['screened']} pre-screened by Claude."
    lines = [headline]
    for task in tasks[:MAX_LINES]:
        line = f"  #{task['id']} {task['path']}  \"{task['title']}\""
        if task["status"] == store.FAILED and task["note"]:
            first_note_line = task["note"].splitlines()[0]
            line += f" — \"{first_note_line}\""
        lines.append(line)

    remaining = len(tasks) - MAX_LINES
    if remaining > 0:
        lines.append(f"  …and {remaining} more")
    return "\n".join(lines)
