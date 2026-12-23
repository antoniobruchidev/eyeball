"""The device gate for a machine that serves several repos.

Owner devices live in the machine-wide `host.sqlite`, so letting a phone in
once lets it in everywhere; tester and probe devices stay in the repo's own
database. Every process holds its own `MachineGate`. A request always reads
the database, so a change made elsewhere holds at once for new requests.
What a process holds in memory (open streams, unlocks) or in its own
database (the push tokens a repo was given) is brought in line by `poll()`,
which looks at the machine's change counter: every change to an owner device
moves the counter in the same write.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Callable

from . import store, termlock
from .devices import (
    ALLOWED, DENIED, PAIR_TTL_SECONDS, Decision, DeviceGate, _epoch, _hash,
)
from .machine import _PUSH_TABLE, Machine, claim_push_token
from .remoteauth import OWNER

log = logging.getLogger(__name__)


class _OwnerGate(DeviceGate):
    """Owner devices, in the database every process on the machine shares."""

    def __init__(self, machine: Machine, clock: Callable[[], float]):
        super().__init__(machine.db, clock=clock)
        self._machine = machine
        self._ids: set[str] = set()  # the rows there were at the last sync

    # -- DeviceGate's hooks ------------------------------------------------

    def _changed(self, conn, removal: bool = False) -> None:
        self._machine.bump(owner_changed=removal, conn=conn)

    def _targets(self, conn, device_id: str) -> list[str]:
        """An allowed device stands for every allowed one that looks the
        same (see `list`); any other only for itself."""
        found = conn.execute(
            "SELECT d.id FROM devices d JOIN devices t ON t.id = ?"
            " WHERE d.id = t.id OR (d.state = ? AND t.state = ?"
            " AND d.name = t.name AND d.user_agent = t.user_agent)",
            (device_id, ALLOWED, ALLOWED),
        )
        return [r["id"] for r in found]

    def _drop_push(self, conn, ids: list[str]) -> None:
        # Missing if the upgrade of the database failed (`machine._upgrade_db`),
        # which must not keep a device in.
        conn.execute(_PUSH_TABLE)
        super()._drop_push(conn, ids)

    def _last_seen(self, remembered: float | None, row) -> float:
        # Another process may have seen it later than this one did.
        return max(remembered or 0.0, _epoch(row["last_seen"]))

    def _consume_pair(self, conn, pair: bytes, now: float) -> bool:
        if not pair:
            return False
        conn.execute("DELETE FROM pair_codes WHERE expires <= ?", (now,))
        used = conn.execute(
            "DELETE FROM pair_codes WHERE code_hash = ? AND expires > ?", (_hash(pair), now)
        ).rowcount
        if used == 1:
            return True  # the caller commits this with the approval
        conn.commit()
        return False

    def mint_pairing(self) -> str:
        code = secrets.token_urlsafe(16)
        now = self._clock()
        conn = store.connect(self._db)
        try:
            conn.execute("DELETE FROM pair_codes WHERE expires <= ?", (now,))
            conn.execute(
                "INSERT INTO pair_codes (code_hash, expires) VALUES (?, ?)",
                (_hash(code), now + PAIR_TTL_SECONDS),
            )
            conn.commit()
        finally:
            conn.close()
        return code

    def _drop_memory(self, ids: list[str]) -> None:
        super()._drop_memory(ids)
        self._ids.difference_update(ids)

    # -- one record per phone ----------------------------------------------

    def replace(
        self, new_id: str, secrets: list[bytes],
        claims: Iterable[tuple[str, str | None]] = (),
    ) -> int:
        """See `MachineGate.replace`."""
        hashes = {_hash(secret) for secret in secrets}
        lock = termlock.TerminalLock(self._machine.dir, self._machine.id)
        conn = store.connect(self._db)
        try:
            with self._lock:
                conn.execute("BEGIN IMMEDIATE")
                # Read inside the write: a phone forgotten meanwhile must not
                # take its old records along.
                if conn.execute(
                    "SELECT 1 FROM devices WHERE id = ? AND kind = ? AND state = ?",
                    (new_id, OWNER, ALLOWED),
                ).fetchone() is None:
                    raise KeyError(new_id)
                marks = ",".join("?" * len(hashes))
                found = conn.execute(
                    "SELECT id FROM devices WHERE kind = ? AND id != ?"
                    f" AND secret_hash IN ({marks})",
                    (OWNER, new_id, *hashes),
                )
                ids = [r["id"] for r in found]
                if not ids:
                    return 0
                for old in ids:
                    # Before the commit: should that fail, the phone has too
                    # few guesses left rather than too many.
                    # (A try under way elsewhere may land on the old record after
                    # this: about one guess per scan, accepted.)
                    lock.ledger.carry(lock.key(old), lock.key(new_id))
                    conn.execute(
                        "UPDATE push_tokens SET device_id = ? WHERE device_id = ?", (new_id, old)
                    )
                    conn.execute("DELETE FROM devices WHERE id = ?", (old,))
                for token, device_id in claims:
                    if device_id in ids:
                        claim_push_token(conn, token, new_id)
                self._changed(conn)
                conn.commit()
                self._drop_memory(ids)
                self._version += 1
        finally:
            conn.close()
        self._announce_forgotten(ids)
        return len(ids)

    # -- the shared list ---------------------------------------------------

    def list(self) -> list[dict]:
        """One phone can hold a record per repo, so allowed records with the
        same name and user agent are one entry: the newest, with when and
        where any of them was last seen. Name and user agent are the
        device's own claim, so a waiting record is never folded in."""
        entries: list[dict] = []
        groups: dict[tuple[str, str], dict] = {}
        for row in super().list():  # newest first
            row["count"] = 1
            row["ids"] = [row["id"]]
            if row["state"] == ALLOWED:
                key = (row["name"], row["user_agent"])
                entry = groups.setdefault(key, row)
                if entry is not row:
                    entry["count"] += 1
                    entry["ids"].append(row["id"])
                    if _epoch(row["last_seen"]) > _epoch(entry["last_seen"]):
                        entry["last_seen"] = row["last_seen"]
                        entry["last_ip"] = row["last_ip"]
                    continue
            entries.append(row)
        return entries

    def ids(self) -> set[str]:
        conn = store.connect(self._db)
        try:
            return {r["id"] for r in conn.execute("SELECT id FROM devices")}
        finally:
            conn.close()

    def sync(self) -> None:
        """Catch up with other processes: cut the streams of devices they
        denied, and treat those they forgot as if forgotten here."""
        conn = store.connect(self._db)
        try:
            # Read under the lock `track` and `check` hold: a stream tracked
            # before this is looked at below, and one tracked after reads
            # its device's state later than we do.
            with self._lock:
                states = {
                    r["id"]: r["state"] for r in conn.execute("SELECT id, state FROM devices")
                }
                gone = [
                    i for i in {*self._ids, *self._seen, *self._streams} if i not in states
                ]
                cut = [i for i in self._streams if states.get(i, ALLOWED) != ALLOWED]
                self._drop_memory(gone)
                self._ids = set(states)
        finally:
            conn.close()
        for device_id in cut:
            self.close_streams(device_id)
        self._announce_forgotten(gone)


