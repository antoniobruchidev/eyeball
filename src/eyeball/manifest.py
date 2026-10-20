"""One-line file summaries from a repo's FILETREE.md, and whether each is stale.

FILETREE.md entries carry the first 8 hex chars of the file's git blob hash; an entry
is stale when the file's current blob hash no longer starts with them.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from eyeball import gitctx

_LINE = re.compile(
    r"^- `(?P<name>[^`]+)` — (?P<summary>.*) <!--hash:(?P<hash>[0-9a-f]{8})-->$"
)
_ROOT = "(root)/"


def parse(text: str) -> dict[str, tuple[str, str]]:
    """Path -> (summary, hash8). Malformed lines are skipped; a repeated path keeps the last."""
    out: dict[str, tuple[str, str]] = {}
    prefix = ""
    for line in text.splitlines():
        if line.startswith("## "):
            heading = line[3:].strip()
            prefix = "" if heading == _ROOT else heading
            continue
        m = _LINE.match(line)
        if m:
            out[prefix + m["name"]] = (m["summary"], m["hash"])
    return out


def _git(cwd: Path, *args: str, stdin: bytes | None = None) -> bytes | None:
    try:
        result = subprocess.run(
            ["git", *args], cwd=str(cwd), capture_output=True, input=stdin,
            timeout=gitctx.TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def current_hashes(checkout: Path) -> dict[str, str]:
    """Full blob sha per tracked path, reflecting uncommitted edits in the working tree."""
    hashes: dict[str, str] = {}
    staged = _git(checkout, "ls-files", "-s", "-z")
    for entry in (staged or b"").split(b"\0"):
        meta, _, raw = entry.partition(b"\t")
        parts = meta.split()
        if raw and len(parts) == 3:
            hashes[os.fsdecode(raw)] = parts[1].decode()

    changed = _git(checkout, "diff", "--name-only", "-z")
    paths = []
    for raw in (changed or b"").split(b"\0"):
        rel = os.fsdecode(raw)
        full = checkout / rel
        # hash-object reads one path per line; skip anything it cannot take safely.
        if rel in hashes and "\n" not in rel and full.is_file() and not full.is_symlink():
            paths.append(rel)
    if paths:
        out = _git(
            checkout, "hash-object", "--stdin-paths",
            stdin=("\n".join(paths) + "\n").encode("utf-8", "surrogateescape"),
        )
        shas = out.decode().split() if out else []
        if len(shas) == len(paths):
            hashes.update(zip(paths, shas))
    return hashes


def summaries(checkout: Path) -> dict[str, dict] | None:
    """Path -> {"summary", "stale"} for tracked paths; None without a readable FILETREE.md."""
    try:
        text = (checkout / "FILETREE.md").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    current = current_hashes(checkout)
    return {
        rel: {"summary": summary, "stale": current[rel][:8] != hash8}
        for rel, (summary, hash8) in parse(text).items()
        if rel in current
    }
