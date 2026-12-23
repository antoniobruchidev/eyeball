"""Owner devices approved once per machine (eyeball.machinegate).

Separate processes are modelled as separate gates, each with its own
`Machine`, on the one config directory conftest points everything at.
"""

import asyncio
import sqlite3
import threading

import pytest

from eyeball import config, store
from eyeball.devices import ALLOWED, DENIED, PENDING, PENDING_CAP, DeviceGate
from eyeball.machine import Machine
from eyeball.machinegate import MachineGate
from eyeball.remoteauth import OWNER, PROBE, TESTER
from eyeball.termlock import PER_DEVICE_LIMIT, TerminalLock

UA = "Mozilla/5.0 (Linux; Android 14) Chrome/120.0.0.0"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def repo(tmp_path):
    """`repo(name)`: the path of that repo's database, made on first use."""

    def make(name):
        db = tmp_path / name / "db.sqlite"
        store.init_db(db)
        return db

    return make


@pytest.fixture
def process(repo, clock):
    """`process(name)`: a new process serving that repo; None is the manager."""
    return lambda name: MachineGate(Machine(), repo(name) if name else None, clock=clock)


@pytest.fixture
def a(process):
    return process("a")


@pytest.fixture
def b(process):
    return process("b")


def knock(gate, kind=OWNER, ip="10.0.0.2", ua=UA, **kw):
    d = gate.check(kind, b"", ua, ip, **kw)
    return d.device["id"], d.new_secret.encode()


def admit(gate, name="Phone", kind=OWNER, ip="10.0.0.2", ua=UA):
    device_id, secret = knock(gate, kind, ip, ua)
    gate.allow(device_id, name)
    return device_id, secret


@pytest.fixture
def patch():
    """Its own MonkeyPatch: undoing the shared one would also undo the
    config-directory redirect and leave a test on the real one."""
    with pytest.MonkeyPatch.context() as mp:
        yield mp


def state(gate, secret, kind=OWNER):
    return gate.check(kind, secret, UA, "10.0.0.2", may_mint=False).state


def owner_changed():
    conn = sqlite3.connect(Machine().db)
    try:
        return conn.execute("SELECT 1 FROM meta WHERE key = 'owner_changed'").fetchone() is not None
    finally:
        conn.close()


def add_token(db, token, device_id):
    conn = store.connect(db)
    try:
        store.add_push_token(conn, f"ExponentPushToken[{token}]", device_id)
    finally:
        conn.close()


def tokens(db):
    conn = store.connect(db)
    try:
        found = conn.execute("SELECT token FROM push_tokens")
        return {r["token"][len("ExponentPushToken["):-1] for r in found}
    finally:
        conn.close()


# -- where a device lives --------------------------------------------------


def test_owner_approval_on_one_repo_holds_on_another(a, b, process):
    device_id, secret = knock(a)
    assert state(b, secret) == PENDING
    b.allow(device_id, "Phone")
    assert state(a, secret) == state(b, secret) == state(process(None), secret) == ALLOWED
    a.deny(device_id)
    assert state(b, secret) == DENIED


def test_tester_approval_stays_in_its_repo(a, b):
    device_id, secret = admit(a, "Tablet", TESTER)
    assert state(a, secret, TESTER) == ALLOWED
    assert b.best_known(TESTER, [secret]) is None
    assert state(b, secret, TESTER) == DENIED
    assert b.list() == []
    with pytest.raises(KeyError):
        b.allow(device_id, "Tablet")
    b.forget(device_id)
    assert [d["id"] for d in a.list()] == [device_id]


def test_the_manager_admits_owners_only(process):
    manager = process(None)
    for kind in (TESTER, PROBE):
        d = manager.check(kind, b"", UA, "10.0.0.2")
        assert (d.state, d.device, d.new_secret) == (DENIED, None, None)
        assert manager.best_known(kind, [b"x"]) is None
        assert manager.forget_kind(kind) == 0
    assert manager.list() == []
    device_id, secret = admit(manager)
    manager.forget(device_id)
    manager.poll()
    assert manager.list() == []


