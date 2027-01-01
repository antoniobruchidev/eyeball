"""Terminal lock: a separate password guarding the remote terminal.

The password lives in one 0600 file per user, shared by every repo
server. Nothing over HTTP sets, changes, clears or reads it.
"""

from __future__ import annotations

import hashlib
import fcntl
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

MIN_LENGTH = 8

PER_DEVICE_LIMIT = 5
GLOBAL_LIMIT = 20
GLOBAL_WINDOW_SECONDS = 3600
IDLE_SECONDS = 600
LONG_IDLE_SECONDS = 8 * 3600
# How long a page may be hidden, and the phone's app in the background. They
# lock themselves; None: never for that.
HIDDEN_SECONDS = 30
LONG_BACKGROUND_SECONDS = 1800

log = logging.getLogger("eyeball")

_SCRYPT_N = 2**15
_SCRYPT_R = 8
_SCRYPT_P = 1
_SALT_BYTES = 16
_MAXMEM = 64 * 1024 * 1024


def config_dir(env: Mapping[str, str] = os.environ, home: Path | None = None) -> Path:
    """`$XDG_CONFIG_HOME/eyeball`, defaulting to `~/.config/eyeball`."""
    xdg = env.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "eyeball"
    return (home if home is not None else Path.home()) / ".config" / "eyeball"


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=_MAXMEM
    )


# What a terminal says by itself when a program asks it something (its kind,
# the cursor's place, a mode, a colour), or when its window gains or loses focus.
_TERMINAL_ANSWERS = re.compile(
    rb"(?:\x1b\[[?>=]?[\d;]*(?:[cRnt]|\$y)|\x1b\[\?\d+u|\x1b\[[IO]|\x1b[\]P][^\x07\x1b]*(?:\x07|\x1b\\))+")


def typed_by_someone(data: bytes) -> bool:
    """False for what the terminal answered by itself, as when it connects again with nobody there."""
    return _TERMINAL_ANSWERS.fullmatch(data) is None



class NotAccepted(Exception):
    """A new password that was not saved. str() says why, never what it was."""


