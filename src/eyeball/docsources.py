"""Discovers the docs the strip lists: CLAUDE.md and project memories.

Roots come from what the human already authorized — the repo itself and
each declared service/step cwd from services.json — promoted to their git
toplevels, because a declared `apps/api` means the agent works in that
repo and CLAUDE.md lives at repo roots. Promotion is the one step that
leaves the literally-authorized directory; nothing above a toplevel is
ever read, and per root only CLAUDE.md and the memory dir's own *.md
files are.

Ids are hashes of resolved paths, recomputed from a fresh discovery pass
on every request: derived state, never stored, so a deleted doc 404s
honestly instead of serving a registry ghost.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

from . import services as services_mod

CLAUDE_MD = "CLAUDE.md"
MEMORY_INDEX = "MEMORY.md"


def slug(root: Path) -> str:
    """Claude Code's project-directory scheme: everything outside
    [A-Za-z0-9] becomes a dash (verified against a real layout —
    /media/dev/eyeball_tracker keeps its memories under
    ~/.claude/projects/-media-dev-eyeball-tracker)."""
    return "".join(
        c if c.isascii() and c.isalnum() else "-" for c in str(root)
    )


def memory_dir(root: Path, home: Path | None = None) -> Path:
    base = Path(home) if home is not None else Path.home()
    return base / ".claude" / "projects" / slug(Path(root).resolve()) / "memory"


def repo_toplevel(directory: Path) -> Path:
    """The git toplevel of a directory, or the directory itself.

    subprocess rather than walking for `.git` ourselves: worktrees and
    submodules make `.git` a file, and git already knows the answer.
    """
    directory = Path(directory).resolve()
    try:
        out = subprocess.run(
            ["git", "-C", str(directory), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return directory
    if out.returncode != 0:
        return directory
    return Path(out.stdout.strip()).resolve()


def doc_id(path: Path) -> str:
    return hashlib.sha256(str(Path(path).resolve()).encode()).hexdigest()[:16]


def _front_matter(text: str) -> dict:
    """name: and description: from a ----fenced frontmatter block.

    A few lines of splitting, not a YAML dependency: memory files write
    these two keys on their own lines, and anything fancier can fall back
    to the filename without harm.
    """
    meta: dict[str, str] = {}
    if not text.startswith("---"):
        return meta
    body = text.split("---", 2)
    if len(body) < 3:
        return meta
    for line in body[1].splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() in ("name", "description"):
            meta[key.strip()] = value.strip()
    return meta


def _doc(path: Path, kind: str) -> dict:
    title, description = path.name, ""
    if kind == "memory":
        try:
            meta = _front_matter(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            # An unreadable or non-UTF-8 memory file (a stray byte from an
            # agent, or a user pasting binary-ish content) must not take the
            # whole group down: it degrades to a filename-titled doc, same
            # as a file with no frontmatter block, rather than raising out
            # of discover() and 500ing every doc in every scope.
            meta = {}
        title = meta.get("name") or path.stem
        description = meta.get("description", "")
    return {
        "id": doc_id(path),
        "kind": kind,
        "title": title,
        "description": description,
        "mtime": path.stat().st_mtime,
        "path": str(path.resolve()),
    }


def _roots(eyeball_dir: Path) -> list[tuple[str, Path]]:
    eyeball_dir = Path(eyeball_dir)
    repo_root = eyeball_dir.parent.resolve()
    ordered: list[tuple[str, Path]] = [("repo", repo_toplevel(repo_root))]
    try:
        declared = services_mod.load(eyeball_dir)
    except services_mod.Invalid:
        # A broken services file is the strip's problem to report; the
        # repo's own docs must not vanish with it.
        declared = []
    for service in declared:
        dirs = [services_mod.resolved_cwd(service, repo_root)]
        for step in (*service.start, *service.stop):
            dirs.append(services_mod.step_cwd(step, service, repo_root))
        for directory in dirs:
            ordered.append((service.name, repo_toplevel(directory)))
    seen: set[Path] = set()
    unique = []
    for scope, root in ordered:
        if root not in seen:
            seen.add(root)
            unique.append((scope, root))
    return unique


def discover(eyeball_dir: Path, home: Path | None = None) -> list[dict]:
    groups = []
    for scope, root in _roots(eyeball_dir):
        docs: list[dict] = []
        claude = root / CLAUDE_MD
        if claude.is_file():
            docs.append(_doc(claude, "claude_md"))
        mem = memory_dir(root, home=home)
        if mem.is_dir():
            index = mem / MEMORY_INDEX
            if index.is_file():
                docs.append(_doc(index, "memory_index"))
            for path in sorted(mem.glob("*.md")):
                if path.name != MEMORY_INDEX and path.is_file():
                    docs.append(_doc(path, "memory"))
        if docs:
            groups.append({"scope": scope, "root": str(root), "docs": docs})
    return groups


def find_doc(
    eyeball_dir: Path, wanted: str, home: Path | None = None
) -> dict | None:
    for group in discover(eyeball_dir, home=home):
        for doc in group["docs"]:
            if doc["id"] == wanted:
                return {**doc, "group": group}
    return None