def test_best_known_looks_in_the_right_store(a, b):
    _, owner = admit(a)
    _, waiting = knock(a, ip="10.0.0.3")
    _, tester = admit(a, "Tablet", TESTER)
    assert b.best_known(OWNER, [b"x", tester, waiting, owner]) == 3
    assert a.best_known(TESTER, [owner, tester]) == 1


def test_owner_rows_left_in_a_repo_from_before_the_move_are_ignored(repo, a):
    conn = store.connect(repo("a"))
    conn.execute(
        "INSERT INTO devices (id, name, kind, state, secret_hash, created_at, last_seen)"
        " VALUES ('old', 'Phone', 'owner', 'allowed', 'h', 'x', 'x')"
    )
    conn.commit()
    conn.close()
    assert a.list() == []
    for act in (lambda: a.allow("old", "Phone"), lambda: a.deny("old")):
        with pytest.raises(KeyError):
            act()
    closed = []
    a.track("old", lambda: closed.append(1))
    assert closed == [1]


def test_list_shows_both_kinds_newest_first(a, clock):
    first, _ = knock(a)
    clock.t += 20
    second, _ = knock(a, TESTER)
    clock.t += 20
    third, _ = knock(a, ip="10.0.0.3")
    assert [d["id"] for d in a.list()] == [third, second, first]
    assert {d["count"] for d in a.list()} == {1}
    assert all(d["ids"] == [d["id"]] for d in a.list())
    assert all("secret_hash" not in d for d in a.list())


# -- pairing codes ---------------------------------------------------------


def test_pair_code_minted_by_one_process_works_once_in_another(a, b):
    code = a.mint_pairing().encode()
    # A tester or an unknown code uses nothing up.
    assert b.check(TESTER, b"", UA, "10.0.0.8", pair=code).state == PENDING
    assert b.check(OWNER, b"", UA, "10.0.0.9", pair=b"\xff wrong").state == PENDING
    assert b.check(OWNER, b"", UA, "10.0.0.2", pair=code).state == ALLOWED
    assert a.check(OWNER, b"", UA, "10.0.0.3", pair=code).state == PENDING
    assert b.check(OWNER, b"", UA, "10.0.0.4", pair=code).state == PENDING


