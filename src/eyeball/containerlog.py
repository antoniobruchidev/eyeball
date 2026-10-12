"""Logs for a service that runs in a Docker container eyeball did not start.

eyeball only holds a log file for processes it spawned. A service already
running in Docker keeps its output in Docker's own log driver, and
`docker logs` reads it without attaching to anything — the one way to see
another program's output that needs no ptrace and no shared terminal.

argv only, never a shell: the container name comes from services.json,
validated by services.CONTAINER_RE (which also refuses a leading `-`, so
the name can never be read as an option).
"""

from __future__ import annotations

import subprocess

from .supervisor import MAX_TAIL_LINES

TIMEOUT_SECONDS = 5


def tail(container: str, lines: int, run=subprocess.run) -> str:
    """The last `lines` lines Docker kept for `container`, or one line
    saying why there are none. Never raises: the log pane renders text."""
    lines = max(1, min(int(lines), MAX_TAIL_LINES))
    try:
        result = run(
            ["docker", "logs", "--tail", str(lines), container],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError:
        return "[eyeball] docker is not installed or not on PATH\n"
    except subprocess.TimeoutExpired:
        return f"[eyeball] docker logs timed out after {TIMEOUT_SECONDS}s\n"
    text = (result.stdout or b"").decode("utf-8", errors="replace")
    if result.returncode != 0:
        return f"[eyeball] docker logs failed (exit {result.returncode}): {text}"
    return text
