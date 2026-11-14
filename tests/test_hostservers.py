from __future__ import annotations

import os
import subprocess
import sys

from eyeball import hostservers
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
