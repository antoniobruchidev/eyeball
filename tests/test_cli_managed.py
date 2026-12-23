"""`eyeball serve --managed <slug>`: a listed repo with its saved settings."""

import json
import os
import select
import signal
import socket
import subprocess
import sys
import time
from dataclasses import replace

import pytest

from eyeball import cli, config, hostservers, store, termlock
from eyeball.repobook import MachineSettings, Network, RepoBook

TAILNET_IP = "100.64.0.9"
LAN = Network(host="0.0.0.0", allowed_hosts=("my-box.example.ts.net",))


def _repo(tmp_path, name="my-app", **settings):
    """A set-up repo, listed with `settings`; its folder."""
    folder = tmp_path / name
    (folder / ".eyeball").mkdir(parents=True)
    store.init_db(config.db_path(folder / ".eyeball"))
    slug = RepoBook().add(folder)[0].slug
    _change(slug, **settings)
    return folder


def _change(slug, **settings):
    RepoBook().update(lambda book: replace(book, repos=tuple(
        replace(r, **settings) if r.slug == slug else r for r in book.repos)))


def _machine(**settings):
    RepoBook().update(lambda book: replace(book, settings=MachineSettings(**settings)))


@pytest.fixture
def served(tmp_path, monkeypatch):
    """Stands in for `cmd_serve`: what it was called with, and where."""
    monkeypatch.chdir(tmp_path)  # so the directory is put back afterwards
    calls = []

    def fake(args):
        calls.append({"args": args, "cwd": os.getcwd(), "env": dict(os.environ)})
        return 0

    monkeypatch.setattr(cli, "cmd_serve", fake)
    return calls


@pytest.fixture
def waits(monkeypatch):
    """Records each wait for the tailnet; the waits all succeed."""
    hosts = []
    monkeypatch.setattr(
        cli, "wait_for_tailnet", lambda host=None, **_: hosts.append(host) or True)
    return hosts


# -- the merged settings ---------------------------------------------------


def test_managed_args_have_every_serve_flag_at_its_default(tmp_path):
    _repo(tmp_path)
    args = vars(cli.managed_args(RepoBook(), "my-app"))
    plain = vars(cli.build_parser().parse_args(["serve"]))
    assert args == {**plain, "no_window": True, "managed": "my-app",
                    "managed_settings": RepoBook().fingerprint("my-app")}


def test_managed_args_merge_machine_and_repo(tmp_path):
    _repo(tmp_path)
    _machine(network=replace(LAN, tls_cert="/c", tls_key="/k"), terminal=True, voice=True)
    args = cli.managed_args(RepoBook(), "my-app")
    assert (args.host, args.allowed_host, args.tls_cert, args.tls_key) == (
        "0.0.0.0", ["my-box.example.ts.net"], "/c", "/k")
    assert (args.terminal, args.voice, args.tester, args.probe) == (True, True, False, False)

    # A repo's network replaces the machine's as a whole: no names or
    # certificate are left over from it.
    _change("my-app", network=Network(host="192.0.2.7"), voice=False, tester=True, probe=True)
    args = cli.managed_args(RepoBook(), "my-app")
    assert (args.host, args.allowed_host, args.tls_cert, args.tls_key) == (
        "192.0.2.7", None, None, None)
    assert (args.terminal, args.voice, args.tester, args.probe) == (True, False, True, True)


def test_a_repo_follows_the_machine_onto_tailscale(tmp_path, served, waits):
    _repo(tmp_path, tester=True)
    _machine(network=Network("tailscale", LAN.allowed_hosts))
    assert cli.main(["serve", "--managed", "my-app"]) == 0
    [call] = served
    assert (call["args"].host, call["args"].allowed_host, call["args"].tester) == (
        "tailscale", ["my-box.example.ts.net"], True)
    assert waits == []  # this computer is served at once


def test_voice_is_off_where_the_terminal_is(tmp_path):
    """Serve refuses voice without a terminal; a repo that only turned the
    terminal off must still start."""
    _repo(tmp_path, terminal=False)
    _machine(terminal=True, voice=True)
    args = cli.managed_args(RepoBook(), "my-app")
    assert (args.terminal, args.voice) == (False, False)


def test_settings_and_args_come_from_one_read(tmp_path, monkeypatch):
    _repo(tmp_path)
    reads = []
    read = RepoBook.read
    monkeypatch.setattr(RepoBook, "read", lambda self: reads.append(1) or read(self))
    cli.managed_args(RepoBook(), "my-app")
    assert len(reads) == 1


# -- starting --------------------------------------------------------------


