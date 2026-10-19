import json
import os
import stat
import threading
import uuid

import pytest

from eyeball import commandstore
from eyeball.commandstore import CommandStore, history_root


def cid():
    return str(uuid.uuid4())


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        self.t += 10
        return self.t


def make(tmp_path, budget=10_000, running=set, clock=None):
    box = [budget]
    store = CommandStore(tmp_path / "commands", lambda: box[0], running=running,
                         clock=clock or Clock())
    store.set_budget = lambda n: box.__setitem__(0, n)
    return store


def run(store, conv, task, data=b"x", t=1.0):
    store.begin(conv, task, "echo", ["echo"], t)
    ok = store.append(conv, task, data)
    store.finish(conv, task, {"state": "ok", "exit_code": 0, "duration": 0.1, "not_saved_bytes": 0})
    return ok


def test_files_and_dirs_are_private_from_creation(tmp_path):
    old = os.umask(0)
    try:
        s = make(tmp_path)
        c = cid()
        run(s, c, "abc", b"hi")
    finally:
        os.umask(old)
    mode = lambda p: stat.S_IMODE(p.stat().st_mode)
    assert mode(tmp_path / "commands") == 0o700
    assert mode(tmp_path / "commands" / c) == 0o700
    for name in ("meta.json", "abc.json", "abc.log"):
        assert mode(tmp_path / "commands" / c / name) == 0o600


def test_history_root_disambiguates_same_named_repos(tmp_path):
    roots = []
    for parent in ("a", "b"):
        d = tmp_path / parent / "app" / ".eyeball"
        d.mkdir(parents=True)
        roots.append(history_root(d, home=tmp_path / "home"))
    assert roots[0] != roots[1]
    assert roots[0].name == "commands"
    assert roots[0].parent.name.startswith("app-")


def test_cap_stops_saving_and_counts_the_rest(tmp_path, monkeypatch):
    monkeypatch.setattr(commandstore, "COMMAND_CAP_BYTES", 10)
    s, c = make(tmp_path), cid()
    s.begin(c, "t1", "yes", ["yes"], 1.0)
    assert s.append(c, "t1", b"x" * 8) is True
    assert s.append(c, "t1", b"x" * 8) is False
    s.finish(c, "t1", {"state": "ok", "exit_code": 0, "duration": 1.0, "not_saved_bytes": 0})
    cmd = s.commands(c)[0]
    assert cmd["not_saved_bytes"] == 6
    assert cmd["output"] == "x" * 10


def test_finish_adds_the_callers_unsaved_bytes_to_its_own(tmp_path, monkeypatch):
    # R12: the watcher reports bytes it never read; the store counts the
    # bytes it refused. Both were not saved, so the record is their sum.
    monkeypatch.setattr(commandstore, "COMMAND_CAP_BYTES", 10)
    s, c = make(tmp_path), cid()
    s.begin(c, "t1", "yes", ["yes"], 1.0)
    s.append(c, "t1", b"x" * 16)
    s.finish(c, "t1", {"state": "finished", "exit_code": None, "duration": 1.0,
                       "not_saved_bytes": 100})
    assert s.commands(c)[0]["not_saved_bytes"] == 106


def test_enforce_evicts_least_recently_active_unkept_first(tmp_path):
    s = make(tmp_path)
    old, kept, mid = cid(), cid(), cid()
    run(s, old, "a", b"x" * 100)
    run(s, kept, "a", b"x" * 100)
    s.set_keep(kept, True)
    run(s, mid, "a", b"x" * 100)
    s.set_budget(250)
    assert s.enforce(set()) == [old]
    ids = {c["id"] for c in s.conversations()}
    assert ids == {kept, mid}


def test_enforce_never_evicts_running(tmp_path):
    s = make(tmp_path)
    a, b = cid(), cid()
    run(s, a, "a", b"x" * 100)
    run(s, b, "a", b"x" * 100)
    s.set_budget(150)
    assert s.enforce({a}) == [b]
    assert [c["id"] for c in s.conversations()] == [a]


def test_kept_count_and_full_of_kept_refuses_saving(tmp_path):
    s = make(tmp_path, budget=100)
    a = cid()
    run(s, a, "a", b"x" * 100)
    s.set_keep(a, True)
    s.begin(a, "b", "echo", [], 2.0)
    assert s.append(a, "b", b"more") is False
    assert [c["id"] for c in s.conversations()] == [a]
    assert s.commands(a)[0]["output"] == "x" * 100
    assert s.usage()["saving"] is False


def test_saving_stays_true_while_something_is_evictable(tmp_path):
    s = make(tmp_path, budget=100)
    run(s, cid(), "a", b"x" * 100)
    assert s.usage()["saving"] is True