class PasswordFile:
    """One line: `scrypt$<n>$<r>$<p>$<salt-hex>$<hash-hex>`."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def _read(self) -> str | None:
        try:
            line = self.path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return line or None

    def is_set(self) -> bool:
        return self._read() is not None

    def stamp(self) -> str | None:
        """The stored hash line; differs after every `set` (fresh salt)."""
        return self._read()

    def set_typed(self, first: str, repeat: Callable[[], str]) -> None:
        """Saves what a person typed, once they typed the same again; `repeat`
        asks for that. NotAccepted if it is too short or differs."""
        if len(first) < MIN_LENGTH:
            raise NotAccepted(f"the password must be at least {MIN_LENGTH} characters")
        if repeat() != first:
            raise NotAccepted("the two passwords differ; nothing changed")
        self.set(first)

    def set(self, password: str) -> None:
        if len(password) < MIN_LENGTH:
            raise ValueError(f"password must be at least {MIN_LENGTH} characters")
        salt = secrets.token_bytes(_SALT_BYTES)
        digest = _scrypt(password, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P)
        line = f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}\n"
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.{secrets.token_hex(4)}.tmp")
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(line)
            os.replace(tmp, self.path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def clear(self) -> bool:
        try:
            self.path.unlink()
        except FileNotFoundError:
            return False
        return True

    def verify(self, password: str) -> bool:
        line = self._read()
        if line is None:
            return False
        try:
            scheme, n, r, p, salt_hex, hash_hex = line.split("$")
            if scheme != "scrypt":
                return False
            expected = bytes.fromhex(hash_hex)
            actual = _scrypt(password, bytes.fromhex(salt_hex), int(n), int(r), int(p))
        except (ValueError, OverflowError):
            return False
        return hmac.compare_digest(actual, expected)


class LockTimes:
    """Whether an unlock lasts longer, for every server of the host: `{"long": bool}`.

    Read each time, as another server may have written it. Anything that is not understood is the short time.
    """

    def __init__(self, path: Path):
        self.path = Path(path)

    def is_long(self) -> bool:
        try:
            found = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return isinstance(found, dict) and found.get("long") is True

    def set_long(self, long: bool) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.{secrets.token_hex(4)}.tmp")
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"long": long}, f)
            os.replace(tmp, self.path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def told(self) -> dict:
        """What a client learns with its unlock."""
        long = self.is_long()
        return {
            "expires_in": LONG_IDLE_SECONDS if long else IDLE_SECONDS,
            "hidden_seconds": None if long else HIDDEN_SECONDS,
            "background_seconds": LONG_BACKGROUND_SECONDS if long else 0,
        }


class _Corrupt(Exception):
    """The ledger file exists but does not hold a valid ledger."""


class FailureLedger:
    """Wrong-password bookkeeping shared by every repo server on the host.

    JSON `{"failures": [epoch, ...], "counts": {key: int}}`. Every operation
    holds an exclusive flock on a sibling `.lock` file. A file that does not
    parse fails closed (everything blocked, nothing overwritten).
    """

    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path = Path(path)
        self._clock = clock
        self._lock_path = self.path.with_name(self.path.name + ".lock")
        self._logged_corrupt = False

    @contextmanager
    def _locked(self, create: bool) -> Iterator[bool]:
        """Yield True when the lock is held; False if there is no directory yet."""
        if create:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        elif not self.path.parent.exists():
            yield False
            return
        fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield True
        finally:
            os.close(fd)  # closing releases the flock

    def _load(self) -> dict:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {"failures": [], "counts": {}}
        try:
            data = json.loads(raw)
            failures = data["failures"]
            counts = data["counts"]
            if not (
                isinstance(failures, list)
                and all(isinstance(t, (int, float)) for t in failures)
                and isinstance(counts, dict)
                and all(isinstance(c, int) for c in counts.values())
            ):
                raise ValueError("wrong shape")
        except (ValueError, KeyError, TypeError) as exc:
            if not self._logged_corrupt:
                self._logged_corrupt = True
                log.error(
                    "terminal failure ledger %s is unreadable (%s); "
                    "refusing all remote terminal unlocks until it is removed",
                    self.path,
                    exc,
                )
            raise _Corrupt from exc
        return {"failures": failures, "counts": counts}

    def _save(self, data: dict) -> None:
        cutoff = self._clock() - GLOBAL_WINDOW_SECONDS
        data["failures"] = [t for t in data["failures"] if t > cutoff]
        tmp = self.path.with_name(f".{self.path.name}.{secrets.token_hex(4)}.tmp")
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def _read(self) -> dict | None:
        """Current state, or None when the file is corrupt."""
        with self._locked(create=False) as held:
            if not held:
                return {"failures": [], "counts": {}}
            try:
                return self._load()
            except _Corrupt:
                return None

    def _mutate(self, fn: Callable[[dict], None]) -> dict | None:
        """Apply `fn` under the lock and save; None (nothing written) if corrupt."""
        with self._locked(create=True):
            try:
                data = self._load()
            except _Corrupt:
                return None
            fn(data)
            self._save(data)
            return data

    def record_failure(self, key: str) -> int:
        def apply(data: dict) -> None:
            data["failures"].append(self._clock())
            data["counts"][key] = data["counts"].get(key, 0) + 1

        data = self._mutate(apply)
        return PER_DEVICE_LIMIT if data is None else data["counts"][key]

    def record_success(self, key: str) -> None:
        self.clear(key)

    def clear(self, key: str) -> None:
        self._mutate(lambda data: data["counts"].pop(key, None))

    def carry(self, source: str, target: str) -> None:
        """Give `target` the failure count of `source`, never lowering it."""

        def apply(data: dict) -> None:
            count = max(data["counts"].get(source, 0), data["counts"].get(target, 0))
            if count:
                data["counts"][target] = count

        self._mutate(apply)

    def is_locked_out(self, key: str) -> bool:
        data = self._read()
        return data is None or data["counts"].get(key, 0) >= PER_DEVICE_LIMIT

    def remaining(self, key: str) -> int:
        data = self._read()
        if data is None:
            return 0
        return max(0, PER_DEVICE_LIMIT - data["counts"].get(key, 0))

    def globally_blocked(self) -> bool:
        data = self._read()
        if data is None:
            return True
        cutoff = self._clock() - GLOBAL_WINDOW_SECONDS
        return sum(1 for t in data["failures"] if t > cutoff) > GLOBAL_LIMIT


class _Unlock:
    __slots__ = ("device_key", "stamp", "last", "long", "closers")

    def __init__(self, device_key: str, stamp: str | None, last: float, long: bool):
        self.device_key = device_key
        self.stamp = stamp
        self.last = last
        self.long = long  # as it was set when this was issued
        self.closers: dict[int, Callable[[], None]] = {}


class UnlockBook:
    """In-memory record of unlocked terminal tokens (lost on restart).

    A token ends when it is revoked, idles out, or the password it was issued
    under changes or is cleared. Closers registered with `watch` fire exactly
    once when that happens, always outside the lock; one raising does not stop
    the rest.
    """

    def __init__(
        self,
        password: PasswordFile,
        times: LockTimes | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._password = password
        self._times = times
        self._clock = clock
        self._lock = threading.Lock()
        self._tokens: dict[str, _Unlock] = {}
        self._next_id = 0

    @staticmethod
    def _fire(closers: list[Callable[[], None]]) -> None:
        for closer in closers:
            try:
                closer()
            except Exception:
                log.exception("terminal unlock closer failed")

    def _drop_locked(self, token: str, out: list[Callable[[], None]]) -> None:
        entry = self._tokens.pop(token, None)
        if entry is not None:
            out.extend(entry.closers.values())

    def _long(self) -> bool:
        return self._times is not None and self._times.is_long()

    def _is_live(self, entry: _Unlock, stamp: str | None, now: float, long: bool) -> bool:
        # Turned on, the longer time is for unlocks made since; turned off, it is for none.
        idle = LONG_IDLE_SECONDS if long and entry.long else IDLE_SECONDS
        return (
            stamp is not None
            and entry.stamp == stamp
            and now - entry.last <= idle
        )

    def issue(self, device_key: str) -> str:
        token = secrets.token_urlsafe(32)
        stamp, long = self._password.stamp(), self._long()
        with self._lock:
            self._tokens[token] = _Unlock(device_key, stamp, self._clock(), long)
        return token

    def valid(self, token: str | None, device_key: str) -> bool:
        if token is None:
            return False
        stamp, long = self._password.stamp(), self._long()
        closers: list[Callable[[], None]] = []
        with self._lock:
            entry = self._tokens.get(token)
            if entry is None:
                return False
            ok = self._is_live(entry, stamp, self._clock(), long) and hmac.compare_digest(
                entry.device_key.encode(), device_key.encode()
            )
            if not ok:  # expired, stale or presented by another device: it is dead
                self._drop_locked(token, closers)
        self._fire(closers)
        return ok

    def touch(self, token: str) -> bool:
        """Mark activity; True when the token is live (and now refreshed).

        Not bound to a device: callers that need that use `valid`.
        """
        stamp, long = self._password.stamp(), self._long()
        with self._lock:
            entry = self._tokens.get(token)
            if entry is None:
                return False
            now = self._clock()
            # An idle-expired or stale token stays dead; only `valid`/`sweep` drop it.
            if not self._is_live(entry, stamp, now, long):
                return False
            entry.last = now
            return True

    def live(self, token: str) -> bool:
        """Whether the token holds, for what is no use of it. Not bound to a device, as `touch`."""
        stamp, long = self._password.stamp(), self._long()
        with self._lock:
            entry = self._tokens.get(token)
            return entry is not None and self._is_live(entry, stamp, self._clock(), long)

    def lengthen(self, token: str) -> None:
        """The unlock that turned the longer time on gets it at once."""
        with self._lock:
            if entry := self._tokens.get(token):
                entry.long = True

    def revoke(self, token: str) -> None:
        closers: list[Callable[[], None]] = []
        with self._lock:
            self._drop_locked(token, closers)
        self._fire(closers)

    def revoke_device(self, device_key: str) -> None:
        closers: list[Callable[[], None]] = []
        with self._lock:
            for token in [t for t, e in self._tokens.items() if e.device_key == device_key]:
                self._drop_locked(token, closers)
        self._fire(closers)

    def revoke_all(self) -> None:
        closers: list[Callable[[], None]] = []
        with self._lock:
            for token in list(self._tokens):
                self._drop_locked(token, closers)
        self._fire(closers)

    def watch(self, token: str, closer: Callable[[], None]) -> Callable[[], None]:
        """Call `closer` once when the token ends; returns the unwatch function.

        A token that has already ended closes immediately.
        """
        with self._lock:
            entry = self._tokens.get(token)
            if entry is not None:
                self._next_id += 1
                key = self._next_id
                entry.closers[key] = closer

        if entry is None:
            self._fire([closer])
            return lambda: None

        def unwatch() -> None:
            with self._lock:
                entry.closers.pop(key, None)

        return unwatch

    def sweep(self) -> None:
        stamp, long = self._password.stamp(), self._long()
        closers: list[Callable[[], None]] = []
        with self._lock:
            now = self._clock()
            for token in [t for t, e in self._tokens.items() if not self._is_live(e, stamp, now, long)]:
                self._drop_locked(token, closers)
        self._fire(closers)


class TerminalLock:
    """The password file, failure ledger and unlock book for one server.

    One instance per app: the ledger logs a corrupt file once per instance,
    and the book's tokens live in this instance's memory.
    """

    def __init__(self, dir: Path, server_id: str):
        self.dir = Path(dir)
        self.server_id = server_id
        self.password = PasswordFile(self.dir / "terminal_password")
        self.ledger = FailureLedger(self.dir / "terminal_failures.json")
        self.times = LockTimes(self.dir / "terminal_lock.json")
        self.book = UnlockBook(self.password, self.times)

    @classmethod
    def default(cls, server_id: str) -> "TerminalLock":
        return cls(config_dir(), server_id)

    def key(self, device_id: str) -> str:
        return f"{self.server_id}:{device_id}"
