"""What the repo manager says about each listed repo."""

import json
import os
import time
from dataclasses import replace

import pytest

from eyeball import catalogue, config
from eyeball.hostservers import Entry
from eyeball.repobook import Network, RepoBook
from manager_fakes import FakeRunner, add_tasks, set_up

FIELDS = {
    "slug", "server_id", "name", "path", "state", "port", "preview_port", "secure", "remote",
    "to_check", "failed", "at_boot", "outdated", "restart_needed", "custom_address", "log",
}


@pytest.fixture
def runner():
    return FakeRunner()


@pytest.fixture
def book():
    return RepoBook()


def _listed(book, tmp_path, name="my-app", port=9400, **settings):
    folder = tmp_path / name
    folder.mkdir()
    set_up(folder, port, **settings)
    repo, _ = book.add(folder)
    return folder, repo.slug


def _change(book, slug, **changes):
    book.update(lambda b: replace(b, repos=tuple(
        replace(r, **changes) if r.slug == slug else r for r in b.repos)))


def _view(book, runner, *entries, version="1.0"):
    return catalogue.view(book.read(), runner, list(entries), version)


def _own(book, folder, slug, port=9400, **kw):
    return Entry(folder.name, port, os.getpid(), **{
        "path": str(folder), "slug": slug, "version": "1.0",
        "settings": book.fingerprint(slug) if slug else "", **kw})


@pytest.mark.parametrize("state", [
    "missing", "not_set_up", "running", "running_elsewhere", "starting", "failed", "stopped"])
def test_each_state(book, runner, tmp_path, state):
    folder, slug = _listed(book, tmp_path)
    entries = []
    if state == "missing":
        folder.rename(tmp_path / "moved")
    elif state == "not_set_up":
        (folder / ".eyeball").rename(folder / "gone")
    elif state == "running":
        entries = [_own(book, folder, slug)]
    elif state == "running_elsewhere":
        entries = [_own(book, folder, "")]
    elif state == "starting":
        runner.states[slug] = "active"
    elif state == "failed":
        runner.states[slug] = "failed"
        runner.logs[slug] = ["cannot bind"]
    [row] = _view(book, runner, *entries)
    assert set(row) == FIELDS
    assert row["state"] == state
    assert row["log"] == (["cannot bind"] if state == "failed" else [])
    # A hand-started server has no fingerprint, and Restart is not for it.
    assert (row["outdated"], row["restart_needed"]) == (False, False)
    json.dumps(row)


def test_a_unit_that_is_being_started_is_starting(book, runner, tmp_path):
    _, slug = _listed(book, tmp_path)
    runner.states[slug] = "starting"
    assert _view(book, runner)[0]["state"] == "starting"


def test_a_crash_loop_is_failed_with_its_log_until_the_server_is_up(book, runner, tmp_path):
    folder, slug = _listed(book, tmp_path)
    runner.states[slug] = "failing"
    runner.logs[slug] = ["this machine did not get a Tailscale address in time"]
    [row] = _view(book, runner)
    assert (row["state"], row["log"]) == ("failed", runner.logs[slug])
    [row] = _view(book, runner, _own(book, folder, slug))
    assert (row["state"], row["log"]) == ("running", [])


def test_a_running_server_counts_even_when_its_folder_is_gone(book, runner, tmp_path):
    folder, slug = _listed(book, tmp_path)
    entry = _own(book, folder, slug)
    folder.rename(tmp_path / "moved")
    [row] = _view(book, runner, entry)
    assert (row["state"], row["to_check"], row["name"]) == ("running", None, "my-app")


def test_missing_folder_does_not_break_the_list(book, runner, tmp_path):
    folder, _ = _listed(book, tmp_path, "gone")
    _listed(book, tmp_path, "here", 9500)
    (folder / ".eyeball").rename(tmp_path / "x")
    folder.rmdir()
    rows = _view(book, runner)
    assert [(r["name"], r["state"], r["port"]) for r in rows] == [
        ("gone", "missing", None), ("here", "stopped", 9500)]


def test_counts_and_label(book, runner, tmp_path):
    folder, _ = _listed(book, tmp_path)
    data = json.loads((folder / ".eyeball/config.json").read_text())
    (folder / ".eyeball/config.json").write_text(json.dumps({**data, "project": "My App"}))
    add_tasks(folder / ".eyeball", "pending", "pending", "screened", "failed", "passed")
    [row] = _view(book, runner)
    assert (row["to_check"], row["failed"], row["name"]) == (3, 1, "My App")
    assert (row["port"], row["preview_port"], row["path"]) == (9400, 9401, str(folder))


def test_counts_open_the_database_read_only(book, runner, tmp_path):
    folder, _ = _listed(book, tmp_path)
    add_tasks(folder / ".eyeball", "pending")

    def snapshot():
        return {p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                for p in (folder / ".eyeball").iterdir()}

    before = snapshot()
    [row] = _view(book, runner)
    assert row["to_check"] == 1
    assert row["server_id"] is None  # never asked for, and not made up here
    assert snapshot() == before  # nothing changed, no file appeared


def test_counts_include_what_a_running_server_has_not_checkpointed(book, runner, tmp_path):
    from eyeball import store

    folder, _ = _listed(book, tmp_path)
    held = store.connect(config.db_path(folder / ".eyeball"))
    try:
        add_tasks(folder / ".eyeball", "pending")
        assert _view(book, runner)[0]["to_check"] == 1
    finally:
        held.close()


