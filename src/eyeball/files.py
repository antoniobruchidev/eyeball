"""Read-only access to git-tracked files of a repo's checkouts.

Every route and the MCP tool go through here: only `git ls-files` paths are served,
secret-shaped files and `.eyeball/` never, and nothing that escapes the checkout.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from eyeball import gitctx
from eyeball.errors import NotFound, PermissionDenied

TEXT_LIMIT = 1_000_000
_SNIFF = 8192

_SECRET_EXT = {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".env"}
_SECRET_NAMES = {"id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", ".npmrc", ".pypirc", ".netrc"}
# `.env.<x>` is a secret unless the last extension marks documentation or a template.
_ENV_SAFE_EXT = {".md", ".example", ".sample", ".template", ".dist"}

_EXT_CATEGORY = {
    ".py": "python",
    ".ts": "ts", ".tsx": "ts",
    ".js": "js", ".mjs": "js", ".cjs": "js", ".jsx": "js",
    ".css": "css",
    ".html": "html",
    ".md": "markdown",
    ".json": "config", ".toml": "config", ".yaml": "config", ".yml": "config", ".ini": "config",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image", ".webp": "image",
    ".svg": "image",
    ".mp3": "audio", ".m4a": "audio", ".wav": "audio", ".ogg": "audio",
    ".mp4": "video", ".webm": "video", ".mov": "video",
}
_NAME_CATEGORY = {
    ".gitignore": "config",
    ".python-version": "config",
    "uv.lock": "lock",
    "package-lock.json": "lock",
    "yarn.lock": "lock",
    "pnpm-lock.yaml": "lock",
}
_TEST_DIRS = {"tests", "test", "__tests__"}


def _git(cwd: Path, *args: str) -> bytes | None:
    try:
        result = subprocess.run(
            ["git", *args], cwd=str(cwd), capture_output=True, timeout=gitctx.TIMEOUT
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _worktrees(repo_root: Path) -> list[tuple[Path, str | None]]:
    """(resolved path, branch or None) per checkout; just the root when git fails."""
    out = _git(repo_root, "worktree", "list", "--porcelain")
    found: list[tuple[Path, str | None]] = []
    if out:
        for block in out.decode("utf-8", "replace").split("\n\n"):
            path, branch = None, None
            for line in block.splitlines():
                if line.startswith("worktree "):
                    path = Path(line[len("worktree "):]).resolve()
                elif line.startswith("branch refs/heads/"):
                    branch = line[len("branch refs/heads/"):]
            if path is not None:
                found.append((path, branch))
    return found or [(Path(repo_root), None)]


def checkouts(repo_root: Path) -> list[Path]:
    return [p for p, _ in _worktrees(repo_root)]


def main_checkout(repo_root: Path) -> Path:
    """The folder itself, but for a linked worktree the repo's main checkout: git lists that one first."""
    root = Path(repo_root).resolve()
    listed = checkouts(root)
    return listed[0] if root in listed[1:] else root


def _main(repo_root: Path) -> Path:
    """The main checkout, resolved as the worktree list spells it, so every
    route names the same checkout the same way."""
    try:
        return Path(repo_root).resolve()
    except (OSError, RuntimeError):
        return Path(repo_root)


def checkout_for(repo_root: Path, wanted: str | None) -> Path:
    if wanted is None:
        return _main(repo_root)
    try:
        target = Path(wanted).resolve()
    except (OSError, RuntimeError, ValueError):
        raise NotFound("that checkout is gone") from None
    # The default checkout comes back from the tree route, and may be a
    # subdirectory of the git toplevel when eyeball was installed there.
    if target != _main(repo_root) and target not in checkouts(repo_root):
        raise NotFound("that checkout is gone")
    return target


def checkout_containing(repo_root: Path, cwd: Path) -> Path:
    here = Path(cwd).resolve()
    best = None
    for p in checkouts(repo_root):
        if (here == p or p in here.parents) and (best is None or len(p.parts) > len(best.parts)):
            best = p
    return best if best is not None else _main(repo_root)