def test_managed_applies_env_before_starting(tmp_path, monkeypatch, served, capsys):
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setenv("PATH", os.environ["PATH"])
    monkeypatch.setenv("EYEBALL_X", "")
    folder = _repo(tmp_path, env={"SHELL": "/opt/fish", "PATH": "/opt/bin", "EYEBALL_X": "s3cret"})
    assert cli.main(["serve", "--managed", "my-app"]) == 0
    [call] = served
    assert call["cwd"] == str(folder)
    assert (call["env"]["SHELL"], call["env"]["PATH"], call["env"]["EYEBALL_X"]) == (
        "/opt/fish", "/opt/bin", "s3cret")
    assert call["args"].managed == "my-app" and call["args"].no_window is True
    out = capsys.readouterr()
    assert "s3cret" not in out.out + out.err


def _refused(capsys, *argv):
    assert cli.main(["serve", "--managed", *argv]) == 1
    out = capsys.readouterr()
    assert out.err.count("\n") == 1  # one plain message
    return out.err


def test_unknown_slug_exits_1_with_a_message(served, capsys):
    assert "'nope'" in _refused(capsys, "nope")
    assert served == []
    assert not (termlock.config_dir() / "manager.json").exists()


def test_a_corrupt_list_exits_1(served, capsys):
    termlock.config_dir().mkdir(parents=True, exist_ok=True)
    (termlock.config_dir() / "manager.json").write_text("{")
    assert "manager.json" in _refused(capsys, "my-app")
    assert served == []


def test_a_missing_folder_exits_1(tmp_path, served, capsys):
    folder = _repo(tmp_path)
    folder.rename(tmp_path / "moved")
    assert str(folder) in _refused(capsys, "my-app")
    assert served == []


def test_a_repo_that_is_not_set_up_exits_1(tmp_path, served, capsys):
    # Inside a repo that is: serving that one instead would be the wrong repo.
    outer = _repo(tmp_path, "outer")
    (outer / "inner").mkdir()
    RepoBook().add(outer / "inner")
    err = _refused(capsys, "inner")
    assert "Set up" in err and "eyeball init" in err
    assert served == []


@pytest.mark.parametrize("env", [{"BAD=NAME": "s3cret"}, {"": "s3cret"}, {"X": "s3cret\0"}])
def test_an_unusable_variable_exits_1_without_its_value(tmp_path, served, capsys, env):
    _repo(tmp_path, env=env)
    assert "s3cret" not in _refused(capsys, "my-app")
    assert served == []


def test_managed_cannot_be_mixed_with_other_serve_flags(tmp_path, served, capsys):
    _repo(tmp_path)
    err = _refused(capsys, "my-app", "--terminal", "--allowed-host", "x", "--port", "7400")
    for flag in ("--terminal", "--allowed-host", "--port"):
        assert flag in err
    assert "--tester" not in err
    assert served == []


@pytest.mark.parametrize("typed,named", [
    (["--host", "127.0.0.1"], ["--host"]),  # "this computer only"
    (["--host=127.0.0.1"], ["--host"]),
    (["--ho", "127.0.0.1"], ["--host"]),  # argparse takes abbreviations
    (["--allowed-host", "a", "--allowed-host", "b"], ["--allowed-host"]),
    (["--no-window", "--voice"], ["--no-window", "--voice"]),
])
def test_a_flag_beside_managed_is_refused_whatever_its_value(
    tmp_path, served, capsys, typed, named
):
    _repo(tmp_path)
    _machine(network=LAN)
    for argv in (["--managed", "my-app", *typed], [*typed, "--managed", "my-app"]):
        assert cli.main(["serve", *argv]) == 1
        assert capsys.readouterr().err.rstrip().endswith("drop " + ", ".join(named))
    assert served == []


def test_every_serve_flag_is_refused_beside_managed(tmp_path, served, capsys):
    """Read from the parser, so a flag added later is covered; each is given
    its own default where it takes a value."""
    _repo(tmp_path)
    serve = cli.build_parser()._subparsers._group_actions[0].choices["serve"]
    for action in serve._actions:
        flag = action.option_strings[0]
        if action.dest in ("help", "managed"):
            continue
        value = [] if action.nargs == 0 else [str(action.default or 0)]
        assert flag in _refused(capsys, "my-app", flag, *value)
    assert served == []


def test_the_flags_come_from_the_real_command_line(tmp_path, served, capsys, monkeypatch):
    _repo(tmp_path)
    monkeypatch.setattr(
        sys, "argv", ["eyeball", "serve", "--managed", "my-app", "--host", "127.0.0.1"])
    assert cli.main() == 1
    assert "--host" in capsys.readouterr().err