class MachineGate:
    """`DeviceGate`'s interface over the machine's owner devices and one
    repo's tester and probe devices. `repo_db=None` is the manager, which has
    no repo and admits owners only.

    Import the repo's old owner devices (`Machine.import_repo`) before
    building this: it starts by dropping the push tokens of devices that
    exist in neither database.
    """

    def __init__(
        self,
        machine: Machine,
        repo_db: Path | None,
        clock: Callable[[], float] = time.time,
    ):
        self._machine = machine
        self._owner = _OwnerGate(machine, clock)
        self._repo_db = None if repo_db is None else Path(repo_db)
        self._repo = None if repo_db is None else DeviceGate(self._repo_db, clock=clock)
        self._gates = [g for g in (self._owner, self._repo) if g is not None]
        self._poll_lock = threading.Lock()
        self._polled: int | None = None  # the change counter `poll` is up to
        self.poll()

    def set_on_waiting(self, callback: Callable[[dict], None] | None) -> None:
        for gate in self._gates:
            gate.set_on_waiting(callback)

    def set_on_forget(self, callback: Callable[[str], None] | None) -> None:
        """As on `DeviceGate`; also called, from `poll`, for a device another
        process forgot."""
        for gate in self._gates:
            gate.set_on_forget(callback)

    # -- which gate --------------------------------------------------------

    def _gate_of_kind(self, kind: str) -> DeviceGate | None:
        return self._owner if kind == OWNER else self._repo

    def _gate_of(self, device_id: str) -> DeviceGate:
        """The gate holding this id. An unknown id goes to the owner gate,
        which refuses it. That includes the owner rows a repo's database
        still has from before the move: they count for nothing."""
        if self._repo is None:
            return self._owner
        if self._has_row(self._machine.db, "id = ?", device_id):
            return self._owner
        if self._has_row(self._repo_db, "id = ? AND kind != ?", device_id, OWNER):
            return self._repo
        return self._owner

    @staticmethod
    def _has_row(db: Path, where: str, *values: str) -> bool:
        conn = store.connect(db)
        try:
            found = conn.execute(f"SELECT 1 FROM devices WHERE {where}", values)
            return found.fetchone() is not None
        finally:
            conn.close()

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
        gate = self._gate_of_kind(kind)
        if gate is None:
            return Decision(DENIED, None, None)
        return gate.check(kind, secret, user_agent, ip, pair, may_mint, name_hint)

    def best_known(self, kind: str, presented: list[bytes]) -> int | None:
        gate = self._gate_of_kind(kind)
        return None if gate is None else gate.best_known(kind, presented)

    def mint_pairing(self) -> str:
        """A code any process on the machine accepts, once."""
        return self._owner.mint_pairing()

    # -- records -----------------------------------------------------------

    def list(self) -> list[dict]:
        """Newest first. `ids` are the records an entry stands for, its own
        `id` first, and `count` is how many."""
        rows = self._owner.list()
        if self._repo is not None:
            rows += [
                {**r, "count": 1, "ids": [r["id"]]}
                for r in self._repo.list() if r["kind"] != OWNER
            ]
        return sorted(rows, key=lambda r: _epoch(r["created_at"]), reverse=True)

    def owner_ids(self) -> set[str]:
        """The id of every owner device record, whatever its state."""
        return self._owner.ids()

    def returns(self, since: float) -> list[dict]:
        """Devices that came back to this process, newest first."""
        found = [r for gate in self._gates for r in gate.returns(since)]
        return sorted(found, key=lambda r: r["at"], reverse=True)

    def allow(self, device_id: str, name: str) -> dict:
        return self._gate_of(device_id).allow(device_id, name)

    def deny(self, device_id: str) -> dict:
        return self._gate_of(device_id).deny(device_id)

    def forget(self, device_id: str) -> None:
        self._gate_of(device_id).forget(device_id)
        self._drop_orphaned_push_tokens()

    def forget_kind(self, kind: str, keep: str | None = None) -> int:
        """Forget every device of a kind except `keep` (the one asking)."""
        gate = self._gate_of_kind(kind)
        if gate is None:
            return 0
        removed = gate.forget_kind(kind, keep)
        self._drop_orphaned_push_tokens()
        return removed

    def replace(
        self, new_id: str, secrets: list[bytes],
        claims: Iterable[tuple[str, str | None]] = (),
    ) -> int:
        """Make one phone one device: remove the owner records with these
        secrets, for the allowed one `new_id`; how many there were. KeyError
        if that is not an allowed owner device.

        Not a Forget: it touches no record that only looks the same, and a
        repo imported later still brings its devices as they were. Wrong
        password tries carry over, so a new scan buys no new guesses.

        Its push tokens move to `new_id` in the same write. `claims` are the
        repos' own, as `push.repo_claims` finds them: the machine takes over
        those of the removed records, which each repo's server then drops.
        So the phone keeps buzzing, from every repo, before it registers here.
        """
        replaced = self._owner.replace(new_id, secrets, claims)
        self._drop_orphaned_push_tokens()
        return replaced

    def fingerprint(self) -> str:
        """Changes whenever the list or the returns change, here or in
        another process."""
        own = [gate.fingerprint() for gate in self._gates]
        return "-".join([str(self._machine.changes()), *own])

    # -- open streams ------------------------------------------------------

    def track(self, device_id: str, closer: Callable[[], None]) -> Callable[[], None]:
        return self._gate_of(device_id).track(device_id, closer)

    def close_streams(self, device_id: str) -> None:
        for gate in self._gates:
            gate.close_streams(device_id)

    # -- keeping up with other processes -----------------------------------

    def poll(self) -> None:
        """Act on owner changes made by other processes. Safe on a worker
        thread while requests run; does nothing until the counter moves."""
        with self._poll_lock:
            # Counter first: a change landing after this read moves it again,
            # so the next poll sees it. Kept only once all is done, so a poll
            # that fails is done again.
            changes = self._machine.changes()
            if changes == self._polled:
                return
            self._owner.sync()
            self._drop_orphaned_push_tokens()
            self._polled = changes

    async def watch(self, seconds: float = 1.0) -> None:
        """Poll until cancelled."""
        while True:
            await asyncio.sleep(seconds)
            try:
                await asyncio.to_thread(self.poll)
            except Exception:
                log.exception("checking for device changes failed; trying again")

    def _drop_orphaned_push_tokens(self) -> None:
        """Delete this repo's push tokens whose device no longer exists."""
        if self._repo_db is None:
            return
        conn = store.connect(self._repo_db)
        try:
            # Tokens first, owner devices second. The other way round, a
            # phone let in between the two reads would look like it does not
            # exist and lose the token it just registered.
            claimed = {
                r["device_id"] for r in conn.execute(
                    "SELECT device_id FROM push_tokens WHERE device_id IS NOT NULL"
                    " AND device_id NOT IN (SELECT id FROM devices WHERE kind != ?)",
                    (OWNER,),
                )
            }
            orphans = claimed - self._owner.ids() if claimed else set()
            if orphans:
                conn.executemany(
                    "DELETE FROM push_tokens WHERE device_id = ?", [(i,) for i in orphans]
                )
                conn.commit()
        finally:
            conn.close()