def checkout_for_branch(repo_root: Path, branch: str | None) -> Path:
    if branch:
        for p, b in _worktrees(repo_root):
            if b == branch:
                return p
    return _main(repo_root)


def tracked(checkout: Path) -> list[str]:
    out = _git(checkout, "ls-files", "-z")
    if not out:
        return []
    return sorted(p.decode("utf-8", "replace") for p in out.split(b"\0") if p)


def is_secret(rel: str) -> bool:
    # Lowercased: on a case-insensitive filesystem `X.PEM` and `.ENV` are the same secrets.
    parts = rel.lower().split("/")
    if ".eyeball" in parts or ".git" in parts:
        return True
    name = parts[-1]
    if name in _SECRET_NAMES or name == ".env" or Path(name).suffix in _SECRET_EXT:
        return True
    if name.startswith(".env."):
        return Path(name).suffix not in _ENV_SAFE_EXT
    return False


def category(rel: str) -> str:
    name = rel.rsplit("/", 1)[-1]
    if name in _NAME_CATEGORY:
        return _NAME_CATEGORY[name]
    return _EXT_CATEGORY.get(Path(name).suffix.lower(), "other")


def is_test(rel: str) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    if any(p in _TEST_DIRS for p in parts[:-1]):
        return True
    return (
        name.startswith("test_")
        or name.rsplit(".", 1)[0].endswith("_test")
        or ".test." in name
        or ".spec." in name
    )


_MEDIA = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav", ".ogg": "audio/ogg",
    ".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
}
_TEXT_EXT = {".svg", ".xml", ".xhtml", ".txt", ".log", ".csv"}
_TEXT_CATEGORIES = {"python", "ts", "js", "css", "html", "markdown", "config", "lock"}


def media_type(rel: str) -> str:
    """Fixed, host-independent types; anything that could run in a browser is plain text."""
    ext = Path(rel).suffix.lower()
    if ext in _MEDIA:
        return _MEDIA[ext]
    if ext in _TEXT_EXT or category(rel) in _TEXT_CATEGORIES:
        return "text/plain; charset=utf-8"
    return "application/octet-stream"


def resolve(checkout: Path, rel: str) -> Path:
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        raise NotFound("not a file git tracks here")
    if is_secret(rel):
        raise PermissionDenied("that file is not served")
    if rel not in tracked(checkout):
        raise NotFound("not a file git tracks here")
    root = Path(checkout).resolve()
    target = (root / rel).resolve()
    if root not in target.parents or not target.is_file():
        raise NotFound("not a file git tracks here")
    # A tracked symlink (or a swapped directory) must land on a file that is itself
    # served: tracked and not a secret (so never the repo's own config or .eyeball/).
    real = target.relative_to(root).as_posix()
    if is_secret(real):
        raise PermissionDenied("that file is not served")
    if real != rel and real not in tracked(checkout):
        raise NotFound("not a file git tracks here")
    return target


def read(checkout: Path, rel: str) -> dict:
    path = resolve(checkout, rel)
    cat = category(rel)
    info = {
        "path": rel, "category": cat, "test": is_test(rel), "kind": "binary",
        "size": path.stat().st_size, "text": None, "lines": None, "truncated": False,
    }
    if cat in ("image", "audio", "video") and not rel.lower().endswith(".svg"):
        info["kind"] = cat
        return info
    with path.open("rb") as fh:
        data = fh.read(TEXT_LIMIT + 1)
    if b"\0" in data[:_SNIFF]:
        return info
    info["truncated"] = len(data) > TEXT_LIMIT
    text = data[:TEXT_LIMIT].decode("utf-8", errors="replace")
    info.update(
        kind="text",
        text=text,
        lines=text.count("\n") + (1 if text and not text.endswith("\n") else 0),
    )
    return info


def head(checkout: Path) -> tuple[str | None, str | None]:
    return gitctx.capture(checkout)