def test_managed_is_not_in_the_help(capsys):
    cli.main(["serve", "--help"])
    cli.main(["--help"])
    assert "--managed" not in capsys.readouterr().out


# -- settings that do not go together --------------------------------------


def test_tester_and_probe_are_off_on_a_loopback_repo(tmp_path, served, capsys):
    """What `manager reset-network` leaves: the repo must still start."""
    _repo(tmp_path, tester=True, probe=True)
    _machine(network=LAN)
    args = cli.managed_args(RepoBook(), "my-app")
    assert (args.tester, args.probe) == (True, True)

    _machine(network=Network())
    assert cli.main(["serve", "--managed", "my-app"]) == 0
    assert (served[0]["args"].tester, served[0]["args"].probe) == (False, False)
    [line] = capsys.readouterr().out.splitlines()
    assert "tester" in line and "probe" in line and "only on this computer" in line


def test_a_dropped_voice_setting_is_said(tmp_path, served, capsys):
    _repo(tmp_path, terminal=False)
    _machine(terminal=True, voice=True)
    assert cli.main(["serve", "--managed", "my-app"]) == 0
    [line] = capsys.readouterr().out.splitlines()
    assert "voice" in line and "terminal" in line


def test_settings_that_go_together_say_nothing(tmp_path, served, capsys):
    _repo(tmp_path, tester=True)
    _machine(network=LAN, terminal=True, voice=True)
    assert cli.main(["serve", "--managed", "my-app"]) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("where", ["machine", "repo config"])
def test_a_certificate_is_ignored_on_a_loopback_repo(tmp_path, served, tls, capsys, where):
    folder = _repo(tmp_path)
    if where == "machine":
        _machine(network=Network(**tls))
    else:
        (folder / ".eyeball" / "config.json").write_text(json.dumps(tls))
    assert cli.main(["serve", "--managed", "my-app"]) == 0
    # The real serve asks again, with these arguments.
    assert cli._tls_files(served[0]["args"], folder / ".eyeball") is None
    [line] = capsys.readouterr().out.splitlines()
    assert "https" in line and "only on this computer" in line


@pytest.mark.parametrize("name", ["XDG_CONFIG_HOME", "HOME"])
def test_a_repo_cannot_move_the_machines_state(tmp_path, served, capsys, monkeypatch, name):
    before = os.environ[name]
    monkeypatch.setenv(name, before)  # put back if it does get changed
    monkeypatch.setenv("EYEBALL_X", "")
    _repo(tmp_path, env={name: "/s3cret", "EYEBALL_X": "kept"})
    assert cli.main(["serve", "--managed", "my-app"]) == 0
    env = served[0]["env"]
    assert (env[name], env["EYEBALL_X"]) == (before, "kept")
    out = capsys.readouterr()
    [line] = out.out.splitlines()
    assert f" {name} " in line and "s3cret" not in out.out + out.err


# -- waiting for the tailnet -----------------------------------------------


@pytest.fixture
def tls(tmp_path):
    for name in ("c.crt", "c.key"):
        (tmp_path / name).write_text("x")
    return {"tls_cert": str(tmp_path / "c.crt"), "tls_key": str(tmp_path / "c.key")}


@pytest.mark.parametrize("host,secure,expected", [
    ("127.0.0.1", False, []),
    ("0.0.0.0", False, []),
    ("192.0.2.7", False, []),
    ("192.0.2.7", True, []),
    ("my-box.example.ts.net", False, []),
    ("0.0.0.0", True, [None]),
    ("::", True, [None]),
    (TAILNET_IP, False, [TAILNET_IP]),
    (TAILNET_IP, True, [TAILNET_IP]),
])
def test_waits_for_the_tailnet_only_with_tls_or_a_tailnet_host(
    tmp_path, served, waits, tls, host, secure, expected
):
    _repo(tmp_path)
    _machine(network=Network(host, LAN.allowed_hosts, **(tls if secure else {})))
    assert cli.main(["serve", "--managed", "my-app"]) == 0
    assert waits == expected and len(served) == 1


def test_a_certificate_named_in_the_repos_config_counts(tmp_path, served, waits, tls):
    folder = _repo(tmp_path)
    (folder / ".eyeball" / "config.json").write_text(json.dumps(tls))
    _machine(network=LAN)
    assert cli.main(["serve", "--managed", "my-app"]) == 0
    assert waits == [None]


def test_no_tailnet_in_time_exits_1(tmp_path, served, monkeypatch, capsys):
    _repo(tmp_path, network=Network(TAILNET_IP))
    monkeypatch.setattr(cli, "wait_for_tailnet", lambda **_: False)
    assert "Tailscale" in _refused(capsys, "my-app")
    assert served == []