def test_append_evicts_old_conversations_to_make_room(tmp_path):
    s = make(tmp_path, budget=150)
    old, new = cid(), cid()
    run(s, old, "a", b"x" * 100)
    s.begin(new, "a", "echo", [], 2.0)
    assert s.append(new, "a", b"y" * 100) is True
    assert [c["id"] for c in s.conversations()] == [new]


def test_clear_spares_kept_and_running(tmp_path):
    s = make(tmp_path)
    a, b, c, d = cid(), cid(), cid(), cid()
    for x in (a, b, c, d):
        run(s, x, "t", b"x")
    s.set_keep(b, True)
    assert sorted(s.clear({c})) == sorted([a, d])
    assert {x["id"] for x in s.conversations()} == {b, c}


def test_usage_warns_at_75_percent(tmp_path):
    s = make(tmp_path, budget=100)
    c = cid()
    s.begin(c, "t", "echo", [], 1.0)
    s.append(c, "t", b"x" * 74)
    assert s.usage() == {"bytes": 74, "budget": 100, "warn": False, "saving": True,
                         "kept_bytes": 0}
    s.append(c, "t", b"x")
    assert s.usage()["warn"] is True


def test_resumed_conversation_appends_and_refreshes_last_active(tmp_path):
    s = make(tmp_path)
    a, b = cid(), cid()
    run(s, a, "t1", b"one")
    run(s, b, "t1", b"two")
    first = {x["id"]: x["last_active"] for x in s.conversations()}
    run(s, a, "t2", b"three")
    got = {x["id"]: x for x in s.conversations()}
    assert got[a]["last_active"] > first[a]
    assert got[a]["commands"] == 2 and got[a]["bytes"] == 8
    assert [x["id"] for x in s.conversations()] == [a, b]


def test_keep_survives_a_new_store_over_the_same_root(tmp_path):
    s = make(tmp_path)
    a = cid()
    run(s, a, "t", b"x")
    s.set_keep(a, True)
    again = make(tmp_path)
    assert again.conversations()[0]["keep"] is True
    again.set_keep(a, False)
    assert make(tmp_path).conversations()[0]["keep"] is False


def test_output_is_decoded_with_replacement(tmp_path):
    s, a = make(tmp_path), cid()
    run(s, a, "t", b"ok \xff")
    assert s.commands(a)[0]["output"] == "ok �"


def test_bad_ids_are_rejected(tmp_path):
    import pytest
    s = make(tmp_path)
    with pytest.raises(ValueError):
        s.begin("../../etc", "t", "x", [], 1.0)
    with pytest.raises(ValueError):
        s.begin(cid(), "../x", "x", [], 1.0)
    with pytest.raises(ValueError):
        s.append(cid(), "a.b", b"x")
    with pytest.raises(ValueError):
        s.commands("nope")
    assert not (tmp_path / "etc").exists()


def test_writing_conversation_survives_a_tight_budget(tmp_path):
    s = make(tmp_path, budget=100)
    old, new = cid(), cid()
    run(s, old, "a", b"x" * 60)
    s.begin(new, "a", "echo", [], 2.0)
    for _ in range(3):
        s.append(new, "a", b"y" * 30)
    assert [c["id"] for c in s.conversations()] == [new]
    assert s.commands(new)[0]["output"] == "y" * 90


def test_open_command_protects_its_conversation_from_enforce(tmp_path):
    s = make(tmp_path)
    a = cid()
    s.begin(a, "t", "sleep", [], 1.0)
    s.append(a, "t", b"x" * 50)
    s.set_budget(10)
    assert s.enforce(set()) == []
    assert s.clear(set()) == []


def test_cap_limited_append_evicts_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(commandstore, "COMMAND_CAP_BYTES", 10)
    s = make(tmp_path, budget=30)
    old, new = cid(), cid()
    run(s, old, "a", b"x" * 20)
    s.begin(new, "a", "yes", [], 2.0)
    assert s.append(new, "a", b"y" * 10) is True
    assert s.append(new, "a", b"y" * 5) is False
    assert {c["id"] for c in s.conversations()} == {old, new}


def test_task_ids_may_contain_underscore_and_dash(tmp_path):
    s, a = make(tmp_path), cid()
    assert run(s, a, "b_1-x", b"x")


def test_saving_resumes_after_unkeep_frees_an_evictable(tmp_path):
    s = make(tmp_path, budget=100)
    a = cid()
    run(s, a, "a", b"x" * 100)
    s.set_keep(a, True)
    assert s.usage()["saving"] is False
    s.set_keep(a, False)
    assert s.usage()["saving"] is True
    b = cid()
    s.begin(b, "a", "echo", [], 2.0)
    assert s.append(b, "a", b"z" * 10) is True
    assert [c["id"] for c in s.conversations()] == [b]


def test_append_honours_the_running_callback(tmp_path):
    a, b = cid(), cid()
    s = make(tmp_path, budget=100, running=lambda: {a})
    run(s, a, "a", b"x" * 100)
    s.begin(b, "a", "echo", [], 2.0)
    assert s.append(b, "a", b"y" * 10) is False
    assert {c["id"] for c in s.conversations()} == {a, b}


