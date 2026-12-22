from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from eyeball import hostservers, supervisor, termlock
from eyeball.hostservers import Entry


def test_register_then_live_lists_it():
    path = hostservers.register("repo_a", 7400)
    assert hostservers.live() == [Entry("repo_a", 7400, os.getpid())]
    assert path.stat().st_mode & 0o777 == 0o600
    assert hostservers.servers_dir().stat().st_mode & 0o777 == 0o700


def test_live_skips_dead_pid_entries():
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    hostservers.register("gone", 7500, pid=proc.pid)
    assert hostservers.live() == []


def test_live_skips_corrupt_files():
    hostservers.register("ok", 7400)
    (hostservers.servers_dir() / "7600.json").write_text("{")
    assert [e.port for e in hostservers.live()] == [7400]


def test_unregister_keeps_a_newer_owner():
    path = hostservers.register("a", 7400, pid=1)
    hostservers.unregister(7400, pid=os.getpid())
    assert path.exists()
    hostservers.unregister(7400, pid=1)
    assert not path.exists()
    hostservers.unregister(7400)  # missing file is fine


def test_live_sorted_by_port():
    hostservers.register("b", 7500)
    hostservers.register("a", 7400)
    assert [e.port for e in hostservers.live()] == [7400, 7500]


def test_live_skips_non_positive_pids():
    hostservers.register("zero", 7400, pid=0)
    hostservers.register("neg", 7500, pid=-1)
    assert hostservers.live() == []


def test_register_keeps_a_live_siblings_entry():
    # A second serve on a port already in use must not take over the
    # entry before it fails to bind, or its unregister deletes the
    # live sibling's record.
    sibling = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        path = hostservers.register("sibling", 7400, pid=sibling.pid)
        try:
            hostservers.register("us", 7400)
        except hostservers.PortTaken:
            pass
        else:
            raise AssertionError("register overwrote a live sibling")
        hostservers.unregister(7400)
        assert path.exists()
        assert hostservers.live() == [Entry("sibling", 7400, sibling.pid)]
    finally:
        sibling.kill()
        sibling.wait()


def test_register_replaces_a_dead_or_own_entry():
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    hostservers.register("gone", 7400, pid=proc.pid)
    hostservers.register("us", 7400)
    hostservers.register("us-again", 7400)
    assert hostservers.live() == [Entry("us-again", 7400, os.getpid())]


# -- a pid that came to mean another process -------------------------------


def _edit(path, **changes):
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))


@pytest.fixture
def stranger():
    """A live process that is not ours."""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    yield proc.pid
    proc.kill()
    proc.wait()


needs_proc = pytest.mark.skipif(not os.path.isdir("/proc"), reason="no /proc to tell pids apart")


@needs_proc
def test_a_reused_pid_is_a_dead_server(stranger):
    path = hostservers.register("before", 7400, pid=stranger)
    assert [e.repo for e in hostservers.live()] == ["before"]
    _edit(path, signature="an-earlier-boot:1")
    assert hostservers.live() == []
    hostservers.register("after", 7400)  # no PortTaken
    assert [e.repo for e in hostservers.live()] == ["after"]


@needs_proc
def test_a_reused_pid_is_not_the_manager(stranger):
    path = hostservers.register_manager(7400, "1", "a", remote=False)
    _edit(path, pid=stranger)
    assert hostservers.manager() is None
    hostservers.register_manager(7401, "1", "a", remote=False)
    assert hostservers.manager().port == 7401


@needs_proc
def test_the_signature_tells_boots_apart(stranger, monkeypatch, tmp_path):
    hostservers.register("a", 7400, pid=stranger)
    boot = tmp_path / "boot_id"
    boot.write_text("another-boot\n")
    monkeypatch.setattr(hostservers, "_BOOT_ID", boot)
    assert hostservers.live() == []


