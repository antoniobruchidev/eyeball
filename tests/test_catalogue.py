"""What the repo manager says about each listed repo."""

import json
import os
import sqlite3
import time
from dataclasses import replace
from pathlib import Path

import pytest

from eyeball import catalogue, cli, config
from eyeball.hostservers import Entry
from eyeball.install import setup
from eyeball.repobook import Network, RepoBook
from manager_fakes import FakeRunner, add_tasks, set_up

FIELDS = {
    "slug", "server_id", "name", "path", "state", "port", "preview_port", "secure", "remote",
    "to_check", "failed", "at_boot", "outdated", "restart_needed", "custom_address", "log",
    "host", "hooks",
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


def _crashed(folder, *statuses):
    """Leave `folder` as a server killed with tasks not yet checkpointed does."""
    from eyeball import store

    eyeball_dir = folder / ".eyeball"
    held = store.connect(config.db_path(eyeball_dir))
    try:
        add_tasks(eyeball_dir, *statuses)
        left = {p.name: p.read_bytes() for p in eyeball_dir.glob("db.sqlite*")}
    finally:
        held.close()
    for name, data in left.items():
        (eyeball_dir / name).write_bytes(data)
    assert set(left) == {"db.sqlite", "db.sqlite-wal", "db.sqlite-shm"}
    return eyeball_dir


def _snapshot(eyeball_dir):
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in eyeball_dir.iterdir()}


@pytest.mark.parametrize("shm", [True, False])
def test_a_crashed_repo_is_counted_and_left_as_it_is(book, runner, tmp_path, shm):
    folder, _ = _listed(book, tmp_path)
    eyeball_dir = _crashed(folder, "pending", "pending", "failed")
    if not shm:
        (eyeball_dir / "db.sqlite-shm").unlink()
    before = _snapshot(eyeball_dir)
    [row] = _view(book, runner)
    assert (row["to_check"], row["failed"]) == (2, 1)
    assert _snapshot(eyeball_dir) == before


def test_a_crashed_repo_is_copied_once_privately_and_cleaned_up(
        book, runner, tmp_path, monkeypatch):
    import tempfile

    folder, _ = _listed(book, tmp_path)
    _crashed(folder, "pending")
    spare = tmp_path / "tmp"
    spare.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spare))
    seen, connect = [], sqlite3.connect

    def watched(path, *args, **kw):
        copy = Path(str(path).removeprefix("file:").partition("?")[0])
        if copy.is_relative_to(spare):
            seen.append({oct(p.stat().st_mode & 0o777) for p in copy.parent.iterdir()}
                        | {oct(copy.parent.stat().st_mode & 0o777)})
        return connect(path, *args, **kw)

    monkeypatch.setattr(sqlite3, "connect", watched)
    for _ in range(3):
        assert _view(book, runner)[0]["to_check"] == 1
    assert seen == [{"0o600", "0o700"}]
    assert list(spare.iterdir()) == []
    _crashed(folder, "pending")
    assert _view(book, runner)[0]["to_check"] == 2
    assert len(seen) == 2


def test_a_crashed_repo_that_cannot_be_copied_has_no_counts(book, runner, tmp_path, monkeypatch):
    import tempfile

    folder, _ = _listed(book, tmp_path)
    before = _snapshot(_crashed(folder, "pending"))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "none"))
    assert _view(book, runner)[0]["to_check"] is None
    assert _snapshot(folder / ".eyeball") == before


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


# -- where other devices reach a repo --------------------------------------


def _machine(book, network):
    book.update(lambda b: replace(b, settings=replace(b.settings, network=network)))


@pytest.fixture
def tailscale(monkeypatch):
    """Tailscale is connected, whatever this computer has."""
    monkeypatch.setattr(cli, "tailscale_address", lambda: "100.64.0.7")


def test_a_repo_on_the_machines_settings_has_no_host_of_its_own(book, runner, tmp_path):
    _machine(book, Network("0.0.0.0", ("my-box",)))
    folder, slug = _listed(book, tmp_path)
    [row] = _view(book, runner)
    assert (row["remote"], row["host"]) == (True, None)
    [row] = _view(book, runner, _own(book, folder, slug, remote=True,
                                     bind_host="0.0.0.0", name="my-box"))
    assert (row["remote"], row["host"]) == (True, None)


