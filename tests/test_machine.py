"""Machine-wide state shared by every eyeball process (eyeball.machine)."""

import hashlib
import multiprocessing
import sqlite3
import stat
from concurrent.futures import ThreadPoolExecutor

import pytest

from eyeball import config, store
from eyeball.errors import ValidationError
from eyeball.machine import Machine
from eyeball.termlock import PER_DEVICE_LIMIT, TerminalLock


def _add_device(conn, device_id, name, kind, state):
    conn.execute(
        "INSERT INTO devices (id, name, kind, state, secret_hash, user_agent,"
        " first_ip, last_ip, created_at, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (device_id, name, kind, state, hashlib.sha256(device_id.encode()).hexdigest(),
         "UA " + name, "10.0.0.5", "10.0.0.6", "2026-01-01T00:00:00+00:00",
         "2026-01-02T00:00:00+00:00"),
    )


def _make_repo(root):
    d = root / ".eyeball"
    d.mkdir(parents=True)
    store.init_db(config.db_path(d))
    conn = store.connect(config.db_path(d))
    _add_device(conn, "aaa", "Phone", "owner", "allowed")
    _add_device(conn, "bbb", "Old laptop", "owner", "denied")
    _add_device(conn, "ccc", "Tester tablet", "tester", "allowed")
    conn.commit()
    conn.close()
    return d


@pytest.fixture
def repo_with_devices(tmp_path):
    return _make_repo(tmp_path / "repo")


def rows(path):
    conn = store.connect(path)
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM devices ORDER BY id")]
    finally:
        conn.close()


def states(m):
    return {r["name"]: r["state"] for r in rows(m.db)}


def _mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_two_instances_share_one_token_and_id():
    a, b = Machine(), Machine()
    assert a.token() == b.token() and a.id == b.id
    assert _mode(a.dir / "remote_token") == 0o600
    assert _mode(a.dir / "machine_id") == 0o600
    assert _mode(a.db) == 0o600


def test_the_directory_is_private_even_if_it_already_existed(tmp_path):
    d = tmp_path / "shared"
    d.mkdir(mode=0o755)
    Machine(d).token()
    assert _mode(d) == 0o700
    assert not list(d.glob("*.tmp"))


def test_parallel_first_use_agrees_on_one_token():
    with ThreadPoolExecutor(16) as pool:
        assert len(set(pool.map(lambda _: Machine().token(), range(16)))) == 1


def test_parallel_first_use_agrees_on_one_id():
    with ThreadPoolExecutor(16) as pool:
        assert len(set(pool.map(lambda _: Machine().id, range(16)))) == 1


@pytest.mark.parametrize("name", ["remote_token", "machine_id"])
def test_an_emptied_file_is_replaced_not_accepted(name):
    a = Machine()
    a.token()
    (a.dir / name).write_text("")
    b = Machine()
    assert b.token() and b.id
    assert (b.dir / name).read_text().strip()


def _first_reads(dirs, barrier, results):
    """One process of the race: read every machine's id and token."""
    seen = []
    for d in dirs:
        barrier.wait(timeout=30)
        m = Machine(d)
        seen.append((m.id, m.token()))
    results.put(seen)


def test_processes_repairing_emptied_files_agree_on_one_value(tmp_path):
    dirs = [tmp_path / f"machine{i}" for i in range(20)]
    for d in dirs:
        Machine(d).token()
        (d / "machine_id").write_text("")
        (d / "remote_token").write_text("")
    ctx = multiprocessing.get_context("spawn")
    barrier, results = ctx.Barrier(8), ctx.Queue()
    workers = [ctx.Process(target=_first_reads, args=(dirs, barrier, results)) for _ in range(8)]
    for w in workers:
        w.start()
    try:
        seen = [results.get(timeout=60) for _ in workers]
    finally:
        for w in workers:
            w.join(timeout=10)
            w.kill()
    split_ids = [i for i in range(len(dirs)) if len({s[i][0] for s in seen}) != 1]
    split_tokens = [i for i in range(len(dirs)) if len({s[i][1] for s in seen}) != 1]
    assert (split_ids, split_tokens) == ([], [])


def test_rotation_is_seen_by_the_other_instance():
    a, b = Machine(), Machine()
    old = b.token()
    before = b.changes()
    assert b.legacy_allowed()
    new = a.rotate_token()
    assert new != old and b.token() == new
    assert b.changes() > before and not b.legacy_allowed()
    assert _mode(a.dir / "remote_token") == 0o600


