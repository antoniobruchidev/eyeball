"""Best-effort git context. Never raises — git problems must not block task creation."""

from __future__ import annotations

import subprocess
from pathlib import Path

TIMEOUT = 5.0


def _git(cwd: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    out = result.stdout.strip()
    return out or None


def repo_root(start: Path) -> Path | None:
    out = _git(Path(start), "rev-parse", "--show-toplevel")
    return Path(out) if out else None


def tracks(root: Path, name: str) -> bool:
    """Whether git has something under `name`; False also when nobody knows."""
    return _git(root, "ls-files", "--", name) is not None


def capture(start: Path) -> tuple[str | None, str | None]:
    """Return (branch, commit_sha); either may be None."""
    start = Path(start)
    if repo_root(start) is None:
        return (None, None)
    branch = _git(start, "symbolic-ref", "--short", "-q", "HEAD")
    sha = _git(start, "rev-parse", "HEAD")
    return (branch, sha)