@pytest.mark.parametrize("network, host", [
    (Network("0.0.0.0", ("my-box.example.ts.net",)), "my-box.example.ts.net"),
    (Network("100.64.0.7", ("my-box",)), "my-box"),  # the name before the address
    (Network("100.64.0.7"), "100.64.0.7"),
    (Network("fd7a:115c:a1e0::7"), "fd7a:115c:a1e0::7"),  # bare, without brackets
    (Network("0.0.0.0", ("first.example", "second.example")), "first.example"),
    (Network("0.0.0.0", ("localhost", "*.ts.net", "0.0.0.0", "127.0.0.1", "my-box")), "my-box"),
    (Network("100.64.0.7", ("localhost",)), "100.64.0.7"),
    (Network("tailscale"), "100.64.0.7"),
    (Network("tailscale", ("my-box",)), "my-box"),
    # Every address: whichever reached the manager reaches this repo too.
    (Network("0.0.0.0"), None),
    (Network("::", ("localhost",)), None),
])
def test_a_repo_with_its_own_settings_says_its_host(
        book, runner, tmp_path, tailscale, network, host):
    _, slug = _listed(book, tmp_path)
    _change(book, slug, network=network)
    [row] = _view(book, runner)
    assert (row["remote"], row["host"]) == (True, host)


_NAMED = Network("100.64.0.7", ("my-box.example.ts.net",))


@pytest.mark.parametrize("own_certificate", ["in the settings", "in the folder"])
def test_an_https_repo_on_the_machines_address_is_dialled_by_name(
        book, runner, tmp_path, own_certificate):
    """The manager is plain http, reached by its address, which no certificate covers."""
    _machine(book, _NAMED)
    certificate = {"tls_cert": "c.crt", "tls_key": "c.key"}
    in_folder = own_certificate == "in the folder"
    folder, slug = _listed(book, tmp_path)
    if in_folder:  # written by hand: `config.save` takes no certificate
        file = folder / ".eyeball" / "config.json"
        file.write_text(json.dumps({**json.loads(file.read_text()), **certificate}))
    else:
        _change(book, slug, network=replace(_NAMED, **certificate))
    [row] = _view(book, runner)
    assert (row["secure"], row["host"]) == (True, "my-box.example.ts.net")
    [row] = _view(book, runner, _own(book, folder, slug, remote=True, secure=True,
                                     bind_host=_NAMED.host, name=_NAMED.allowed_hosts[0]))
    assert (row["secure"], row["host"]) == (True, "my-box.example.ts.net")


def test_a_machine_with_https_still_leaves_the_host_to_the_manager(book, runner, tmp_path):
    _machine(book, replace(_NAMED, tls_cert="c.crt", tls_key="c.key"))
    _listed(book, tmp_path)
    [row] = _view(book, runner)
    assert (row["secure"], row["host"]) == (True, None)


@pytest.mark.parametrize("bind", ["127.0.1.1", "::ffff:127.0.0.1", "0:0:0:0:0:0:0:0"])
def test_a_loopback_or_wildcard_address_is_never_given_as_the_host(
        book, runner, tmp_path, bind):
    folder, slug = _listed(book, tmp_path)
    [row] = _view(book, runner, _own(book, folder, slug, remote=True, bind_host=bind))
    assert (row["remote"], row["host"]) == (True, None)


def test_a_repo_for_this_computer_only_has_no_host(book, runner, tmp_path):
    _machine(book, Network("0.0.0.0", ("my-box",)))
    _, slug = _listed(book, tmp_path)
    _change(book, slug, network=Network("127.0.0.1", ("other-box",)))
    [row] = _view(book, runner)
    assert (row["remote"], row["host"]) == (False, None)


def test_tailscale_without_an_address_has_no_host(book, runner, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "tailscale_address", lambda: None)
    _, slug = _listed(book, tmp_path)
    _change(book, slug, network=Network("tailscale"))
    [row] = _view(book, runner)
    assert row["host"] is None


@pytest.mark.parametrize("saved, serves, host", [
    # Its own settings, saved since it started on the machine's.
    (Network("0.0.0.0", ("new-box",)), ("0.0.0.0", "my-box"), None),
    # Back on the machine's, still running on its own.
    (None, ("100.64.0.7", "old-box"), "old-box"),
    (Network("0.0.0.0", ("new-box",)), ("100.64.0.7", ""), "100.64.0.7"),
])
def test_a_running_server_says_where_it_is_not_the_settings(
        book, runner, tmp_path, saved, serves, host):
    _machine(book, Network("0.0.0.0", ("my-box",)))
    folder, slug = _listed(book, tmp_path)
    _change(book, slug, network=saved)
    entry = _own(book, folder, slug, remote=True, bind_host=serves[0], name=serves[1],
                 settings="from before")
    [row] = _view(book, runner, entry)
    assert row["host"] == host


def test_an_older_server_is_taken_to_listen_as_saved(book, runner, tmp_path):
    folder, slug = _listed(book, tmp_path)
    _change(book, slug, network=Network("0.0.0.0", ("my-box",)))
    [row] = _view(book, runner, _own(book, folder, slug, remote=True))
    assert row["host"] == "my-box"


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