def test_bump_counts_and_leaves_legacy_tokens_alone():
    a, b = Machine(), Machine()
    a.bump()
    a.bump(owner_changed=True)
    assert b.changes() == 2 and b.legacy_allowed()


def test_import_copies_owner_rows_once(repo_with_devices):
    m = Machine()
    assert m.import_repo(repo_with_devices) == 2
    assert m.import_repo(repo_with_devices) == 0
    assert states(m) == {"Phone": "allowed", "Old laptop": "denied"}
    source = rows(config.db_path(repo_with_devices))
    assert rows(m.db) == [r for r in source if r["kind"] == "owner"]
    assert len(source) == 3   # the repo keeps its rows


def test_a_removed_device_is_not_brought_back_by_a_second_import(repo_with_devices):
    m = Machine()
    m.import_repo(repo_with_devices)
    conn = store.connect(m.db)
    conn.execute("DELETE FROM devices")
    conn.commit()
    conn.close()
    assert Machine().import_repo(repo_with_devices) == 0
    assert states(m) == {}


def test_parallel_imports_copy_once(repo_with_devices):
    Machine()
    with ThreadPoolExecutor(8) as pool:
        copied = list(pool.map(lambda _: Machine().import_repo(repo_with_devices), range(8)))
    assert sorted(copied) == [0] * 7 + [2]


def test_import_after_an_owner_change_arrives_pending(repo_with_devices):
    m = Machine()
    m.bump(owner_changed=True)
    m.import_repo(repo_with_devices)
    assert states(m) == {"Phone": "pending", "Old laptop": "denied"}


def test_import_after_a_rotation_arrives_pending(repo_with_devices):
    m = Machine()
    m.rotate_token()
    m.import_repo(repo_with_devices)
    assert states(m) == {"Phone": "pending", "Old laptop": "denied"}


def test_an_import_that_copies_rows_bumps_the_counter(repo_with_devices):
    m = Machine()
    m.import_repo(repo_with_devices)
    assert m.changes() == 1


def test_import_carries_a_lockout(repo_with_devices):
    m = Machine()
    old = TerminalLock(m.dir, config.server_id(repo_with_devices))
    for _ in range(PER_DEVICE_LIMIT):
        old.ledger.record_failure(old.key("aaa"))
    m.import_repo(repo_with_devices)
    new = TerminalLock(m.dir, m.id)
    assert new.ledger.is_locked_out(new.key("aaa"))
    assert not new.ledger.is_locked_out(new.key("bbb"))


def test_import_never_lowers_a_machine_count(repo_with_devices):
    m = Machine()
    lock = TerminalLock(m.dir, m.id)
    for _ in range(PER_DEVICE_LIMIT):
        lock.ledger.record_failure(lock.key("aaa"))
    old = TerminalLock(m.dir, config.server_id(repo_with_devices))
    old.ledger.record_failure(old.key("aaa"))
    m.import_repo(repo_with_devices)
    assert lock.ledger.is_locked_out(lock.key("aaa"))


def test_a_missing_database_imports_nothing_and_is_tried_again(tmp_path):
    m = Machine()
    d = tmp_path / "late" / ".eyeball"
    d.mkdir(parents=True)
    assert m.import_repo(d) == 0
    assert not config.db_path(d).exists()
    d.rmdir()
    assert m.import_repo(_make_repo(tmp_path / "late")) == 2


def test_a_database_without_a_devices_table_imports_nothing(tmp_path):
    d = tmp_path / "old" / ".eyeball"
    d.mkdir(parents=True)
    sqlite3.connect(config.db_path(d)).close()
    assert Machine().import_repo(d) == 0


# -- push tokens -----------------------------------------------------------

PHONE_A, PHONE_B = "ExponentPushToken[aaa]", "ExponentPushToken[bbb]"
# What 0.2.1 makes, word for word.
SCHEMA_021 = (
    """
CREATE TABLE IF NOT EXISTS devices (
  id          TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  kind        TEXT NOT NULL,
  state       TEXT NOT NULL,
  secret_hash TEXT NOT NULL UNIQUE,
  user_agent  TEXT NOT NULL DEFAULT '',
  first_ip    TEXT NOT NULL DEFAULT '',
  last_ip     TEXT NOT NULL DEFAULT '',
  created_at  TEXT NOT NULL,
  last_seen   TEXT NOT NULL
)
""",
    "CREATE TABLE IF NOT EXISTS pair_codes (code_hash TEXT PRIMARY KEY, expires REAL)",
    "CREATE TABLE IF NOT EXISTS imported (server_id TEXT PRIMARY KEY, at TEXT)",
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)",
)