def test_a_wait_is_announced_once_and_at_once(monkeypatch):
    printed = []
    monkeypatch.setattr("builtins.print", lambda *a, **k: printed.append((a[0], k)))
    monkeypatch.setattr(cli, "_tailnet_address", lambda: TAILNET_IP)
    assert cli.wait_for_tailnet(sleep=lambda _: None) is True
    assert printed == []  # already there

    answers = iter([None, None, TAILNET_IP])
    monkeypatch.setattr(cli, "_tailnet_address", lambda: next(answers))
    seen_at_first_nap = []
    assert cli.wait_for_tailnet(sleep=lambda _: seen_at_first_nap.append(len(printed))) is True
    assert seen_at_first_nap == [1, 1]
    [(line, options)] = printed
    assert "Tailscale" in line and options == {"flush": True}


def test_wait_for_tailnet_returns_once_the_address_appears(monkeypatch):
    answers = iter([None, None, TAILNET_IP])
    monkeypatch.setattr(cli, "_tailnet_address", lambda: next(answers))
    naps = []
    assert cli.wait_for_tailnet(sleep=naps.append) is True
    assert naps == [2.0, 2.0]


def test_wait_for_tailnet_gives_up(monkeypatch):
    monkeypatch.setattr(cli, "_tailnet_address", lambda: None)
    naps = []
    assert cli.wait_for_tailnet(timeout=6, interval=2, sleep=naps.append) is False
    assert sum(naps) == 6


def test_wait_for_a_specific_address_until_this_machine_has_it(monkeypatch):
    # Some other tailnet address is not enough: serve binds this one.
    monkeypatch.setattr(cli, "_tailnet_address", lambda: "100.64.0.1")
    has = iter([False, True])
    asked = []
    monkeypatch.setattr(cli, "_ports_free", lambda *a: asked.append(a) or next(has))
    naps = []
    assert cli.wait_for_tailnet(host=TAILNET_IP, sleep=naps.append) is True
    assert asked == [(TAILNET_IP, 0)] * 2 and len(naps) == 1


# -- real servers ----------------------------------------------------------


def _free_pair():
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        return a.getsockname()[1], b.getsockname()[1]


