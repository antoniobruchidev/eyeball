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
    # True only for the request that brought a new device: the one that buzzes.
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
                and self._consume_pair(conn, pair, now)
            ):
                # A pending owner device that scans a valid code is
                # approved in place rather than minted a second row. Only
                # if it is still pending: another process may have denied
                # or forgotten it since the read above.
                device_id = row["id"]
                approved = conn.execute(
                    "UPDATE devices SET state = ?, name = ? WHERE id = ? AND state = ?",
                    (
                        ALLOWED, (name_hint or "").strip()[:NAME_MAX] or row["name"],
                        device_id, PENDING,
                    ),
                ).rowcount
                if approved:
                    self._changed(conn)
                    conn.commit()
                    self._version += 1
                else:
                    conn.rollback()
                row = conn.execute(
                    "SELECT * FROM devices WHERE id = ?", (device_id,)
                ).fetchone()
            known = None if row is None else self._known(conn, row, ip, now, returned=True)
            if known is not None:
                return known
            # Forgotten while we looked: an unknown secret like any other.
        if not may_mint:
            return Decision(DENIED, None, None)
        return self._mint(conn, kind, user_agent, ip, pair, name_hint, now)

    def _known(
        self, conn, row, ip: str, now: float, returned: bool = False
    ) -> Decision | None:
        """The decision for a known device; None if it was forgotten by
        another process since `row` was read. `returned`: it showed the
        secret it was given, which `_drop_abandoned` needs on record at once."""
        device_id = row["id"]
        previous = self._last_seen(self._seen.get(device_id), row)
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
        written = self._last_seen(self._written.get(device_id), row)
        first_return = (
            returned and row["state"] == PENDING and row["last_seen"] == row["created_at"]
        )
        if first_return or now - written >= SEEN_WRITE_SECONDS:
            conn.execute(
                "UPDATE devices SET last_seen = ?, last_ip = ? WHERE id = ?",
                (_iso(now), ip, device_id),
            )
            conn.commit()
            self._written[device_id] = now
            self._version += 1
            row = conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
            if row is None:
                return None
        return Decision(row["state"], self._public(row), None)

    def _last_seen(self, remembered: float | None, row) -> float:
        """When a device was last seen (or last written as seen): what this
        process remembers, else what the row says."""
        return _epoch(row["last_seen"]) if remembered is None else remembered

    def _mint(self, conn, kind, user_agent, ip, pair, name_hint, now) -> Decision:
        paired = kind == OWNER and self._consume_pair(conn, pair, now)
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
                if known is not None:
                    return Decision(known.state, known.device, secret)
            del self._recent[key]
        abandoned: dict[str, float] = {}
        if not paired:
            # Counted and inserted in one write, so processes sharing a
            # database cannot pass the cap together. (Paired: the write
            # that used up the code may be open already.)
            conn.execute("BEGIN IMMEDIATE")
            abandoned = self._drop_abandoned(conn, kind, user_agent, ip, now)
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
        device = self._public(
            conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
        )
        self._changed(conn)
        conn.commit()
        self._drop_memory(list(abandoned))
        self._seen[device_id] = self._written[device_id] = now
        self._version += 1
        if not paired:
            self._recent[key] = (device_id, new_secret, now)
        # In the place of one from just before it is no news: no second buzz.
        news = all(now - at >= RETURN_AFTER_SECONDS for at in abandoned.values())
        return Decision(state, device, new_secret, minted=news)

    @staticmethod
    def _drop_abandoned(conn, kind, user_agent, ip, now) -> dict[str, float]:
        """Delete the waiting records that a new one from the same address and
        user agent replaces; returns when each was made, by id.

        A client that never sends its cookie back gets a new record each time
        it asks, and would fill the list for everybody by reloading. Only
        records whose secret never came back go: a client that keeps its
        cookie shows it within seconds, and is safe from others that look
        the same. The new record has an id and a secret of its own, never the
        old ones: an Allow of the old id finds nothing, instead of letting in
        whoever asked last.
        """
        rows = conn.execute(
            "SELECT id, created_at FROM devices WHERE kind = ? AND state = ?"
            " AND user_agent = ? AND last_ip = ? AND last_seen = created_at",
            (kind, PENDING, (user_agent or "")[:300], ip),
        ).fetchall()
        # Younger ones may be on their way back, as after two tabs at once.
        made = {r["id"]: _epoch(r["created_at"]) for r in rows}
        gone = {i: at for i, at in made.items() if now - at >= COLLAPSE_SECONDS}
        conn.executemany("DELETE FROM devices WHERE id = ?", [(i,) for i in gone])
        return gone

    # -- what a gate on a shared database does differently -----------------

    def _changed(self, conn, removal: bool = False) -> None:
        """Called inside the write of every change to the list, before it is
        committed. `removal` marks a Forget or a Deny."""

    def _targets(self, conn, device_id: str) -> list[str]:
        """The ids a Deny or Forget of `device_id` acts on; none if unknown.
        Read inside the write that acts on them."""
        found = conn.execute("SELECT id FROM devices WHERE id = ?", (device_id,))
        return [r["id"] for r in found]

    def _drop_push(self, conn, ids: list[str]) -> None:
        """Delete the push tokens of devices being denied or forgotten."""
        marks = ",".join("?" * len(ids))
        conn.execute(f"DELETE FROM push_tokens WHERE device_id IN ({marks})", ids)

    def _consume_pair(self, conn, pair: bytes, now: float) -> bool:
        """Use up a live pairing code. True may leave a write open on `conn`,
        for the caller to commit together with the approval."""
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

    def _set_state(
        self, device_id: str, state: str, name: str | None = None
    ) -> tuple[dict, list[str]]:
        """Returns the device and every id that changed with it."""
        conn = store.connect(self._db)
        try:
            with self._lock:
                conn.execute("BEGIN IMMEDIATE")
                ids = self._targets(conn, device_id) if state == DENIED else [device_id]
                changed = 0
                for target in ids:
                    changed += conn.execute(
                        "UPDATE devices SET state = ?, name = COALESCE(?, name) WHERE id = ?",
                        (state, name, target),
                    ).rowcount
                if not changed:
                    raise KeyError(device_id)
                device = self._public(
                    conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
                )
                if state == DENIED:
                    self._drop_push(conn, ids)
                self._changed(conn, removal=state == DENIED)
                conn.commit()
                self._version += 1
                return device, ids
        finally:
            conn.close()

    def allow(self, device_id: str, name: str) -> dict:
        name = (name or "").strip()
        if not name or len(name) > NAME_MAX:
            raise ValueError(f"name must be 1-{NAME_MAX} characters")
        device, _ = self._set_state(device_id, ALLOWED, name)
        return device

    def deny(self, device_id: str) -> dict:
        device, ids = self._set_state(device_id, DENIED)
        for denied in ids:
            self.close_streams(denied)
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
                # Ids are chosen and deleted in one locked write, so the
                # streams closed below are exactly the rows removed.
                conn.execute("BEGIN IMMEDIATE")
                if device_id is not None:
                    ids = self._targets(conn, device_id)
                else:
                    found = conn.execute("SELECT id FROM devices WHERE kind = ?", (kind,))
                    ids = [r["id"] for r in found if r["id"] != keep]
                removed = 0
                if ids:
                    marks = ",".join("?" * len(ids))
                    self._drop_push(conn, ids)
                    removed = conn.execute(
                        f"DELETE FROM devices WHERE id IN ({marks})", ids
                    ).rowcount
                # Forgetting a whole kind counts even with none to remove:
                # it also turns away devices that are yet to be moved here.
                if ids or kind is not None:
                    self._changed(conn, removal=True)
                conn.commit()
                self._drop_memory(ids)
                self._version += 1
        finally:
            conn.close()
        self._announce_forgotten(ids)
        return removed

    def _drop_memory(self, ids: list[str]) -> None:
        """Forget what this process remembers of devices whose rows are gone.
        Called with the lock held; their streams are closed after it."""
        gone = set(ids)
        for device_id in gone:
            self._seen.pop(device_id, None)
            self._written.pop(device_id, None)
        for key, (device_id, _, _) in list(self._recent.items()):
            if device_id in gone:
                del self._recent[key]

    def _announce_forgotten(self, ids: list[str]) -> None:
        for device_id in ids:
            self.close_streams(device_id)
            if self._on_forget is not None:
                try:
                    self._on_forget(device_id)
                except Exception:
                    log.exception("on_forget failed for device %s", device_id)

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