def test_the_log_hides_each_line_of_a_long_value(book, runner, tmp_path):
    _, slug = _listed(book, tmp_path)
    key = "-----BEGIN KEY-----\nMIIEvQIBADANBg\n  kqhkiG9w0BAQEF\nab\n-----END KEY-----\n"
    _change(book, slug, env={"KEY": key})
    runner.states[slug] = "failed"
    runner.logs[slug] = ["bad key:", "MIIEvQIBADANBg", "> kqhkiG9w0BAQEF <", "about it"]
    assert _view(book, runner)[0]["log"] == ["bad key:", "[hidden]", "> [hidden] <", "about it"]


@pytest.mark.parametrize("value", ["s3cret-value\n", "s3cret-value\r\n", " s3cret-value ", "s3cr\n"])
def test_the_log_hides_a_value_that_ends_in_blank_space(book, runner, tmp_path, value):
    _, slug = _listed(book, tmp_path)
    _change(book, slug, env={"KEY": value})
    runner.states[slug] = "failed"
    runner.logs[slug] = [f"bad key:{value.strip()}."]
    assert _view(book, runner)[0]["log"][0].startswith("bad key:[hidden]")


def test_a_folder_reached_through_a_link_is_the_same_folder(book, runner, tmp_path):
    folder, slug = _listed(book, tmp_path)
    (tmp_path / "link").symlink_to(folder)
    entry = _own(book, folder, slug)  # recorded with links followed
    _change(book, slug, path=str(tmp_path / "link"))
    assert _view(book, runner, entry)[0]["state"] == "running"


def test_a_slug_used_again_does_not_claim_another_folders_server(book, runner, tmp_path):
    folder, slug = _listed(book, tmp_path)
    other = replace(_own(book, folder, slug), path=str(tmp_path / "earlier"))
    assert _view(book, runner, other)[0]["state"] == "stopped"
    assert _view(book, runner, replace(other, path=""))[0]["state"] == "running"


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


# -- the hooks of a repo set up earlier ---------------------------------------


def _hooks_of(book, runner, folder):
    [row] = _view(book, runner)
    return row["hooks"]


def test_hooks_are_ok_right_after_init_and_old_with_one_missing(book, runner, tmp_path):
    folder, _ = _listed(book, tmp_path)
    assert _hooks_of(book, runner, folder) == "old"  # no settings file at all
    setup.run_init(folder)
    assert _hooks_of(book, runner, folder) == "ok"
    path = folder / ".claude" / "settings.json"
    all_of_them = json.loads(path.read_text())["hooks"]
    assert len(all_of_them) > 5
    for event in all_of_them:
        for one in all_of_them[event]:
            left = {**all_of_them, event: [o for o in all_of_them[event] if o != one]}
            path.write_text(json.dumps({"hooks": left}))
            assert _hooks_of(book, runner, folder) == "old", (event, one)


@pytest.mark.parametrize("content", [
    b"{ broken", b"[]", b"null", b'{"hooks": 5}', b'{"hooks": {"Stop": 5}}', b"\xff\xfe",
    b"[" * 100_000,
])
def test_broken_settings_are_old_and_do_not_break_the_list(book, runner, tmp_path, content):
    folder, _ = _listed(book, tmp_path)
    (folder / ".claude").mkdir()
    (folder / ".claude" / "settings.json").write_bytes(content)
    assert _hooks_of(book, runner, folder) == "old"


def test_a_huge_settings_file_is_not_read_whole(book, runner, tmp_path):
    folder, _ = _listed(book, tmp_path)
    setup.run_init(folder)
    path = folder / ".claude" / "settings.json"
    with path.open("a") as out:
        out.write(" " * 2_000_000)  # still the same JSON
    assert _hooks_of(book, runner, folder) == "old"


@pytest.mark.parametrize("make", [os.mkfifo, os.mkdir])
def test_something_else_in_place_of_the_settings_does_not_hang_the_list(
        book, runner, tmp_path, make):
    folder, _ = _listed(book, tmp_path)
    (folder / ".claude").mkdir()
    make(folder / ".claude" / "settings.json")
    assert _hooks_of(book, runner, folder) == "old"


@pytest.mark.parametrize("kind", ["folder", "pipe", "broken", "normal"])
def test_looking_at_the_settings_leaks_no_descriptor(tmp_path, kind):
    """The list is polled every few seconds, for as long as the manager runs."""
    path = tmp_path / setup.SETTINGS
    path.parent.mkdir()
    if kind == "folder":
        path.mkdir()
    elif kind == "pipe":
        os.mkfifo(path)
    else:
        path.write_text("{ broken" if kind == "broken" else '{"hooks": {}}')
    before = len(os.listdir("/proc/self/fd"))
    for _ in range(200):
        assert setup.has_every_hook(tmp_path) is False
    assert len(os.listdir("/proc/self/fd")) == before


def test_a_number_thousands_of_digits_long_is_old(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / setup.SETTINGS).write_text('{"n": ' + "1" * 10_000 + "}")
    assert setup.has_every_hook(tmp_path) is False