def test_saving_false_when_full_of_running_only(tmp_path):
    a = cid()
    s = make(tmp_path, budget=100, running=lambda: {a})
    run(s, a, "a", b"x" * 100)
    assert s.usage()["saving"] is False


def test_usage_can_take_the_running_set_as_data(tmp_path):
    # R15: the snapshot's disk half runs in a thread and must not call back
    # into the watcher, so it hands usage() the running set it copied.
    def no_callback():
        raise AssertionError("the running callback was called")

    s = make(tmp_path, budget=100, running=no_callback)
    a = cid()
    run(s, a, "a", b"x" * 100)
    assert s.usage(running={a})["saving"] is False
    assert s.usage(running=set())["saving"] is True


# -- final review fixes ---------------------------------------------------


def test_history_root_is_named_after_the_repo_folder_not_the_tab_label(tmp_path):
    # Finding 11: renaming the tab must not orphan the history, and a `/`
    # in the label must not nest directories.
    d = tmp_path / "my app!" / ".eyeball"
    d.mkdir(parents=True)
    before = history_root(d, home=tmp_path / "home")
    (d / "config.json").write_text(json.dumps({"project": "a/../b label"}))
    assert history_root(d, home=tmp_path / "home") == before
    assert before.parent.name.startswith("my_app_-")
    assert before.parent.parent == tmp_path / "home" / ".eyeball"


def test_commands_tail_long_output_and_count_the_rest(tmp_path):
    # Finding 1: a snapshot or History "Open" carries the end of each log.
    s, c = make(tmp_path, budget=1 << 20), cid()
    run(s, c, "t", b"a" * 50 + b"b" * 10)
    [r] = s.commands(c, tail_bytes=10)
    assert r["output"] == "b" * 10 and r["earlier_bytes"] == 50
    [r] = s.commands(c)
    assert r["output"] == "a" * 50 + "b" * 10 and r["earlier_bytes"] == 0


def test_a_tail_never_starts_inside_a_character(tmp_path):
    s, c = make(tmp_path, budget=1 << 20), cid()
    run(s, c, "t", "xé".encode() + b"yz")  # é is two bytes
    [r] = s.commands(c, tail_bytes=3)  # would start on é's second byte
    assert r["output"] == "yz" and r["earlier_bytes"] == 3


def test_output_returns_one_whole_log(tmp_path):
    s, c = make(tmp_path, budget=1 << 20), cid()
    run(s, c, "t", b"x" * 100)
    assert s.output(c, "t") == b"x" * 100
    with pytest.raises(FileNotFoundError):
        s.output(c, "missing")
    with pytest.raises(ValueError):
        s.output(c, "../t")


def test_commands_read_logs_without_holding_the_lock(tmp_path, monkeypatch):
    # Finding 1: a big log read must not stall the watcher's appends.
    s, c = make(tmp_path, budget=1 << 20), cid()
    run(s, c, "t", b"x")
    seen = []
    real = commandstore._read_tail

    def probe(path, limit):
        got = []

        def try_lock():
            got.append(s._lock.acquire(timeout=0))
            if got[0]:
                s._lock.release()

        t = threading.Thread(target=try_lock)
        t.start()
        t.join()
        seen.append(got[0])
        return real(path, limit)

    monkeypatch.setattr(commandstore, "_read_tail", probe)
    s.commands(c)
    assert seen == [True]


def test_a_running_record_left_by_a_crash_reads_finished(tmp_path):
    # Finding 10: only this store's own open commands are running.
    s, c = make(tmp_path), cid()
    s.begin(c, "t", "sleep 9", ["sleep"], 1.0)
    assert s.commands(c)[0]["state"] == "running"
    assert make(tmp_path).commands(c)[0]["state"] == "finished"


def test_finish_returns_the_unsaved_total(tmp_path, monkeypatch):
    monkeypatch.setattr(commandstore, "COMMAND_CAP_BYTES", 10)
    s, c = make(tmp_path), cid()
    s.begin(c, "t1", "yes", ["yes"], 1.0)
    s.append(c, "t1", b"x" * 16)
    assert s.not_saved(c, "t1") == 6
    assert s.finish(c, "t1", {"state": "ok", "exit_code": 0, "duration": 1.0,
                              "not_saved_bytes": 4}) == 10
    assert s.not_saved(c, "t1") == 0


def test_usage_reports_the_bytes_kept_conversations_hold(tmp_path):
    # Finding 6: "full of kept" is only true when kept bytes fill it.
    s = make(tmp_path, budget=1000)
    kept, other = cid(), cid()
    run(s, kept, "a", b"x" * 300)
    run(s, other, "a", b"x" * 200)
    s.set_keep(kept, True)
    assert s.usage()["kept_bytes"] == 300