@pytest.mark.parametrize("content", [b"not a database", None])
def test_unreadable_database_gives_none(book, runner, tmp_path, content):
    folder, _ = _listed(book, tmp_path)
    db = config.db_path(folder / ".eyeball")
    db.unlink()
    if content:
        db.write_bytes(content)
    [row] = _view(book, runner)
    assert (row["state"], row["to_check"], row["failed"]) == ("stopped", None, None)


def test_a_damaged_config_does_not_break_the_list(book, runner, tmp_path):
    folder, _ = _listed(book, tmp_path)
    (folder / ".eyeball/config.json").write_bytes(b"\xff\xfe")
    (folder / ".eyeball/server_id").write_bytes(b"\xff\xfe")
    [row] = _view(book, runner)
    assert (row["state"], row["name"], row["port"], row["server_id"]) == (
        "stopped", "my-app", None, None)


def test_an_old_server_without_slug_is_matched_by_port_and_name_and_outdated(
        book, runner, tmp_path):
    _listed(book, tmp_path)
    [row] = _view(book, runner, Entry("my-app", 9400, os.getpid()))
    assert (row["state"], row["outdated"]) == ("running_elsewhere", True)
    for other in (Entry("other", 9400, os.getpid()), Entry("my-app", 9999, os.getpid())):
        assert _view(book, runner, other)[0]["state"] == "stopped"


def test_another_repo_on_this_ones_port_is_not_this_repo(book, runner, tmp_path):
    _listed(book, tmp_path)
    other = Entry("my-app", 9400, os.getpid(), path=str(tmp_path / "else" / "my-app"))
    assert _view(book, runner, other)[0]["state"] == "stopped"


def test_hand_started_repo_is_running_elsewhere(book, runner, tmp_path):
    folder, _ = _listed(book, tmp_path)
    [row] = _view(book, runner, Entry("my-app", 9777, os.getpid(), path=str(folder)))
    assert (row["state"], row["port"], row["preview_port"]) == ("running_elsewhere", 9777, None)


def test_the_managed_server_wins_over_a_hand_started_one(book, runner, tmp_path):
    folder, slug = _listed(book, tmp_path)
    by_hand = _own(book, folder, "", port=9300)
    [row] = _view(book, runner, by_hand, _own(book, folder, slug))
    assert (row["state"], row["port"]) == ("running", 9400)


def test_outdated_and_restart_needed(book, runner, tmp_path):
    folder, slug = _listed(book, tmp_path)
    entry = _own(book, folder, slug)
    [row] = _view(book, runner, entry)
    assert (row["outdated"], row["restart_needed"]) == (False, False)
    _change(book, slug, env={"A": "b"})
    [row] = _view(book, runner, entry, version="1.1")
    assert (row["outdated"], row["restart_needed"]) == (True, True)
    assert _view(book, runner, replace(entry, version=""), version="")[0]["outdated"] is True


def test_address_comes_from_the_server_or_the_settings(book, runner, tmp_path):
    folder, slug = _listed(book, tmp_path)
    [row] = _view(book, runner)
    assert (row["remote"], row["secure"], row["custom_address"]) == (False, False, False)
    _change(book, slug, at_boot=True, network=Network("0.0.0.0", ("my-box",), "c.crt", "c.key"))
    [row] = _view(book, runner)
    assert (row["remote"], row["secure"], row["custom_address"]) == (True, True, True)
    assert row["at_boot"] is True
    [row] = _view(book, runner, _own(book, folder, slug))
    assert (row["remote"], row["secure"]) == (False, False)  # until it is restarted


def test_a_runner_that_cannot_tell_never_reads_as_stopped(book, runner, tmp_path):
    folder, slug = _listed(book, tmp_path)
    runner.broken["state"] = "systemd did not answer"
    [row] = _view(book, runner)
    assert (row["state"], row["log"]) == ("failed", ["systemd did not answer"])
    [row] = _view(book, runner, _own(book, folder, slug))
    assert (row["state"], row["log"]) == ("running", [])


def test_an_unreadable_log_is_said_in_its_place(book, runner, tmp_path):
    _, slug = _listed(book, tmp_path)
    runner.states[slug] = "failed"
    runner.broken["log_tail"] = "journalctl is missing"
    assert _view(book, runner)[0]["log"] == ["journalctl is missing"]


def test_the_log_shows_no_token_and_no_variable(book, runner, tmp_path):
    _, slug = _listed(book, tmp_path)
    _change(book, slug, env={"API_KEY": "s3cret-value", "DEBUG": "1"})
    runner.states[slug] = "failed"
    runner.logs[slug] = [
        "remote login:        https://my-box:9400/login?token=Abc-123_x",
        "could not sign in with s3cret-value at line 1",
    ]
    assert _view(book, runner)[0]["log"] == [
        "remote login:        https://my-box:9400/login?token=[hidden]",
        "could not sign in with [hidden] at line 1",
    ]


def test_one_slow_repo_does_not_add_up(book, runner, tmp_path):
    for i in range(12):
        _listed(book, tmp_path, f"r{i}", 9400 + 10 * i)
    plain = runner.state

    def slow(slug):
        time.sleep(0.1)
        return plain(slug)

    runner.state = slow
    started = time.monotonic()
    assert len(_view(book, runner)) == 12
    assert time.monotonic() - started < 0.8