def _made_by_021(d):
    d.mkdir(exist_ok=True)
    conn = store.connect(d / "host.sqlite")
    for statement in SCHEMA_021:
        conn.execute(statement)
    _add_device(conn, "aaa", "Phone", "owner", "allowed")
    conn.commit()
    conn.close()
    return d


def _register_at_once(dirs, barrier, results, token):
    try:
        for d in dirs:
            barrier.wait(timeout=30)
            Machine(d).add_push_token(token, "aaa")
        results.put(None)
    except Exception as exc:
        results.put(repr(exc))


def test_a_database_of_021_gains_the_table_with_processes_starting_at_once(tmp_path):
    dirs = [_made_by_021(tmp_path / f"machine{i}") for i in range(20)]
    ctx = multiprocessing.get_context("spawn")
    barrier, results = ctx.Barrier(4), ctx.Queue()
    names = [f"ExponentPushToken[{i}]" for i in range(4)]
    workers = [
        ctx.Process(target=_register_at_once, args=(dirs, barrier, results, n)) for n in names
    ]
    for w in workers:
        w.start()
    try:
        failures = [results.get(timeout=60) for _ in workers]
    finally:
        for w in workers:
            w.join(timeout=10)
            w.kill()
    assert failures == [None] * 4
    for d in dirs:
        assert sorted(Machine(d).push_tokens({"aaa"})) == names
        assert [r["name"] for r in rows(d / "host.sqlite")] == ["Phone"]


def test_a_damaged_database_does_not_stop_the_start(caplog):
    """A manager only this computer reaches never opens it."""
    first = Machine()
    for path in first.dir.glob("host.sqlite*"):
        path.write_bytes(b"not a database" * 100)
    damaged = first.db.read_bytes()
    assert Machine().id == first.id
    [record] = caplog.records
    assert record.levelname == "WARNING" and record.exc_info is None
    assert first.db.read_bytes() == damaged


def test_an_upgrade_that_failed_is_made_up_for_at_the_next_start(tmp_path, monkeypatch):
    d = _made_by_021(tmp_path / "machine")
    with monkeypatch.context() as mp:
        mp.setattr("eyeball.machine._PUSH_TABLE", "CREATE TABLE nonsense")
        m = Machine(d)
    assert m.allowed_owners() == {"aaa"}
    Machine(d).add_push_token(PHONE_A, "aaa")
    assert m.push_tokens({"aaa"}) == [PHONE_A]


def _machine_with(*devices):
    m = Machine()
    conn = store.connect(m.db)
    for device_id, kind, state in devices:
        _add_device(conn, device_id, device_id, kind, state)
    conn.commit()
    conn.close()
    return m


def test_only_an_allowed_owner_device_registers_a_push_token():
    m = _machine_with(("in", "owner", "allowed"), ("asks", "owner", "pending"),
                      ("out", "owner", "denied"), ("tester", "tester", "allowed"))
    m.add_push_token(PHONE_A, "in")
    for device_id in ("asks", "out", "tester", "nobody"):
        with pytest.raises(KeyError):
            m.add_push_token(PHONE_A, device_id)
    with pytest.raises(ValidationError):
        m.add_push_token("not a token", "in")
    assert m.allowed_owners() == {"in"}
    assert m.push_tokens({"in"}) == [PHONE_A]
    assert m.push_tokens({"nobody"}) == []


def test_a_push_token_belongs_to_the_device_that_registered_it_last():
    m = _machine_with(("one", "owner", "allowed"), ("two", "owner", "allowed"))
    m.add_push_token(PHONE_A, "one")
    m.add_push_token(PHONE_B, "one")
    m.add_push_token(PHONE_A, "two")
    assert m.push_tokens({"one"}) == [PHONE_B]
    assert m.push_tokens({"one", "two"}) == [PHONE_A, PHONE_B]
    m.remove_push_token(PHONE_A)
    m.remove_push_token(PHONE_A)  # an unknown one is no error
    assert m.push_tokens({"one", "two"}) == [PHONE_B]