def test_an_unreadable_signature_counts_as_alive(stranger, monkeypatch, tmp_path):
    hostservers.register("a", 7400, pid=stranger)
    with monkeypatch.context() as patch:
        patch.setattr(supervisor, "process_signature", lambda pid: None)
        assert [e.repo for e in hostservers.live()] == ["a"]
        with pytest.raises(hostservers.PortTaken):
            hostservers.register("b", 7400)
    monkeypatch.setattr(hostservers, "_BOOT_ID", tmp_path / "none")
    assert [e.repo for e in hostservers.live()] == ["a"]


def test_without_proc_entries_have_no_signature(stranger, monkeypatch):
    monkeypatch.setattr(supervisor, "_HAS_PROC", False)
    path = hostservers.register("a", 7400, pid=stranger)
    assert json.loads(path.read_text())["signature"] == ""
    assert [e.repo for e in hostservers.live()] == ["a"]


# -- what an entry says about its server -----------------------------------


def test_an_entry_carries_the_extras_and_keeps_the_old_keys():
    path = hostservers.register(
        "my-app", 7400, path="/src/my-app", slug="my-app", version="1.2.3",
        settings="abc", remote=True, secure=True,
    )
    assert hostservers.live() == [Entry(
        "my-app", 7400, os.getpid(), "/src/my-app", "my-app", "1.2.3", "abc", True, True)]
    data = json.loads(path.read_text())
    assert (data["repo"], data["port"], data["pid"]) == ("my-app", 7400, os.getpid())


def _write(name: str, **data):
    hostservers.servers_dir().mkdir(parents=True, exist_ok=True)
    (hostservers.servers_dir() / name).write_text(json.dumps(data))


def test_old_registry_files_still_read():
    _write("7400.json", repo="old", port=7400, pid=os.getpid())
    assert hostservers.live() == [
        Entry("old", 7400, os.getpid(), path="", slug="", version="", settings="",
              remote=False, secure=False)]


def test_wrong_types_and_unknown_keys_do_not_drop_an_entry():
    _write("7400.json", repo="a", port=7400, pid=os.getpid(), path=3, slug=None, version=[1],
           settings={}, remote="yes", secure=1, from_the_future=True)
    assert hostservers.live() == [Entry("a", 7400, os.getpid())]


# -- the manager's own entry -----------------------------------------------


def _manager_file():
    return termlock.config_dir() / "manager-running.json"


def test_no_manager_until_one_registers():
    assert hostservers.manager() is None


def test_the_manager_is_recorded_apart_from_the_servers():
    path = hostservers.register_manager(7400, "1.2.3", "abc", remote=True)
    assert path == _manager_file()
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    found = hostservers.manager()
    assert (found.port, found.pid, found.version, found.settings, found.remote) == (
        7400, os.getpid(), "1.2.3", "abc", True)
    assert hostservers.live() == []  # pair-all must not try to pair it
    hostservers.unregister_manager()
    assert hostservers.manager() is None and not path.exists()
    hostservers.unregister_manager()  # missing file is fine


def test_a_dead_manager_is_ignored_and_replaced():
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    hostservers.register_manager(7400, "1", "a", remote=False)
    _manager_file().write_text(json.dumps({"repo": "", "port": 7400, "pid": proc.pid}))
    assert hostservers.manager() is None
    hostservers.register_manager(7401, "1", "a", remote=False)
    assert hostservers.manager().port == 7401


def test_a_live_managers_entry_is_neither_taken_nor_removed():
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        termlock.config_dir().mkdir(parents=True, exist_ok=True)
        _manager_file().write_text(json.dumps({"repo": "", "port": 7400, "pid": other.pid}))
        with pytest.raises(hostservers.PortTaken, match=str(other.pid)):
            hostservers.register_manager(7400, "1", "a", remote=False)
        hostservers.unregister_manager()
        assert hostservers.manager().pid == other.pid
    finally:
        other.kill()
        other.wait()
