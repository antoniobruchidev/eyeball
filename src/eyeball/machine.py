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

import logging
import os
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import config, store
from .atomic import file_lock, temp_beside
from .remoteauth import OWNER
from .termlock import FailureLedger, config_dir

logger = logging.getLogger("eyeball")

# The phones that want a buzz, from every repo and from the manager. Added
# after 0.2.1, which can still use the database and ignores this.
_PUSH_TABLE = (
    "CREATE TABLE IF NOT EXISTS push_tokens"
    " (token TEXT PRIMARY KEY, device_id TEXT NOT NULL, at TEXT)"
)

_SCHEMA = (
    store._DEVICES_TABLE,
    "CREATE TABLE IF NOT EXISTS pair_codes (code_hash TEXT PRIMARY KEY, expires REAL)",
    "CREATE TABLE IF NOT EXISTS imported (server_id TEXT PRIMARY KEY, at TEXT)",
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)",
    _PUSH_TABLE,
)

_COLUMNS = (
    "id", "name", "kind", "state", "secret_hash", "user_agent",
    "first_ip", "last_ip", "created_at", "last_seen",
)


def _link_new(tmp: Path, path: Path) -> None:
    """Put `tmp` at `path` unless something is there: the first one wins."""
    try:
        os.link(tmp, path)
    except FileExistsError:
        pass


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip()


def _read_or_create(path: Path, make: Callable[[], str]) -> str:
    """The value in `path`, made on first use. Racing callers all get one value."""
    try:
        value = _read(path)
    except FileNotFoundError:
        with temp_beside(path, make() + "\n") as tmp:
            _link_new(tmp, path)
        value = _read(path)
    if not value:  # never hand out an empty secret
        with file_lock(path):
            value = _read(path)  # someone else may have repaired it by now
            if not value:
                with temp_beside(path, make() + "\n") as tmp:
                    os.replace(tmp, path)
                value = _read(path)
    return value


def _new_token() -> str:
    return secrets.token_urlsafe(32)


def _create_db(path: Path) -> None:
    """Build the database aside and link it in, so no process sees half of one
    and no two race to switch a new file to WAL."""
    if path.exists():
        _upgrade_db(path)
        return
    with temp_beside(path, "") as tmp:
        conn = store.connect(tmp)
        try:
            for statement in _SCHEMA:
                conn.execute(statement)
            conn.commit()
        finally:
            conn.close()
        _link_new(tmp, path)


def _upgrade_db(path: Path) -> None:
    """Give a database from before the push tokens their table. Whoever comes
    second finds it there. Looked for first, so that a start does not wait for
    the write lock for nothing."""
    try:
        conn = store.connect(path)
        try:
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'push_tokens'"
            ).fetchone() is None:
                conn.execute(_PUSH_TABLE)
                conn.commit()
        finally:
            conn.close()
    except store.DatabaseError as exc:
        # Not the end: a manager only this computer reaches never needs the
        # database. Whoever reads the tokens copes with the missing table, and
        # a later start adds it.
        logger.warning("could not prepare %s for phone notifications: %s", path, exc)


def claim_push_token(conn, token: str, device_id: str) -> None:
    """Make a phone's token this device's, inside the caller's write."""
    conn.execute(
        "INSERT INTO push_tokens (token, device_id, at) VALUES (?, ?, ?)"
        " ON CONFLICT(token) DO UPDATE SET device_id = excluded.device_id",
        (token, device_id, datetime.now(timezone.utc).isoformat()),
    )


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
        with file_lock(self._token_path), self._connected(write=True) as conn:
            _set_meta(conn, "legacy_off", 1)
            _count_change(conn, owner_changed=True)
            with temp_beside(self._token_path, new + "\n") as tmp:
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

    # -- push tokens ---------------------------------------------------------

    def add_push_token(self, token: str, device_id: str) -> None:
        """Buzz this phone from now on. KeyError unless the device is an
        allowed owner's: read inside the write, so that one turned away
        meanwhile leaves no token behind."""
        store.require_push_token(token)
        with self._connected(write=True) as conn:
            if device_id not in _allowed_owners(conn):
                raise KeyError(device_id)
            claim_push_token(conn, token, device_id)

    def remove_push_token(self, token: str) -> None:
        """Forget a phone; forgetting an unknown one is a no-op."""
        with self._connected() as conn:
            store.remove_push_token(conn, token)

    def push_tokens(self, owners: set[str]) -> list[str]:
        """The tokens these devices registered, oldest first."""
        with self._connected() as conn:
            found = conn.execute("SELECT token, device_id FROM push_tokens ORDER BY at, rowid")
            return [r["token"] for r in found if r["device_id"] in owners]

    def allowed_owners(self) -> set[str]:
        """The ids whose tokens may be buzzed. To be asked each time: an older
        eyeball that turns a device away leaves its token here."""
        with self._connected() as conn:
            return _allowed_owners(conn)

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


def _allowed_owners(conn) -> set[str]:
    found = conn.execute(
        "SELECT id FROM devices WHERE kind = ? AND state = 'allowed'", (OWNER,)
    )
    return {r["id"] for r in found}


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
