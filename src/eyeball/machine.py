"""Machine-wide state: one owner token and one owner device store per user.

A library every eyeball process uses directly, not a service: `serve` works
with no manager running. All of it lives under `termlock.config_dir()`,
directory 0700 and files 0600. Many processes start and write at once, so
every file is put in place whole and every read-then-write holds a lock:
the database's write lock, or for a value file a flock on its `.lock`
sibling. Where both are needed the file lock is taken first, always, so
they cannot deadlock.
"""

from __future__ import annotations

import fcntl
import os
import secrets
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import config, store
from .remoteauth import OWNER
from .termlock import FailureLedger, config_dir

_SCHEMA = (
    store._DEVICES_TABLE,
    "CREATE TABLE IF NOT EXISTS pair_codes (code_hash TEXT PRIMARY KEY, expires REAL)",
    "CREATE TABLE IF NOT EXISTS imported (server_id TEXT PRIMARY KEY, at TEXT)",
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)",
)

_COLUMNS = (
    "id", "name", "kind", "state", "secret_hash", "user_agent",
    "first_ip", "last_ip", "created_at", "last_seen",
)


@contextmanager
def _temp_beside(path: Path, text: str) -> Iterator[Path]:
    """A 0600 file holding `text` next to `path`; removed if it is still there."""
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())  # a power cut must not leave an empty value
        yield tmp
    finally:
        tmp.unlink(missing_ok=True)


def _link_new(tmp: Path, path: Path) -> None:
    """Put `tmp` at `path` unless something is there: the first one wins."""
    try:
        os.link(tmp, path)
    except FileExistsError:
        pass


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """Held by whoever replaces `path`."""
    fd = os.open(path.with_name(path.name + ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing releases the flock


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip()


def _read_or_create(path: Path, make: Callable[[], str]) -> str:
    """The value in `path`, made on first use. Racing callers all get one value."""
    try:
        value = _read(path)
    except FileNotFoundError:
        with _temp_beside(path, make() + "\n") as tmp:
            _link_new(tmp, path)
        value = _read(path)
    if not value:  # never hand out an empty secret
        with _file_lock(path):
            value = _read(path)  # someone else may have repaired it by now
            if not value:
                with _temp_beside(path, make() + "\n") as tmp:
                    os.replace(tmp, path)
                value = _read(path)
    return value


def _new_token() -> str:
    return secrets.token_urlsafe(32)


def _create_db(path: Path) -> None:
    """Build the database aside and link it in, so no process sees half of one
    and no two race to switch a new file to WAL."""
    if path.exists():
        return
    with _temp_beside(path, "") as tmp:
        conn = store.connect(tmp)
        try:
            for statement in _SCHEMA:
                conn.execute(statement)
            conn.commit()
        finally:
            conn.close()
        _link_new(tmp, path)


def _meta(conn, key: str) -> int:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return 0 if row is None else int(row["value"])


def _set_meta(conn, key: str, value: int) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, str(value))
    )


def _count_change(conn, owner_changed: bool = False) -> None:
    if owner_changed:
        _set_meta(conn, "owner_changed", 1)
    _set_meta(conn, "changes", _meta(conn, "changes") + 1)


class Machine:
    def __init__(self, dir: Path | None = None):
        self.dir = Path(dir) if dir is not None else config_dir()
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        self.db = self.dir / "host.sqlite"
        self._token_path = self.dir / "remote_token"
        self._cached: tuple[tuple[int, int, int], str] | None = None
        self.id = _read_or_create(self.dir / "machine_id", lambda: secrets.token_hex(8))
        _create_db(self.db)

    @contextmanager
    def _connected(self, write: bool = False) -> Iterator:
        """A short-lived connection; `write` holds one transaction around the block."""
        conn = store.connect(self.db)
        try:
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        finally:
            conn.close()  # rolls back whatever was not committed

    # -- owner token -------------------------------------------------------

    def token(self) -> str:
        """The owner token, re-read whenever another process has replaced it."""
        try:
            st = self._token_path.stat()
        except FileNotFoundError:
            _read_or_create(self._token_path, _new_token)
            st = self._token_path.stat()
        key = (st.st_ino, st.st_mtime_ns, st.st_size)
        cached = self._cached
        if cached is None or cached[0] != key:
            cached = (key, _read_or_create(self._token_path, _new_token))
            self._cached = cached
        return cached[1]

    def rotate_token(self) -> str:
        """Replace the owner token and turn off every old per-repo token.

        The counter and the file change under one write lock, so whoever sees
        the new count also finds the new token. The token's file lock, taken
        first (see the module docstring), keeps a repair of an empty file
        from overwriting the rotation.
        """
        new = _new_token()
        with _file_lock(self._token_path), self._connected(write=True) as conn:
            _set_meta(conn, "legacy_off", 1)
            _count_change(conn, owner_changed=True)
            with _temp_beside(self._token_path, new + "\n") as tmp:
                os.replace(tmp, self._token_path)
        return new

    def legacy_allowed(self) -> bool:
        """Whether a repo's own old `remote_token` is still accepted."""
        with self._connected() as conn:
            return not _meta(conn, "legacy_off")

    # -- change counter ----------------------------------------------------

    def changes(self) -> int:
        with self._connected() as conn:
            return _meta(conn, "changes")

    def bump(self, owner_changed: bool = False, conn=None) -> None:
        """Tell the other processes something changed. `owner_changed` marks a
        Forget, Deny or Rotate: later imports then arrive as pending.

        Pass the connection of an open write on `db` to make the bump part of
        it: nobody then sees the change without the count, or the reverse."""
        if conn is not None:
            _count_change(conn, owner_changed)
            return
        with self._connected(write=True) as conn:
            _count_change(conn, owner_changed)

    # -- moving a repo's devices over --------------------------------------

    def import_repo(self, eyeball_dir: Path) -> int:
        """Copy a repo's owner devices here, once per repo; the number copied.

        The repo's rows are left in place. After the owner has removed any
        device, an allowed one arrives as pending instead, so a repo started
        later cannot bring it back.
        """
        source = config.db_path(eyeball_dir)
        if not source.exists():
            return 0
        server_id = config.server_id(eyeball_dir)
        with self._connected(write=True) as conn:
            if conn.execute(
                "SELECT 1 FROM imported WHERE server_id = ?", (server_id,)
            ).fetchone():
                return 0
            rows = _owner_devices(source)
            if rows is None:
                return 0
            demote = _meta(conn, "owner_changed")
            ledger = FailureLedger(self.dir / "terminal_failures.json")
            insert = (
                f"INSERT OR IGNORE INTO devices ({', '.join(_COLUMNS)})"
                f" VALUES ({', '.join('?' * len(_COLUMNS))})"
            )
            copied = 0
            for row in rows:
                if demote and row["state"] == "allowed":
                    row["state"] = "pending"
                copied += conn.execute(insert, [row[c] for c in _COLUMNS]).rowcount
                ledger.carry(f"{server_id}:{row['id']}", f"{self.id}:{row['id']}")
            conn.execute(
                "INSERT INTO imported (server_id, at) VALUES (?, ?)",
                (server_id, datetime.now(timezone.utc).isoformat()),
            )
            if copied:
                _count_change(conn)
        return copied


def _owner_devices(db: Path) -> list[dict] | None:
    """A repo's owner device rows, or None when it has no devices table."""
    conn = store.connect(db)
    try:
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'devices'"
        ).fetchone():
            return None
        found = conn.execute("SELECT * FROM devices WHERE kind = ?", (OWNER,))
        return [dict(r) for r in found]
    finally:
        conn.close()
