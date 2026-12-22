"""Device records and the gate's decisions for remote (non-loopback) access.

A remote browser or app presents a per-device secret. The gate maps it to a
record (pending / allowed / denied) and mints a new pending record for a
secret it has never seen. Nothing becomes allowed except through the
dashboard's allow action or a valid one-time pairing code (owner kind only).

This module makes decisions only; the middleware that acts on them is
elsewhere. Sqlite access is short-lived (connect, use, close) like the rest
of the code.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from eyeball import store
from eyeball.remoteauth import OWNER

log = logging.getLogger(__name__)

PENDING = "pending"
ALLOWED = "allowed"
DENIED = "denied"
CAPPED = "capped"

PENDING_CAP = 20  # per kind, so one noisy client cannot flood the list
RETURN_AFTER_SECONDS = 600
PAIR_TTL_SECONDS = 600
SEEN_WRITE_SECONDS = 60
COLLAPSE_SECONDS = 10
RETURNS_KEPT = 20
NAME_MAX = 60

_PUBLIC = (
    "id", "name", "kind", "state", "user_agent", "first_ip", "last_ip",
    "created_at", "last_seen",
)


@dataclass
class Decision:
    state: str  # PENDING, ALLOWED, DENIED or CAPPED
    device: dict | None
    new_secret: str | None
    # True only for the request that inserted the row: the one that buzzes.
    minted: bool = False


def default_name(user_agent: str, hint: str = "") -> str:
    hint = (hint or "").strip()[:NAME_MAX]
    if hint:
        return hint
    ua = user_agent or ""
    if "iPhone" in ua:
        platform = "iPhone"
    elif "iPad" in ua:
        platform = "iPad"
    elif "Android" in ua:
        platform = "Android"
    elif "Windows" in ua:
        platform = "Windows"
    elif "Macintosh" in ua or "Mac OS X" in ua:
        platform = "Mac"
    elif "CrOS" in ua:
        platform = "Chromebook"
    elif "Linux" in ua or "X11" in ua:
        platform = "Linux"
    else:
        platform = ""
    # Order matters: Edge and Opera also say Chrome, and Chrome also says Safari.
    if re.search(r"Edg(e|A|iOS)?/", ua):
        browser = "Edge"
    elif re.search(r"OPR/|Opera", ua):
        browser = "Opera"
    elif re.search(r"Firefox/|FxiOS/", ua):
        browser = "Firefox"
    elif re.search(r"Chrome/|CriOS/", ua):
        browser = "Chrome"
    elif "Safari/" in ua:
        browser = "Safari"
    else:
        browser = ""
    name = f"{platform} {browser}".strip()
    return name or "Unknown device"


def _hash(secret: str | bytes) -> str:
    if isinstance(secret, str):
        secret = secret.encode()
    return hashlib.sha256(secret).hexdigest()


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _epoch(iso: str) -> float:
    try:
        return datetime.fromisoformat(iso).timestamp()
    except ValueError:
        return 0.0


class DeviceGate:
    def __init__(
        self,
        db_path: Path,
        clock: Callable[[], float] = time.time,
        on_waiting: Callable[[dict], None] | None = None,
    ):
        self._db = Path(db_path)
        self._clock = clock
        self._on_waiting = on_waiting
        self._on_forget: Callable[[str], None] | None = None
        self._lock = threading.Lock()  # guards the in-memory state below
        self._seen: dict[str, float] = {}  # device id -> last check, epoch
        self._written: dict[str, float] = {}  # device id -> last last_seen write
        self._pairs: dict[bytes, float] = {}  # live code -> expiry, epoch
        self._returns: list[dict] = []
        self._streams: dict[str, list[Callable[[], None]]] = {}
        # (kind, user agent, ip) -> (device id, plaintext secret, minted at).
        # The app sends a poll tick's requests in parallel, so after a
        # Forget several arrive with a dead secret at once; each would mint
        # its own pending row and its own buzz. Requests from the same
        # phone within COLLAPSE_SECONDS get the first row back, with the
        # *same* secret. Re-issuing a fresh secret per request instead
        # would leave only the last-hashed one working, and the client
        # cannot know which response that was (responses race too), so it
        # could save a dead secret and mint again on the next tick. The
        # plaintext lives only here, in memory, for those seconds — never
        # in sqlite — and is no more exposed than the response that
        # already carried it.
        self._recent: dict[tuple[str, str, str], tuple[str, str, float]] = {}
        self._version = 0  # bumped on any change to the list or returns

    def set_on_waiting(self, callback: Callable[[dict], None] | None) -> None:
        """The gate is built before the app that knows how to buzz."""
        self._on_waiting = callback

    def set_on_forget(self, callback: Callable[[str], None] | None) -> None:
        """Called once per device id a Forget removes (Rotate's included),
        with no lock held. The terminal lock uses it to end that device's
        unlocks."""
        self._on_forget = callback

    # -- decisions ---------------------------------------------------------

    def check(
        self,
        kind: str,
        secret: bytes,
        user_agent: str,
        ip: str,
        pair: bytes = b"",
        may_mint: bool = True,
        name_hint: str = "",
    ) -> Decision:
        now = self._clock()
        conn = store.connect(self._db)
        try:
            with self._lock:
                decision = self._decide(
                    conn, kind, secret, user_agent, ip, pair, may_mint, name_hint, now
                )
        finally:
            conn.close()
        # Called with no lock held and the connection closed: the callback
        # may do network work, and a failure there must not lose the secret
        # of a row that is already committed.
        if (
            decision.state == PENDING
            and decision.minted
            and self._on_waiting is not None
        ):
            try:
                self._on_waiting(decision.device)
            except Exception:
                log.exception("on_waiting failed for a new pending device")
        return decision

    def best_known(self, kind: str, presented: list[bytes]) -> int | None:
        """Which of several device secrets in one request to `check`: the
        position of the first allowed one of this kind, else of the first
        pending or denied one, else None.

        Only looks. It mints nothing, writes nothing and uses up no pairing
        code, so the caller still has to `check` the one it picks.
        """
        known = None
        conn = store.connect(self._db)
        try:
            for i, secret in enumerate(presented):
                row = conn.execute(
                    "SELECT state FROM devices WHERE secret_hash = ? AND kind = ?",
                    (_hash(secret), kind),
                ).fetchone()
                if row is None:
                    continue
                if row["state"] == ALLOWED:
                    return i
                if known is None:
                    known = i
        finally:
            conn.close()
        return known

    def _decide(
        self, conn, kind, secret, user_agent, ip, pair, may_mint, name_hint, now
    ) -> Decision:
        row = None
        if secret:
            row = conn.execute(
                "SELECT * FROM devices WHERE secret_hash = ?", (_hash(secret),)
            ).fetchone()
        # A secret minted for another kind is just an unknown secret
        # here: a tester device must not become an owner by replay.
        if row is not None and row["kind"] == kind:
            if (
                kind == OWNER
                and row["state"] == PENDING
                and self._consume_pair(pair, now)
            ):
                # A pending owner device that scans a valid code is
                # approved in place rather than minted a second row.
                conn.execute(
                    "UPDATE devices SET state = ?, name = ? WHERE id = ?",
                    (ALLOWED, (name_hint or "").strip()[:NAME_MAX] or row["name"], row["id"]),
                )
                conn.commit()
                self._version += 1
                row = conn.execute(
                    "SELECT * FROM devices WHERE id = ?", (row["id"],)
                ).fetchone()
            return self._known(conn, row, ip, now)
        if not may_mint:
            return Decision(DENIED, None, None)
        return self._mint(conn, kind, user_agent, ip, pair, name_hint, now)

    def _known(self, conn, row, ip: str, now: float) -> Decision:
        device_id = row["id"]
        previous = self._seen.get(device_id)
        if previous is None:
            previous = _epoch(row["last_seen"])
        self._seen[device_id] = now
        if (
            row["state"] == ALLOWED
            and now - previous >= RETURN_AFTER_SECONDS
        ):
            self._returns.append(
                {"device_id": device_id, "name": row["name"], "kind": row["kind"], "at": now}
            )
            del self._returns[:-RETURNS_KEPT]
            self._version += 1
        written = self._written.get(device_id)
        if written is None:
            written = _epoch(row["last_seen"])
        if now - written >= SEEN_WRITE_SECONDS:
            conn.execute(
                "UPDATE devices SET last_seen = ?, last_ip = ? WHERE id = ?",
                (_iso(now), ip, device_id),
            )
            conn.commit()
            self._written[device_id] = now
            self._version += 1
            row = conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
        return Decision(row["state"], self._public(row), None)

    def _mint(self, conn, kind, user_agent, ip, pair, name_hint, now) -> Decision:
        paired = kind == OWNER and self._consume_pair(pair, now)
        key = (kind, user_agent or "", ip)
        for old, (_, _, at) in list(self._recent.items()):
            if now - at >= COLLAPSE_SECONDS:
                del self._recent[old]
        if not paired and key in self._recent:
            device_id, secret, _ = self._recent[key]
            row = conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
            # Only a row still waiting: once the owner has allowed, denied
            # or forgotten it, a secret-less request is a new question.
            if row is not None and row["state"] == PENDING:
                known = self._known(conn, row, ip, now)
                return Decision(known.state, known.device, secret)
            del self._recent[key]
        if not paired:
            pending = conn.execute(
                "SELECT COUNT(*) FROM devices WHERE kind = ? AND state = ?",
                (kind, PENDING),
            ).fetchone()[0]
            if pending >= PENDING_CAP:
                return Decision(CAPPED, None, None)
        new_secret = secrets.token_urlsafe(32)
        device_id = secrets.token_hex(8)
        state = ALLOWED if paired else PENDING
        stamp = _iso(now)
        conn.execute(
            "INSERT INTO devices (id, name, kind, state, secret_hash, user_agent,"
            " first_ip, last_ip, created_at, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                device_id, default_name(user_agent, name_hint), kind, state,
                _hash(new_secret), (user_agent or "")[:300], ip, ip, stamp, stamp,
            ),
        )
        conn.commit()
        self._seen[device_id] = self._written[device_id] = now
        self._version += 1
        if not paired:
            self._recent[key] = (device_id, new_secret, now)
        device = self._public(
            conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
        )
        return Decision(state, device, new_secret, minted=True)

    def _consume_pair(self, pair: bytes, now: float) -> bool:
        if not pair:
            return False
        for code, expires in list(self._pairs.items()):
            if expires <= now:
                del self._pairs[code]
        # Compare against every live code (no early exit on the first byte
        # that differs), and as bytes so a non-ASCII header cannot raise.
        hit = None
        for code in self._pairs:
            if secrets.compare_digest(code, pair):
                hit = code
        if hit is None:
            return False
        del self._pairs[hit]
        return True

    def mint_pairing(self) -> str:
        code = secrets.token_urlsafe(16)
        with self._lock:
            now = self._clock()
            for old, expires in list(self._pairs.items()):
                if expires <= now:
                    del self._pairs[old]
            self._pairs[code.encode()] = self._clock() + PAIR_TTL_SECONDS
        return code

    # -- records -----------------------------------------------------------

    @staticmethod
    def _public(row) -> dict:
        return {k: row[k] for k in _PUBLIC}

    def list(self) -> list[dict]:
        conn = store.connect(self._db)
        try:
            rows = conn.execute(
                "SELECT * FROM devices ORDER BY created_at DESC, rowid DESC"
            ).fetchall()
        finally:
            conn.close()
        return [self._public(r) for r in rows]

    def returns(self, since: float) -> list[dict]:
        with self._lock:
            return [dict(r) for r in reversed(self._returns) if r["at"] >= since]

    def _set_state(self, device_id: str, state: str, name: str | None) -> dict:
        conn = store.connect(self._db)
        try:
            with self._lock:
                if name is None:
                    cur = conn.execute(
                        "UPDATE devices SET state = ? WHERE id = ?", (state, device_id)
                    )
                else:
                    cur = conn.execute(
                        "UPDATE devices SET state = ?, name = ? WHERE id = ?",
                        (state, name, device_id),
                    )
                if cur.rowcount == 0:
                    raise KeyError(device_id)
                conn.commit()
                self._version += 1
                return self._public(
                    conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
                )
        finally:
            conn.close()

    def allow(self, device_id: str, name: str) -> dict:
        name = (name or "").strip()
        if not name or len(name) > NAME_MAX:
            raise ValueError(f"name must be 1-{NAME_MAX} characters")
        return self._set_state(device_id, ALLOWED, name)

    def deny(self, device_id: str) -> dict:
        device = self._set_state(device_id, DENIED, None)
        self.close_streams(device_id)
        return device

    def forget(self, device_id: str) -> None:
        self._forget(device_id=device_id)

    def forget_kind(self, kind: str, keep: str | None = None) -> int:
        """Forget every device of a kind except `keep` (the one asking)."""
        return self._forget(kind=kind, keep=keep)

    def _forget(
        self, device_id: str | None = None, kind: str | None = None, keep: str | None = None
    ) -> int:
        conn = store.connect(self._db)
        try:
            with self._lock:
                # Ids are chosen and deleted in one locked section, so the
                # streams closed below are exactly the rows removed.
                if device_id is not None:
                    found = conn.execute("SELECT id FROM devices WHERE id = ?", (device_id,))
                else:
                    found = conn.execute("SELECT id FROM devices WHERE kind = ?", (kind,))
                ids = [r["id"] for r in found if r["id"] != keep]
                marks = ",".join("?" * len(ids))
                removed = 0
                if ids:
                    conn.execute(f"DELETE FROM push_tokens WHERE device_id IN ({marks})", ids)
                    removed = conn.execute(
                        f"DELETE FROM devices WHERE id IN ({marks})", ids
                    ).rowcount
                conn.commit()
                for device_id in ids:
                    self._seen.pop(device_id, None)
                    self._written.pop(device_id, None)
                gone = set(ids)
                for key, (device_id, _, _) in list(self._recent.items()):
                    if device_id in gone:
                        del self._recent[key]
                self._version += 1
        finally:
            conn.close()
        for device_id in ids:
            self.close_streams(device_id)
            if self._on_forget is not None:
                try:
                    self._on_forget(device_id)
                except Exception:
                    log.exception("on_forget failed for device %s", device_id)
        return removed

    def fingerprint(self) -> str:
        """Changes whenever the device list or the returns change (for SSE)."""
        with self._lock:
            return str(self._version)

    # -- open streams ------------------------------------------------------

    def track(self, device_id: str, closer: Callable[[], None]) -> Callable[[], None]:
        """Register a callable that ends one open stream for this device.

        Returns the function that unregisters it. Forgetting or denying a
        device must cut its live streams, not just refuse the next request.

        The middleware checks a device and only then tracks its stream, so
        a forget or deny can land in between and find no closer to call.
        The state is read again here, under the same lock those writes
        commit under, and a device that is no longer allowed is cut at once.
        """
        conn = store.connect(self._db)
        try:
            with self._lock:
                row = conn.execute(
                    "SELECT state FROM devices WHERE id = ?", (device_id,)
                ).fetchone()
                live = row is not None and row["state"] == ALLOWED
                if live:
                    self._streams.setdefault(device_id, []).append(closer)
        finally:
            conn.close()
        if not live:
            try:
                closer()
            except Exception:
                pass

        def untrack() -> None:
            with self._lock:
                closers = self._streams.get(device_id)
                if closers and closer in closers:
                    closers.remove(closer)
                    if not closers:
                        del self._streams[device_id]

        return untrack

    def close_streams(self, device_id: str) -> None:
        with self._lock:
            closers = self._streams.pop(device_id, [])
        for closer in closers:
            try:
                closer()
            except Exception:
                pass  # a stream that is already gone must not block the rest