def test_pair_code_raced_by_many_processes_admits_one(a, repo, clock):
    code = a.mint_pairing().encode()
    gates = [MachineGate(Machine(), repo("a"), clock=clock) for _ in range(8)]
    barrier, out = threading.Barrier(8), []

    def hit(i):
        barrier.wait()
        out.append(gates[i].check(OWNER, b"", UA, f"10.0.1.{i}", pair=code).state)

    threads = [threading.Thread(target=hit, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(out) == [ALLOWED] + [PENDING] * 7


def test_pair_code_expires(a, b, clock):
    code = a.mint_pairing().encode()
    clock.t += 600
    assert b.check(OWNER, b"", UA, "10.0.0.2", pair=code).state == PENDING


def test_pair_codes_are_stored_hashed_and_expired_ones_removed(a, b, clock):
    def codes():
        conn = sqlite3.connect(Machine().db)
        try:
            return [r[0] for r in conn.execute("SELECT code_hash FROM pair_codes")]
        finally:
            conn.close()

    old = a.mint_pairing()
    (stored,) = codes()
    assert old not in stored
    clock.t += 601
    b.mint_pairing()
    assert len(codes()) == 1 and codes() != [stored]
    clock.t += 601
    a.check(OWNER, b"", UA, "10.0.0.2", pair=b"wrong")
    assert codes() == []


def test_a_waiting_device_with_a_code_is_approved_in_place(a, b):
    device_id, secret = knock(a)
    code = a.mint_pairing().encode()
    d = b.check(OWNER, secret, UA, "10.0.0.2", pair=code, name_hint="Den")
    assert (d.state, d.device["id"], d.device["name"]) == (ALLOWED, device_id, "Den")
    assert state(a, secret) == ALLOWED
    assert a.check(OWNER, b"", UA, "10.0.0.3", pair=code).state == PENDING


@pytest.mark.parametrize("action", ["deny", "forget"])
def test_a_removal_during_pairing_is_not_undone(a, b, patch, action):
    device_id, secret = knock(a)
    code = a.mint_pairing().encode()
    consume = b._owner._consume_pair

    def removed_first(conn, pair, now):
        patch.undo()
        getattr(a, action)(device_id)
        return consume(conn, pair, now)

    patch.setattr(b._owner, "_consume_pair", removed_first)
    d = b.check(OWNER, secret, UA, "10.0.0.2", pair=code)
    if action == "deny":
        assert d.state == DENIED
        # The refused device did not use the code up.
        assert a.check(OWNER, b"", UA, "10.0.0.3", pair=code).state == ALLOWED
    else:  # an unknown device again, whose code is still good
        assert d.state == ALLOWED and d.device["id"] != device_id
        assert [r["id"] for r in a.list()] == [d.device["id"]]


# -- changes made by another process ---------------------------------------


@pytest.mark.parametrize("kind", [OWNER, TESTER])
def test_forget_in_the_same_process_cuts_at_once(a, kind):
    device_id, _ = admit(a, kind=kind)
    closed, forgotten = [], []
    a.set_on_forget(forgotten.append)
    a.track(device_id, lambda: closed.append(1))
    a.forget(device_id)
    a.poll()
    assert closed == [1] and forgotten == [device_id]


def test_forget_from_another_process_cuts_streams_after_poll(a, b):
    device_id, secret = admit(a)
    closed, forgotten = [], []
    b.set_on_forget(forgotten.append)
    b.track(device_id, lambda: closed.append(1))
    b.poll()
    assert closed == [] and forgotten == []
    a.forget(device_id)
    assert state(b, secret) == DENIED
    b.poll()
    b.poll()
    assert closed == [1] and forgotten == [device_id]


def test_deny_from_another_process_cuts_streams_after_poll(a, b):
    device_id, _ = admit(a)
    other, _ = admit(a, "Laptop", ip="10.0.0.3")
    closed, forgotten = [], []
    b.set_on_forget(forgotten.append)
    b.track(device_id, lambda: closed.append("denied"))
    b.track(other, lambda: closed.append("other"))
    a.deny(device_id)
    b.poll()
    b.poll()
    assert closed == ["denied"] and forgotten == []


def test_a_device_that_came_and_went_between_polls_is_still_announced(a, b):
    forgotten = []
    b.set_on_forget(forgotten.append)
    device_id, secret = admit(a)
    state(b, secret)
    a.forget(device_id)
    b.poll()
    assert forgotten == [device_id]


def test_track_after_a_forget_elsewhere_closes_at_once(a, b):
    device_id, secret = admit(a)
    assert state(b, secret) == ALLOWED
    a.forget(device_id)
    b.poll()
    closed = []
    untrack = b.track(device_id, lambda: closed.append(1))
    untrack()
    assert closed == [1]


def test_untrack_and_close_streams(a):
    for kind in (OWNER, TESTER):
        device_id, _ = admit(a, kind=kind)
        closed = []
        a.track(device_id, lambda: closed.append("gone"))()
        a.track(device_id, lambda: closed.append("open"))
        a.close_streams(device_id)
        assert closed == ["open"]


def test_a_forget_that_lands_while_poll_works_is_handled_by_the_next(a, b, patch):
    first, _ = admit(a)
    second, _ = admit(a, "Laptop", ip="10.0.0.3")
    closed = []
    b.track(second, lambda: closed.append(second))
    sweep = b._drop_orphaned_push_tokens

    def forget_meanwhile():
        patch.undo()
        a.forget(second)
        sweep()

    patch.setattr(b, "_drop_orphaned_push_tokens", forget_meanwhile)
    a.forget(first)
    b.poll()
    b.poll()
    assert closed == [second]


def test_a_poll_that_fails_is_done_again(a, b, patch, repo):
    device_id, _ = admit(a)
    add_token(repo("b"), "t", device_id)
    a.forget(device_id)

    def boom():
        raise RuntimeError("locked")

    patch.setattr(b, "_drop_orphaned_push_tokens", boom)
    with pytest.raises(RuntimeError):
        b.poll()
    patch.undo()
    b.poll()
    assert tokens(repo("b")) == set()


def test_poll_reads_no_rows_until_something_changed(a, patch):
    calls = []
    patch.setattr(a._owner, "sync", lambda: calls.append(1))
    a.poll()
    assert calls == []
    Machine().bump()
    a.poll()
    assert calls == [1]


def test_watch_polls_off_the_loop_and_survives_a_failure(a, patch, caplog):
    threads = []

    async def run():
        done, loop = asyncio.Event(), asyncio.get_running_loop()

        def poll():
            threads.append(threading.current_thread())
            if len(threads) == 1:
                raise RuntimeError("boom")
            loop.call_soon_threadsafe(done.set)

        patch.setattr(a, "poll", poll)
        task = asyncio.create_task(a.watch(0.01))
        await asyncio.wait_for(done.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert threading.main_thread() not in threads
    assert "boom" in caplog.text


def test_fingerprint_follows_other_processes(a, b):
    seen = [b.fingerprint()]

    def moved():
        seen.append(b.fingerprint())
        return seen[-1] not in seen[:-1]

    device_id, _ = knock(a)
    assert moved()
    a.allow(device_id, "Phone")
    assert moved()
    a.deny(device_id)
    assert moved()
    a.forget(device_id)
    assert moved()
    knock(b, TESTER)
    assert moved()
    assert not moved()


def test_seeing_a_device_does_not_count_as_a_change(a, b, clock):
    _, secret = admit(a)
    before = Machine().changes()
    clock.t += 61
    state(b, secret)
    assert b.list()[0]["last_seen"] == a.list()[0]["last_seen"] != a.list()[0]["created_at"]
    assert Machine().changes() == before


def test_a_device_busy_on_another_repo_is_not_a_return(a, b, clock):
    device_id, secret = admit(a)
    state(b, secret)
    for _ in range(12):
        clock.t += 61
        state(a, secret)
    state(b, secret)
    assert b.returns(0) == []
    clock.t += 601
    state(b, secret)
    assert [r["device_id"] for r in b.returns(0)] == [device_id]


def test_returns_of_both_kinds_newest_first(a, clock):
    owner_id, owner = admit(a)
    tester_id, tester = admit(a, "Tablet", TESTER)
    clock.t += 601
    state(a, owner)
    clock.t += 1
    state(a, tester, TESTER)
    assert [r["device_id"] for r in a.returns(0)] == [tester_id, owner_id]
    assert [r["device_id"] for r in a.returns(clock.t)] == [tester_id]


def test_on_waiting_fires_only_where_the_device_knocked(a, b):
    heard = []
    a.set_on_waiting(lambda d: heard.append(("a", d["kind"])))
    b.set_on_waiting(lambda d: heard.append(("b", d["kind"])))
    _, secret = knock(a)
    knock(b, TESTER)
    b.poll()
    state(b, secret)
    assert heard == [("a", OWNER), ("b", TESTER)]


def test_the_waiting_list_is_capped_across_processes(a, b):
    for i in range(PENDING_CAP):
        knock([a, b][i % 2], ip=f"10.0.1.{i}")
    assert a.check(OWNER, b"", UA, "10.0.2.1").state == "capped"
    assert b.check(OWNER, b"", UA, "10.0.2.1").state == "capped"


# -- push tokens -----------------------------------------------------------


@pytest.mark.parametrize("how", ["forget", "deny"])
def test_a_device_is_turned_away_also_without_the_table_of_push_tokens(a, how):
    """The upgrade of a database of 0.2.1 only warns when it fails."""
    phone, secret = admit(a)
    conn = sqlite3.connect(Machine().db)
    conn.execute("DROP TABLE push_tokens")
    conn.commit()
    conn.close()
    getattr(a, how)(phone)
    assert state(a, secret) != "allowed"
    assert tokens(Machine().db) == set()  # it is there again


def test_forget_removes_push_tokens_in_every_repo_after_poll(a, b, repo):
    gone, _ = admit(a)
    kept, _ = admit(a, "Laptop", ip="10.0.0.3")
    denied, _ = admit(a, "Old", ip="10.0.0.4")
    tester, _ = admit(b, "Tablet", TESTER)
    for db in (repo("a"), repo("b")):
        add_token(db, "gone", gone)
        add_token(db, "kept", kept)
        add_token(db, "denied", denied)
        add_token(db, "nobody", None)
    add_token(repo("b"), "tester", tester)
    a.deny(denied)
    a.forget(gone)
    assert tokens(repo("a")) == {"kept", "denied", "nobody"}  # its own at once
    b.poll()
    assert tokens(repo("b")) == {"kept", "denied", "nobody", "tester"}


def test_push_tokens_of_a_device_forgotten_while_stopped_go_at_startup(a, process, repo):
    gone, secret = admit(a)
    kept, _ = admit(a, "Laptop", ip="10.0.0.3")
    db = repo("b")
    # The row the repo kept from before the move does not count.
    conn = store.connect(db)
    conn.execute(
        "INSERT INTO devices (id, name, kind, state, secret_hash, created_at, last_seen)"
        " VALUES (?, 'Phone', 'owner', 'allowed', 'h', 'x', 'x')", (gone,)
    )
    conn.commit()
    conn.close()
    add_token(db, "gone", gone)
    add_token(db, "kept", kept)
    add_token(db, "nobody", None)
    a.forget(gone)
    process("b")
    assert tokens(db) == {"kept", "nobody"}


@pytest.mark.parametrize("turn_away", ["forget", "deny"])
def test_a_device_turned_away_loses_its_machine_token_in_the_same_write(a, patch, turn_away):
    machine = Machine()
    gone, _ = admit(a)
    kept, _ = admit(a, "Laptop", ip="10.0.0.3")
    machine.add_push_token("ExponentPushToken[gone]", gone)
    machine.add_push_token("ExponentPushToken[kept]", kept)

    def boom(*args, **kw):
        raise RuntimeError("no bump")

    patch.setattr(a._owner._machine, "bump", boom)
    with pytest.raises(RuntimeError):
        getattr(a, turn_away)(gone)
    assert tokens(machine.db) == {"gone", "kept"}
    patch.undo()
    getattr(a, turn_away)(gone)
    assert tokens(machine.db) == {"kept"}
    a.allow(kept, "Renamed")
    assert tokens(machine.db) == {"kept"}


def test_a_token_registered_during_the_sweep_survives(a, b, repo, patch):
    owner_ids = b._owner.ids

    def paired_meanwhile():
        found = owner_ids()
        new, _ = admit(a)
        add_token(repo("b"), "new", new)
        return found

    patch.setattr(b._owner, "ids", paired_meanwhile)
    b._drop_orphaned_push_tokens()
    add_token(repo("b"), "orphan", "nobody-has-this-id")
    b._drop_orphaned_push_tokens()
    assert tokens(repo("b")) == {"new"}


# -- one phone, several records --------------------------------------------


def test_allowed_rows_of_one_phone_are_one_entry_and_forget_removes_all(a, b, clock):
    old, old_secret = admit(a)
    clock.t += 100
    new, new_secret = admit(b)
    other_name, _ = admit(a, "Laptop", ip="10.0.0.3")
    other_ua, _ = admit(a, ua="Something else")
    clock.t += 100
    a.check(OWNER, old_secret, UA, "10.0.0.77")
    groups = {d["id"]: d for d in b.list()}
    assert {k: d["count"] for k, d in groups.items()} == {new: 2, other_name: 1, other_ua: 1}
    assert {k: d["ids"] for k, d in groups.items()} == {
        new: [new, old], other_name: [other_name], other_ua: [other_ua]}
    assert groups[new]["last_seen"] > groups[other_name]["last_seen"]
    assert groups[new]["last_ip"] == "10.0.0.77"

    closed = []
    for device_id in (old, new):
        a.track(device_id, lambda i=device_id: closed.append(i))
    a.forget(new)
    assert sorted(closed) == sorted([old, new])
    assert state(b, old_secret) == state(b, new_secret) == DENIED
    assert {d["id"] for d in b.list()} == {other_name, other_ua}


def test_deny_acts_on_the_whole_entry(a, b, clock):
    old, old_secret = admit(a)
    clock.t += 100
    new, new_secret = admit(a)
    closed = []
    for device_id in (old, new):
        a.track(device_id, lambda i=device_id: closed.append(i))
    # The older id may be shown elsewhere still; any id of the group works.
    device = a.deny(old)
    assert (device["id"], device["state"]) == (old, DENIED)
    assert sorted(closed) == sorted([old, new])
    assert state(b, old_secret) == state(b, new_secret) == DENIED
    # Denied rows are shown, and forgotten, one by one.
    assert [d["count"] for d in b.list()] == [1, 1]
    b.forget(new)
    assert [d["id"] for d in b.list()] == [old]


def test_the_group_is_the_one_at_the_time_of_the_write(a, b, clock):
    first, _ = admit(a)
    assert a.list()[0]["count"] == 1
    clock.t += 100
    _, late_secret = admit(b)
    a.forget(first)
    assert state(a, late_secret) == DENIED


def test_waiting_rows_are_never_grouped_and_allow_admits_only_one(a, b):
    first, first_secret = knock(a, name_hint="Phone")
    second, second_secret = knock(b, name_hint="Phone")
    assert [d["count"] for d in a.list()] == [1, 1]
    a.allow(first, "Phone")
    assert state(b, first_secret) == ALLOWED
    assert state(b, second_secret) == PENDING
    # Removing the waiting one leaves the allowed one of the same name alone.
    b.deny(second)
    b.forget(second)
    assert state(a, first_secret) == ALLOWED


def test_removing_an_allowed_phone_leaves_a_waiting_lookalike(a):
    first, _ = admit(a)
    second, secret = knock(a, ip="10.0.0.3", name_hint="Phone")
    a.forget(first)
    assert state(a, secret) == PENDING


def test_tester_devices_are_not_grouped(a):
    first, _ = admit(a, kind=TESTER)
    second, secret = admit(a, kind=TESTER, ip="10.0.0.3")
    assert [d["count"] for d in a.list()] == [1, 1]
    a.forget(first)
    assert state(a, secret, TESTER) == ALLOWED


def test_forget_kind_keeps_exactly_one_id(a, b):
    kept, kept_secret = admit(a)
    twin, _ = admit(a, ip="10.0.0.3")  # the same phone, as far as list() can tell
    knock(a, ip="10.0.0.4")
    tester, _ = admit(a, kind=TESTER)
    assert b.forget_kind(OWNER, keep=kept) == 2
    assert {d["id"] for d in a.list()} == {kept, tester}
    assert state(a, kept_secret) == ALLOWED
    assert a.forget_kind(TESTER) == 1
    assert [d["id"] for d in a.list()] == [kept]


# -- the change counter ----------------------------------------------------


def test_allow_deny_forget_bump_owner_changed_only_for_removals(a):
    def bumps(act):
        before = Machine().changes()
        act()
        return Machine().changes() - before

    out = []
    assert bumps(lambda: out.append(knock(a)[0])) == 1
    assert bumps(lambda: a.allow(out[0], "Phone")) == 1
    code = a.mint_pairing().encode()
    assert bumps(lambda: a.check(OWNER, b"", UA, "10.0.0.3", pair=code)) == 1
    tester, _ = admit(a, kind=TESTER)
    assert bumps(lambda: (a.deny(tester), a.forget(tester), a.forget(tester))) == 0
    assert not owner_changed()
    assert bumps(lambda: a.deny(out[0])) == 1
    assert owner_changed()


@pytest.mark.parametrize("act", [
    lambda gate, device_id: gate.forget(device_id),
    lambda gate, device_id: gate.forget_kind(OWNER),
    # Nothing here to remove, but the owner has turned every other device
    # away: one imported later is among them.
    lambda gate, device_id: gate.forget_kind(OWNER, keep=device_id),
])
def test_every_owner_removal_demotes_later_imports(a, act):
    device_id, _ = admit(a)
    assert not owner_changed()
    act(a, device_id)
    assert owner_changed()


def test_a_removal_and_its_bump_are_one_write(a, patch):
    """Else an import, or a crash, between the two could undo the removal."""
    device_id, secret = admit(a)

    def boom(*args, **kw):
        raise RuntimeError("no bump")

    patch.setattr(a._owner._machine, "bump", boom)
    for act in (a.forget, a.deny):
        with pytest.raises(RuntimeError):
            act(device_id)
    patch.undo()
    assert state(a, secret) == ALLOWED


# -- one record per phone --------------------------------------------------


def wrong_tries(device_id, count):
    lock = TerminalLock(Machine().dir, Machine().id)
    for _ in range(count):
        lock.ledger.record_failure(lock.key(device_id))


def tries_left(device_id):
    lock = TerminalLock(Machine().dir, Machine().id)
    return lock.ledger.remaining(lock.key(device_id))


def test_replace_removes_exactly_the_records_with_those_secrets(a, process):
    """Unlike Forget, which takes along what looks the same."""
    old, old_secret = admit(a)
    other, _ = admit(a)
    waiting, waiting_secret = knock(a, ip="10.0.0.3")
    denied, denied_secret = admit(a, "Laptop", ip="10.0.0.4")
    a.deny(denied)
    new, new_secret = admit(a)
    shown = [old_secret, old_secret, waiting_secret, denied_secret, new_secret, b"unknown", b""]
    manager = process(None)
    assert manager.replace(new, shown) == 3
    assert a.owner_ids() == {other, new}
    assert state(a, new_secret) == ALLOWED
    assert manager.replace(new, shown) == 0


def test_replace_moves_the_push_tokens_to_the_new_record(a, process, repo):
    """From the machine and, as `claims`, from the repos: each repo's own
    server deletes those once their record is gone."""
    old, old_secret = admit(a)
    other, _ = admit(a, "Laptop", ip="10.0.0.3")
    new, _ = admit(a)
    machine = Machine()
    machine.add_push_token("ExponentPushToken[here]", old)
    machine.add_push_token("ExponentPushToken[other]", other)
    add_token(repo("a"), "there", old)
    claims = [("ExponentPushToken[there]", old), ("ExponentPushToken[else]", other),
              ("ExponentPushToken[nobody]", None)]
    process(None).replace(new, [old_secret], claims)
    assert sorted(machine.push_tokens({new})) == [
        "ExponentPushToken[here]", "ExponentPushToken[there]"]
    assert machine.push_tokens({other}) == ["ExponentPushToken[other]"]
    a.poll()
    assert tokens(repo("a")) == set()


def test_replace_leaves_testers_alone(a):
    tester, tester_secret = admit(a, "Tablet", TESTER)
    new, _ = admit(a)
    before = Machine().changes()
    assert a.replace(new, [tester_secret]) == 0
    assert state(a, tester_secret, TESTER) == ALLOWED
    assert Machine().changes() == before


def test_replace_lets_a_repo_imported_later_bring_its_devices(process, repo):
    """Forget would make them ask again."""
    manager = process(None)
    _, old_secret = admit(manager)
    new, _ = admit(manager)
    assert manager.replace(new, [old_secret]) == 1
    assert not owner_changed()
    late = DeviceGate(repo("late"))
    row = late.check(OWNER, b"", UA, "10.0.0.2")
    late.allow(row.device["id"], "Phone")
    assert Machine().import_repo(repo("late").parent) == 1
    late_secret = row.new_secret.encode()
    assert state(manager, late_secret) == ALLOWED
    # Which the phone can now replace too, as it kept that secret.
    assert manager.replace(new, [late_secret]) == 1
    assert manager.owner_ids() == {new}


@pytest.mark.parametrize("tries,own,left", [
    ((1, 3), 0, PER_DEVICE_LIMIT - 3),
    ((1, 2), 4, PER_DEVICE_LIMIT - 4),
    ((PER_DEVICE_LIMIT, 1), 0, 0),
    ((0, 0), 0, PER_DEVICE_LIMIT),
])
def test_replace_carries_the_wrong_tries_over(a, process, tries, own, left):
    olds = [admit(a) for _ in tries]
    for (old, _), count in zip(olds, tries):
        wrong_tries(old, count)
    bystander, _ = admit(a)
    wrong_tries(bystander, PER_DEVICE_LIMIT)
    new, _ = admit(a)
    wrong_tries(new, own)
    process(None).replace(new, [secret for _, secret in olds])
    assert tries_left(new) == left


def test_replace_carries_tries_made_before_the_repo_was_moved_here(process, repo):
    db = repo("late")
    late = DeviceGate(db)
    row = late.check(OWNER, b"", UA, "10.0.0.2")
    late.allow(row.device["id"], "Phone")
    lock = TerminalLock(Machine().dir, config.server_id(db.parent))
    for _ in range(PER_DEVICE_LIMIT):
        lock.ledger.record_failure(lock.key(row.device["id"]))
    Machine().import_repo(db.parent)
    manager = process(None)
    new, _ = admit(manager)
    assert manager.replace(new, [row.new_secret.encode()]) == 1
    assert tries_left(new) == 0


@pytest.mark.parametrize("gone", ["pending", "denied", "forgotten", "tester"])
def test_replace_needs_an_allowed_owner_to_replace_them_by(a, gone):
    _, old_secret = admit(a, ip="10.0.0.7")
    if gone == "pending":
        new, _ = knock(a)
    else:
        new, _ = admit(a, "New", TESTER if gone == "tester" else OWNER)
    if gone == "denied":
        a.deny(new)
    if gone == "forgotten":
        a.forget(new)
    with pytest.raises(KeyError):
        a.replace(new, [old_secret])
    assert state(a, old_secret) == ALLOWED


def test_replace_ends_what_the_old_records_had_open(a, b, process):
    old, old_secret = admit(a)
    new, _ = admit(a)
    manager = process(None)
    closed, forgotten = [], []
    for name, gate in (("manager", manager), ("b", b)):
        gate.set_on_forget(lambda i, name=name: forgotten.append((name, i)))
        for i in (old, new):
            gate.track(i, lambda name=name, i=i: closed.append((name, i)))
    manager.replace(new, [old_secret])
    assert closed == forgotten == [("manager", old)]
    b.poll()
    assert closed == forgotten == [("manager", old), ("b", old)]


def test_a_replacement_that_fails_removes_nothing(a, patch):
    olds = [admit(a) for _ in range(2)]
    new, _ = admit(a)
    before = Machine().changes()

    def boom(conn, removal=False):
        raise RuntimeError("disk full")

    patch.setattr(a._owner, "_changed", boom)
    with pytest.raises(RuntimeError):
        a.replace(new, [secret for _, secret in olds])
    patch.undo()
    assert a.owner_ids() == {new, *(i for i, _ in olds)}
    assert Machine().changes() == before