def _entry_of(argv, cwd):
    """Run a real serve, return its registry entry, then stop it cleanly."""
    proc = subprocess.Popen(
        [sys.executable, "-m", "eyeball.cli", "serve", *argv], cwd=cwd,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.monotonic() + 20
        while not (found := [e for e in hostservers.live() if e.pid == proc.pid]):
            assert proc.poll() is None, proc.stderr.read()
            assert time.monotonic() < deadline, "never registered"
            time.sleep(0.05)
        while True:  # registered just before it binds
            try:
                socket.create_connection(("127.0.0.1", found[0].port), timeout=1).close()
                break
            except OSError:
                assert time.monotonic() < deadline, "never answered"
                time.sleep(0.05)
        proc.send_signal(signal.SIGTERM)
        _, err = proc.communicate(timeout=20)
    finally:
        if proc.poll() is None:
            proc.kill()
        # Also when it died by itself: a pipe left open is reported as the
        # failure of whichever test runs when it is collected.
        proc.stdout.close()
        proc.stderr.close()
        proc.wait()
    assert proc.returncode == 0, err
    assert hostservers.live() == []
    return found[0]


def test_managed_serve_runs_in_an_awkward_path(tmp_path):
    folder = _repo(tmp_path, "my app 50% 'x' è")
    port, preview = _free_pair()
    config.save(folder / ".eyeball", {"port": port, "preview_port": preview})
    [repo] = RepoBook().read().repos
    entry = _entry_of(["--managed", repo.slug], tmp_path)
    assert (entry.repo, entry.port) == (folder.name, port)
    assert (entry.path, entry.slug) == (str(folder), repo.slug)
    assert entry.version == cli.eyeball_version() != ""
    assert entry.settings == RepoBook().fingerprint(repo.slug)
    assert (entry.remote, entry.secure) == (False, False)


def test_serve_by_hand_records_itself_without_a_slug(tmp_path):
    folder = tmp_path / "my-app"
    (folder / ".eyeball").mkdir(parents=True)
    store.init_db(config.db_path(folder / ".eyeball"))
    port, preview = _free_pair()
    entry = _entry_of(["--no-window", "--host", "0.0.0.0", "--port", str(port),
                       "--preview-port", str(preview), "--allowed-host", "localhost",
                       "--allowed-host", "my-box"], folder)
    assert (entry.bind_host, entry.name) == ("0.0.0.0", "my-box")
    assert (entry.path, entry.version) == (str(folder), cli.eyeball_version())
    assert (entry.slug, entry.settings) == ("", "")
    assert (entry.remote, entry.secure) == (True, False)
    assert not (termlock.config_dir() / "manager.json").exists()


def _printed(argv, cwd, terminal):
    """What a real serve prints until it answers, to a terminal or a pipe."""
    ours, theirs = os.openpty() if terminal else os.pipe()
    proc = subprocess.Popen(
        [sys.executable, "-m", "eyeball.cli", "serve", *argv], cwd=cwd,
        stdout=theirs, stderr=theirs, env={**os.environ, "PYTHONUNBUFFERED": "1"})
    os.close(theirs)
    try:
        deadline = time.monotonic() + 20
        while not [e for e in hostservers.live() if e.pid == proc.pid]:
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(0.05)
        proc.send_signal(signal.SIGTERM)
        said = b""
        deadline = time.monotonic() + 20
        try:
            while True:
                ready, _, _ = select.select([ours], [], [], max(0, deadline - time.monotonic()))
                assert ready, f"serve did not end; it said {said!r}"
                if not (chunk := os.read(ours, 65536)):
                    break
                said += chunk
        except OSError:  # how a terminal says that its other end is closed
            pass
        proc.wait(20)
        return said.decode()
    finally:
        os.close(ours)
        if proc.poll() is None:
            proc.kill()
        proc.wait()


@pytest.mark.parametrize("terminal", [True, False])
def test_a_managed_serve_shows_its_login_links_only_on_a_terminal(tmp_path, terminal):
    """A service's output is a log that is kept."""
    folder = _repo(tmp_path, network=LAN, tester=True, probe=True)
    port, preview = _free_pair()
    config.save(folder / ".eyeball", {"port": port, "preview_port": preview})
    out = _printed(["--managed", "my-app"], tmp_path, terminal)
    assert f"Eyeball dashboard on http://my-box.example.ts.net:{port}" in out
    assert out.count("/login?token=") == (3 if terminal else 0)
    tokens = [termlock.config_dir() / "remote_token",
              folder / ".eyeball/tester_token", folder / ".eyeball/probe_token"]
    assert [t.read_text().strip() in out for t in tokens] == [terminal] * 3
    assert ("repo manager" in out) is not terminal


@pytest.mark.parametrize("terminal", [True, False])
def test_a_serve_by_hand_shows_the_owners_login_only_on_a_terminal(tmp_path, terminal):
    """The owner token opens every repo, and a unit's journal keeps it for
    months; the testers' links are for this repo only."""
    folder = _repo(tmp_path)
    port, preview = _free_pair()
    out = _printed(["--no-window", "--host", "0.0.0.0", "--tester", "--probe", "--port",
                    str(port), "--preview-port", str(preview)], folder, terminal)
    token = termlock.config_dir() / "remote_token"
    assert (token.read_text().strip() in out) is terminal
    assert ("remote login:" in out) is terminal
    assert "tester login:" in out and "probe login:" in out
    assert (f"Connect phone on the dashboard on this computer, or the token in {token}"
            in out) is not terminal


@pytest.mark.parametrize("busy", ["port", "preview_port"])
def test_a_managed_serve_never_moves_to_a_spare_pair(tmp_path, busy):
    """Phones and firewall rules name the pair the manager assigned."""
    folder = _repo(tmp_path)
    port, preview = _free_pair()
    ports = {"port": port, "preview_port": preview}
    config.save(folder / ".eyeball", ports)
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", ports[busy]))
        holder.listen()
        done = subprocess.run(
            [sys.executable, "-m", "eyeball.cli", "serve", "--managed", "my-app"],
            cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert done.returncode == 1
    assert f"port {ports[busy]} is in use" in done.stderr
    assert str(ports["port" if busy == "preview_port" else "preview_port"]) not in done.stderr
    assert str(folder / ".eyeball" / "config.json") in done.stderr
    assert "--port" not in done.stderr and "--preview-port" not in done.stderr
    assert "this instance is on" not in done.stdout
    assert hostservers.live() == []


def test_a_listed_repo_served_by_hand_may_still_move(tmp_path, monkeypatch):
    class Stop(Exception):
        pass

    def choose(host, dashboard, preview, explicit):
        assert explicit is False
        raise Stop

    monkeypatch.chdir(_repo(tmp_path))
    monkeypatch.setattr(cli, "_choose_ports", choose)
    with pytest.raises(Stop):
        cli.main(["serve", "--no-window"])
