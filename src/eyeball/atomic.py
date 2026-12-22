"""Putting a file in place whole, and locking a read-then-write of one.

For files that several processes write, or that a power cut must not leave
half written.
"""

from __future__ import annotations

import fcntl
import os
import secrets
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def temp_beside(path: Path, text: str, mode: int = 0o600) -> Iterator[Path]:
    """A new file holding `text` next to `path`; removed if it is still there.
    `mode` is less what the umask takes away."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())  # a power cut must not leave an empty value
        yield tmp
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """Held by whoever replaces `path`."""
    fd = os.open(path.with_name(path.name + ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing releases the flock


def sync_folder(folder: Path) -> None:
    """Have a file's new or removed name outlast a power cut."""
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace_text(path: Path, text: str) -> None:
    """Write a file of the user's own: all of it or nothing, also after a
    power cut. It keeps its mode, and a link stays one to the same file."""
    path = Path(os.path.realpath(path))
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        mode = None
    with temp_beside(path, text, 0o666 if mode is None else 0o600) as tmp:
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    sync_folder(path.parent)
