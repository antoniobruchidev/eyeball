"""Terminal lock: a separate password guarding the remote terminal.

The password lives in one 0600 file per user, shared by every repo
server. Nothing over HTTP sets, changes, clears or reads it.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from collections.abc import Mapping
from pathlib import Path

MIN_LENGTH = 8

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

    def set(self, password: str) -> None:
        if len(password) < MIN_LENGTH:
            raise ValueError(f"password must be at least {MIN_LENGTH} characters")
        salt = secrets.token_bytes(_SALT_BYTES)
        digest = _scrypt(password, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P)
        line = f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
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
