"""`eyeball uninstall`, on a computer of stand-ins: systemd, uv and transcribe
change files in a temporary home and nothing else."""

import io
import json
import os
import select
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from eyeball import (
    adoption, cli, config, hostservers, manager, runner, supervisor, voice_setup)
from eyeball.guide import uninstall, upgrade, voice
from eyeball.guide.person import Person
from eyeball.install import setup
from eyeball.repobook import Repo, RepoBook
from eyeball.runner import (
    DetachedManager, DetachedRunner, RunnerError, SystemdManager, SystemdRunner)
from eyeball.termlock import config_dir
from manager_fakes import Server, free_port

from .fakes import Terminal, nothing_real, program  # noqa: F401

pytestmark = pytest.mark.usefixtures("nothing_real")

REMOVE = "Remove Eyeball from this computer?"
DELETE = "Type delete to delete all of these"


class _Tty(io.StringIO):
    def isatty(self):
        return True


class Box:
    """A computer with Eyeball on it: a manager and projects run by systemd."""

    def __init__(self, base, monkeypatch, projects=("my-app", "shop"), source=None):
        self.monkeypatch = monkeypatch
        self.home = base / "home"
        self.home.mkdir(parents=True)
        for name, value in {
            "HOME": self.home, "XDG_CONFIG_HOME": self.home / ".config",
            "XDG_STATE_HOME": self.home / ".local" / "state",
            "PATH": self.home / ".local" / "bin",
        }.items():
            monkeypatch.setenv(name, str(value))
        for name in ("TRANSCRIBE_CONFIG_DIR", "EYEBALL_TERMINAL_SESSION"):
            monkeypatch.delenv(name, raising=False)
        self.calls, self.envs, self.broken = [], [], {}
        self.active = {}  # unit -> pid
        self.own_units = {}  # the person's -> (active, enabled)
        self.apps = ["eyeball", "other"]
        self.answers = {REMOVE: ["y"], DELETE: [""]}
        self.asked = []
        self.point = lambda name: None
        self.units = self.home / ".config" / "systemd" / "user"
        monkeypatch.setattr(sys, "stdin", _Tty())
        monkeypatch.setattr(os, "geteuid", lambda: 1000)
        monkeypatch.setattr(runner, "detect", lambda run=None: self.runner())
        monkeypatch.setattr(adoption, "find_units", lambda run: list(self.own_units))
        monkeypatch.setattr(adoption, "unit_state", lambda unit, run: self.own_units[unit])
        self._install_the_program(source)
        self.projects = [self.home / name for name in projects]
        self._install_eyeball()
        self.connect()
        self.calls.clear()
        self.talk()

    def runner(self):
        return SystemdRunner(run=self, exe="/opt/bin/eyeball")

    def _install_the_program(self, source):
        self.tool = self.home / ".local" / "share" / "uv" / "tools" / "eyeball"
        self.tool.mkdir(parents=True)
        where = f', directory = "{source}"' if source else ""
        (self.tool / "uv-receipt.toml").write_text(
            f'[tool]\nrequirements = [{{ name = "eyeball"{where} }}]\n')
        self.monkeypatch.setattr(sys, "prefix", str(self.tool))
        for name in ("uv", "transcribe"):
            program(self.home / ".local" / "bin" / name)

    def _install_eyeball(self):
        SystemdManager(run=self, exe="/opt/bin/eyeball").install()
        self.active["eyeball-manager.service"] = 4001
        for folder in self.projects:
            folder.mkdir()
            setup.run_init(folder)
            RepoBook().add(folder)
            self.runner().install_template()
            wants = self.units / "default.target.wants"
            wants.mkdir(exist_ok=True)
            unit = f"eyeball-repo@{folder.name}.service"
            (wants / unit).symlink_to(self.units / "eyeball-repo@.service")
            self.active[unit] = 5000
        RepoBook().update(lambda book: type(book)(book.settings, tuple(
            Repo(r.slug, r.path, at_boot=True) for r in book.repos)))
        for name in ("terminal_password", "remote_token", "machine_id"):
            (config_dir() / name).write_text("x")
        logs = self.home / ".local" / "state" / "eyeball"
        logs.mkdir(parents=True)
        (logs / "my-app.log").write_text("x")

    def connect(self, url="http://127.0.0.1:7391", **how):
        own = self.home / ".config" / "transcribe" / "config.json"
        own.parent.mkdir(parents=True, exist_ok=True)
        own.write_text('{"port": 7391}')
        voice_setup.saved_path().write_text(json.dumps({"url": url, **(how or {"token": "tok"})}))

    # -- the commands ------------------------------------------------------------

    def __call__(self, argv, **options):
        name = Path(argv[0]).name
        what = " ".join([name, *argv[1:]])
        self.point(f"before {what}")
        self.calls.append(what)
        self.envs.append(options.get("env"))
        broken = next((why for start, why in self.broken.items() if what.startswith(start)), None)
        code, out = (1, broken) if broken else getattr(self, f"_{name}")(argv[1:])
        self.point(f"after {what}")
        return subprocess.CompletedProcess(argv, code, out if not code else "", out)

    def _loginctl(self, words):
        assert words[0] == "show-user", words
        return 0, "Linger=yes\n"

    def _uv(self, words):
        if words == ["tool", "uninstall", "eyeball"]:
            self.tool.rename(self.home.parent / "removed")
            return 0, ""
        assert words == ["tool", "dir", "--bin"]
        return 0, str(self.home / ".local" / "bin")

    def _transcribe(self, words):
        if words == ["token", "list"]:
            return 0, "\n".join(self.apps)
        assert words == ["token", "revoke", "eyeball"]
        if "eyeball" not in self.apps:
            return 1, "no token"
        self.apps.remove("eyeball")
        return 0, ""

    def _systemctl(self, words):
        """As the real one: what has no unit file can't be stopped or disabled."""
        assert words[0] == "--user"
        verb, *rest = words[1:]
        unit = rest[-1] if rest else ""
        if verb == "daemon-reload" or verb == "reset-failed":
            return 0, ""
        if verb == "list-units":
            return 0, "".join(f"{u} loaded active running\n" for u in self.active
                              if u.startswith("eyeball-repo@"))
        if verb == "show" and "MainPID" in rest:
            return 0, f"MainPID={self.active.get(unit, 0)}\n"
        if verb == "show":
            state = "active" if unit in self.active else "inactive"
            return 0, f"ActiveState={state}\nSubState=running\nNRestarts=0\n"
        assert verb in ("disable", "stop") and "*" not in unit, words
        file = self.units / (f"{unit.split('@')[0]}@.service" if "@" in unit else unit)
        if not file.exists() and unit not in self.active:
            return 5, f"Unit {unit} not loaded."
        if verb == "disable":
            (self.units / "default.target.wants" / unit).unlink(missing_ok=True)
        if verb == "stop" or "--now" in rest:
            self.active.pop(unit, None)
        return 0, ""

    # -- the person --------------------------------------------------------------

    def talk(self):
        box = self

        class Speaker(Person):
            def __init__(self, log, stdin, stdout, run):
                super().__init__(log, io.StringIO(), io.StringIO(), run)
                box.person = self

            def _answer(self, prompt):
                self._put(prompt)
                [question] = [q for q in box.answers if prompt.startswith(q)]
                box.asked.append(question)
                box.point(question)
                answers = box.answers[question]
                answer = answers.pop(0) if len(answers) > 1 else answers[0]
                if callable(answer):
                    answer = answer()
                self._put(f"{answer}\n")
                return answer

            def forget_typed(self):
                pass

        self.monkeypatch.setattr(uninstall, "Person", Speaker)

    def go(self):
        code = uninstall.main(self)
        if hasattr(self, "person"):
            print(self.shown)  # pytest shows it for a test that fails
        return code

    @property
    def shown(self):
        return self.person.stdout.getvalue()

    def end(self):
        """Everything that is left, but for locks and the log."""
        files = {}
        for path in sorted(self.home.rglob("*")):
            name = str(path.relative_to(self.home))
            if name.endswith((".lock", "setup.log")):
                continue
            files[name] = (os.readlink(path) if path.is_symlink()
                           else path.read_bytes() if path.is_file() else None)
        return files, dict(self.active), list(self.apps)


@pytest.fixture
def box(tmp_path, monkeypatch):
    return Box(tmp_path, monkeypatch)


def _unchanged(box, before):
    assert box.end() == before
    assert not [c for c in box.calls if c.split()[1:2] != ["dir"] and any(
        word in c for word in ("disable", "stop", "revoke", "uninstall", "reload"))]


# -- before any change -----------------------------------------------------------


def test_enter_changes_nothing(box):
    before = box.end()
    everything = sorted(box.home.rglob("*"))
    box.answers[REMOVE] = [""]
    assert box.go() == 0
    _unchanged(box, before)
    assert sorted(box.home.rglob("*")) == everything  # no log and no lock either
    assert box.asked == [REMOVE]
    for told in ("Stop the repo manager", "eyeball-manager.service", "eyeball-repo@.service",
                 "my-app, shop", str(box.projects[0]), "transcribe.json",
                 "tool uninstall eyeball", "never added to the repo manager",
                 "Nothing was changed."):
        assert told in box.shown


@pytest.mark.parametrize("state", [("active", "disabled"), ("inactive", "enabled")])
def test_a_service_of_the_persons_own_stops_it(box, state):
    before = box.end()
    box.own_units["eyeball@old.service"] = state
    assert box.go() == 1
    assert "systemctl --user disable --now eyeball@old.service" in box.shown
    assert box.asked == []
    _unchanged(box, before)


def test_one_that_was_turned_off_does_not(box):
    """Its file stays, and systemd goes on listing it."""
    box.own_units["mine.service"] = ("inactive", "disabled")
    assert box.go() == 0
    assert "mine.service" in box.shown and "Eyeball is removed." in box.shown


def test_a_server_started_by_hand_stops_it(box):
    before = box.end()
    server = Server(box.projects[0])
    try:
        assert box.go() == 1
        assert f"port {server.port}" in box.shown and "Ctrl-C" in box.shown
        assert server.alive and box.asked == []
    finally:
        server.close()
    shutil.rmtree(hostservers.servers_dir())
    before_files, *_ = before
    assert {k: v for k, v in box.end()[0].items() if k in before_files} == before_files


def test_a_manager_started_by_hand_stops_it(box, monkeypatch):
    monkeypatch.setattr(hostservers, "manager",
                        lambda: hostservers.Entry("manager", 7399, os.getpid()))
    assert box.go() == 1
    assert "the repo manager, on port 7399" in box.shown and box.asked == []


def test_an_unfinished_move_stops_it(box):
    adoption.record_path().write_text("{")
    before = box.end()
    assert box.go() == 1
    assert "eyeball manager install" in box.shown and box.asked == []
    _unchanged(box, before)


def test_a_move_that_goes_on_stops_it(box):
    release = adoption.claim()
    try:
        assert box.go() == 1
    finally:
        release()
    assert "being moved" in box.shown and box.asked == []


def test_a_terminal_inside_eyeball_stops_it(box, monkeypatch, capsys):
    monkeypatch.setenv("EYEBALL_TERMINAL_SESSION", "abc")
    before = box.end()
    assert cli.main(["uninstall"]) == 1
    assert "outside Eyeball" in capsys.readouterr().err
    _unchanged(box, before)


@pytest.mark.parametrize("stdin,uid,says", [
    (io.StringIO("y\n"), 1000, "terminal"), (None, 1000, "terminal"), (_Tty(), 0, "root")])
def test_it_refuses_without_a_person(box, monkeypatch, capsys, stdin, uid, says):
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(os, "geteuid", lambda: uid)
    before = box.end()
    assert box.go() == 1
    assert says in capsys.readouterr().err
    _unchanged(box, before)


def test_a_damaged_list_or_a_silent_systemd_stops_it(box, monkeypatch):
    def broken(run=None):
        raise RunnerError("systemd did not answer")

    text = RepoBook().path.read_text()
    RepoBook().path.write_text("{")
    assert box.go() == 1 and "manager.json" in box.shown
    RepoBook().path.write_text(text)
    monkeypatch.setattr(runner, "detect", broken)
    assert box.go() == 1 and "systemd did not answer" in box.shown
    assert box.asked == []


# -- after the yes -----------------------------------------------------------------


def test_yes_removes_all_but_the_history(box):
    assert box.go() == 0
    files, active, apps = box.end()
    assert active == {} and apps == ["other"]
    assert not list(box.units.rglob("*.service"))
    for folder in box.projects:
        assert sorted(p.name for p in folder.iterdir()) == [".eyeball", ".gitignore"]
        assert (folder / ".eyeball" / "db.sqlite").exists()
    assert not voice_setup.saved_path().exists()
    assert (config_dir() / "terminal_password").exists()
    assert [(r.slug, r.at_boot) for r in RepoBook().read().repos] == [
        ("my-app", False), ("shop", False)]
    assert not box.tool.exists()
    assert box.calls[-1].endswith("uv tool uninstall eyeball")
    assert box.envs[-1]["UV_TOOL_DIR"] == str(box.tool.parent)
    stays = box.shown.split("What stays on this computer:")[1]
    for told in (".eyeball", str(config_dir()), "Claude Code, Tailscale and uv",
                 "uv tool uninstall transcribe-service", "loginctl disable-linger"):
        assert told in stays
    assert box.shown.endswith("Eyeball is removed.\n")
    log = config_dir() / "setup.log"
    assert log.stat().st_mode & 0o777 == 0o600 and "Taking Eyeball out" in log.read_text()


@pytest.mark.parametrize("typed", ["", "y", "Delete", "deleted"])
def test_only_the_word_deletes(box, typed):
    box.answers[DELETE] = [typed]
    assert box.go() == 0
    assert "They stay." in box.shown
    assert RepoBook().path.exists()
    assert all((folder / ".eyeball" / "db.sqlite").exists() for folder in box.projects)


def test_delete_takes_the_history_and_the_settings(box):
    box.answers[DELETE] = ["delete"]
    assert box.go() == 0
    named = box.shown.split("It deletes:")[1].split(DELETE)[0]
    for folder in (*(p / ".eyeball" for p in box.projects), config_dir(),
                   box.home / ".local" / "state" / "eyeball"):
        assert str(folder) in named and not folder.exists()
    assert all(list(folder.iterdir()) == [] for folder in box.projects)


def test_delete_leaves_files_of_the_persons_own(box):
    token = config_dir() / "my-token"
    token.write_text("secret")
    (config_dir() / "certs").mkdir()
    box.connect(token_file=str(token))
    box.answers[DELETE] = ["delete"]
    assert box.go() == 0
    assert sorted(p.name for p in config_dir().iterdir()) == ["certs", "my-token"]
    assert "certs, my-token" in box.shown and token.read_text() == "secret"
    assert "eyeball" in box.apps and "transcribe token revoke eyeball" in box.shown


def test_delete_never_follows_a_link(box, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    history = box.projects[0] / ".eyeball"
    for path in (history, config_dir()):
        path.rename(outside / path.name)
        path.symlink_to(outside / path.name)
    box.answers[DELETE] = ["delete"]
    assert box.go() == 0
    assert not history.is_symlink() and not config_dir().is_symlink()
    assert (outside / ".eyeball" / "db.sqlite").exists()
    assert (outside / "eyeball" / "manager.json").exists()
    assert box.shown.count("only the link") == 2


@pytest.mark.parametrize("where", ["/", "~", "relative", "HOME", "HOME/.."])
def test_a_list_that_names_no_project_costs_nothing(box, where):
    setup.run_init(box.home)
    text = RepoBook().path.read_text()
    path = where.replace("HOME", str(box.home))
    RepoBook().path.write_text(text.replace(str(box.projects[0]), path))
    kept = [box.home / name for name in (".eyeball/db.sqlite", ".mcp.json", ".gitignore")]
    box.answers[DELETE] = ["delete"]
    assert box.go() == 0
    assert "it is left alone" in box.shown
    assert all(file.exists() for file in kept)
    assert (box.projects[0] / ".eyeball" / "db.sqlite").exists()
    assert not (box.projects[1] / ".eyeball").exists()


def test_a_project_inside_the_folder_of_another_is_not_deleted(box):
    inner = box.projects[0] / ".eyeball" / "inner"
    inner.mkdir()
    RepoBook().add(inner)
    box.answers[DELETE] = ["delete"]
    assert box.go() == 0
    assert inner.exists() and "stays in any case" in box.shown


def test_a_missing_folder_is_told(box):
    shutil.rmtree(box.projects[0])
    assert box.go() == 0
    assert "its folder is not there" in box.shown and box.active == {}


def test_a_file_that_cannot_be_read_is_told_before_and_after(box):
    (box.projects[0] / ".mcp.json").write_text("{,}")
    assert box.go() == 0
    before, after = box.shown.split(REMOVE)
    assert "will stay as it is" in before and "SKIPPED .mcp.json" in after
    assert (box.projects[0] / ".mcp.json").read_text() == "{,}"


def test_open_terminals_are_told_and_new_ones_asked_about(box):
    server = Server(box.projects[0], slug="my-app", sessions=1)
    more = []

    def opened():
        more.append(Server(box.projects[1], slug="shop", sessions=2))
        box.active["eyeball-repo@shop.service"] = more[0].process.pid
        return ""

    try:
        box.active["eyeball-repo@my-app.service"] = server.process.pid
        box.answers = {REMOVE: ["y", ""], DELETE: [opened]}
        before = box.end()[0]
        assert box.go() == 0
        first, second = box.shown.split("More terminals were opened meanwhile.")
        assert "my-app: 1 open terminal or chat\n" in first and "shop: 2 open terminals or chats" in second
        assert "shop: " not in first.split("These open terminals and chats end")[1]
        assert box.end()[0].items() >= before.items() and "Nothing was changed." in second
    finally:
        for one in (server, *more):
            one.close()


# -- what happens while a question is open -------------------------------------------


def test_a_server_started_by_hand_meanwhile_stops_it(box):
    started = []

    def start():
        started.append(Server(box.projects[0]))
        return "delete"

    before = box.end()[0]
    box.answers[DELETE] = [start]
    try:
        assert box.go() == 1
        assert "Nothing was changed" in box.shown and f"port {started[0].port}" in box.shown
        assert box.end()[0].items() >= before.items() and len(box.active) == 3
    finally:
        for server in started:
            server.close()


def test_a_service_turned_on_meanwhile_stops_it(box):
    def turn_on():
        box.own_units["mine.service"] = ("active", "enabled")
        return "delete"

    before = box.end()
    box.answers[DELETE] = [turn_on]
    assert box.go() == 1
    assert "systemctl --user disable --now mine.service" in box.shown
    _unchanged(box, before)


def test_a_move_that_broke_off_meanwhile_stops_it(box):
    def broke_off():
        adoption.record_path().write_text("{")
        return "delete"

    box.answers[DELETE] = [broke_off]
    assert box.go() == 1
    assert "eyeball manager install" in box.shown
    assert adoption.record_path().read_text() == "{" and len(box.active) == 3


@pytest.mark.parametrize("where", ["", ".eyeball/inner"])
def test_a_server_started_during_the_work_keeps_its_project(box, where):
    """After all was checked: when the project itself is stopped."""
    started = []
    folder = box.projects[0] / where
    (folder / ".eyeball").mkdir(parents=True, exist_ok=True)

    def point(name):
        if name == "after systemctl --user stop eyeball-repo@my-app.service" and not started:
            started.append(Server(folder))

    box.point = point
    box.answers[DELETE] = ["delete"]
    try:
        assert box.go() == 1
        assert f"port {started[0].port}" in box.shown and box.tool.exists()
        assert (box.projects[0] / ".mcp.json").exists()
        assert (box.projects[0] / ".eyeball" / "db.sqlite").exists()
        assert not (box.projects[1] / ".eyeball").exists() and RepoBook().path.exists()
    finally:
        for server in started:
            server.close()


def test_a_skill_edited_meanwhile_is_kept(box):
    skill = box.projects[0] / setup.SKILL

    def edit():
        skill.write_text("mine")
        return "delete"

    box.answers[DELETE] = [edit]
    assert box.go() == 0
    kept = box.projects[0] / ".eyeball" / "SKILL.md.kept"
    assert [p.name for p in kept.parent.iterdir()] == [kept.name] and kept.read_text() == "mine"
    assert str(kept.parent) in box.shown.split("What stays on this computer:")[1]


def test_kept_skills_are_named_in_the_question(box):
    kept = box.projects[0] / ".eyeball" / "SKILL.md.kept-2"
    kept.write_text("mine")
    box.answers[DELETE] = ["delete"]
    assert box.go() == 0
    assert str(kept) in box.shown.split("It deletes:")[1].split(DELETE)[0]
    assert not kept.parent.exists()


def test_settings_that_were_not_shown_are_kept(box):
    real = box.home / "real"
    config_dir().rename(real)
    config_dir().symlink_to(real)

    def swap():
        config_dir().unlink()
        real.rename(config_dir())
        return "delete"

    box.answers[DELETE] = [swap]
    assert box.go() == 0
    assert (config_dir() / "terminal_password").exists()
    assert f"{config_dir()} stays" in box.shown


def test_a_disk_in_eyeballs_folder_is_told_before_the_question(box, monkeypatch):
    folder = box.projects[0] / ".eyeball"
    listed = box.home.parent / "mountinfo"
    listed.write_text(f"40 33 8:1 /data {folder}/logs rw - ext4 /dev/sda1 rw\n")
    monkeypatch.setattr(setup, "_MOUNTINFO", listed)
    box.answers[DELETE] = ["delete"]
    assert box.go() == 0
    before = box.shown.split(DELETE)[0]
    assert f"{folder}/logs" in before and "stays" in before
    assert str(folder) not in before.split("It deletes:")[1]
    assert (folder / "db.sqlite").exists() and not (box.projects[1] / ".eyeball").exists()


@pytest.mark.parametrize("typed", ["", "delete"])
def test_dev_servers_that_go_on_are_told(box, typed):
    """They outlive the server of their project on purpose."""
    process = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        record = {"name": "web", "pid": process.pid, "pgid": process.pid, "started_at": "",
                  "signature": supervisor.process_signature(process.pid), "command": "npm run dev"}
        (box.projects[0] / ".eyeball" / "services.state.json").write_text(
            json.dumps({"web": record, "gone": {**record, "name": "gone", "signature": "1"}}))
        box.answers[DELETE] = [typed]
        assert box.go() == 0
        for part in (box.shown.split(REMOVE)[0], box.shown.split("What stays on this")[1]):
            assert f"my-app: web (process {process.pid})" in part and "gone" not in part
        assert process.poll() is None
    finally:
        process.communicate()


def test_the_list_says_that_empty_files_go(box):
    box.answers[REMOVE] = [""]
    box.go()
    assert "and the file, if nothing else is in it" in box.shown


@pytest.mark.parametrize("what", ["project", "history", "logs", "settings"])
def test_what_it_may_not_look_at_is_explained(box, what):
    folder = {"project": box.projects[0], "history": box.projects[0] / ".eyeball",
              "logs": box.home / ".local" / "state" / "eyeball", "settings": config_dir()}[what]
    box.answers[DELETE] = ["delete"]
    folder.chmod(0)
    try:
        code = box.go()
        assert "Permission denied" in box.shown and str(folder) in box.shown
        assert code == (0 if what == "logs" else 1)
    finally:
        folder.chmod(0o700)
    assert any(folder.iterdir())


# -- failures ------------------------------------------------------------------------


@pytest.mark.parametrize("command", [
    "systemctl --user disable --now eyeball-manager", "systemctl --user stop eyeball-repo@shop",
    "transcribe token list", "transcribe token revoke", "uv tool uninstall"])
@pytest.mark.parametrize("typed", ["", "delete"])
def test_a_failure_keeps_the_program_and_a_second_run_finishes(
        box, tmp_path, monkeypatch, command, typed):
    box.answers[DELETE] = [typed]
    box.broken[command] = "it failed"
    assert box.go() == 1
    assert box.tool.exists()
    if command.startswith("uv"):
        assert box.shown.endswith("still here. To remove it, run: uv tool uninstall eyeball\n")
    else:
        assert "To finish, run: eyeball uninstall" in box.shown
        assert RepoBook().path.exists() and not [c for c in box.calls if c.startswith("uv")]
    box.broken.clear()
    assert box.go() == 0
    found = box.end()
    whole = Box(tmp_path / "whole", monkeypatch)
    whole.answers[DELETE] = [typed]
    assert whole.go() == 0
    assert _portable(found, box) == _portable(whole.end(), whole)


def test_one_project_that_cannot_be_cleaned_does_not_keep_the_others(box):
    (box.projects[0] / ".claude").chmod(0o500)
    try:
        box.answers[DELETE] = ["delete"]
        assert box.go() == 1
    finally:
        (box.projects[0] / ".claude").chmod(0o700)
    assert "my-app: " in box.shown and box.tool.exists() and RepoBook().path.exists()
    assert not (box.projects[1] / ".eyeball").exists()
    assert box.go() == 0


def test_a_list_that_changed_after_the_question_stops_it(box):
    def changed():
        (box.home / "third").mkdir()
        RepoBook().add(box.home / "third")
        return ""

    box.answers[DELETE] = [changed]
    assert box.go() == 1
    assert "list of projects changed" in box.shown
    assert (box.projects[0] / ".mcp.json").exists()


# -- transcribe --------------------------------------------------------------------------


def test_a_token_from_elsewhere_is_not_revoked_here(box):
    box.connect("http://me:pw@gpu.example:7390", token="tok")
    assert box.go() == 0
    assert "eyeball" in box.apps
    assert "at gpu.example:7390" in box.shown and "pw" not in box.shown.replace("pwd", "")
    assert not [c for c in box.calls if c.startswith("transcribe")]


@pytest.mark.parametrize("typed", ["", "delete"])
@pytest.mark.parametrize("how", [
    {"url": "http://gpu.example:7390", "token": "tok"},
    {"token_file": "/somewhere/token"}, "no transcribe here", "unreadable"])
def test_access_that_is_not_taken_back_stays_with_the_settings(box, how, typed):
    """Its token cannot be read again where it came from, so it goes only on `delete`."""
    file = voice_setup.saved_path()
    if how == "unreadable":
        file.write_text("{")
    elif how == "no transcribe here":
        (box.home / ".local" / "bin" / "transcribe").unlink()
    else:
        box.connect(**how)
    before = file.read_bytes()
    box.answers[DELETE] = [typed]
    assert box.go() == 0
    assert "eyeball" in box.apps
    asked, _, after = box.shown.partition(REMOVE)
    assert f"elete {file}" not in asked and "is disconnected from transcribe" not in after
    stays = after.split("What stays on this computer:")[1]
    if typed:
        assert not file.exists() and str(file) not in stays
    else:
        assert file.read_bytes() == before and str(file) in stays


def test_a_new_install_finds_that_access(box, monkeypatch):
    box.connect("http://gpu.example:7390", token="tok")
    assert box.go() == 0
    monkeypatch.setattr(voice_setup, "health", lambda url: "ready")
    monkeypatch.setattr(voice_setup, "check_token", lambda url, token: "ok")
    assert voice.as_projects_see_it() == ("ready", None)
    assert voice._locate() == ("http://gpu.example:7390", "ready")


def test_no_connection_to_transcribe_is_no_matter(box):
    voice_setup.saved_path().unlink()
    assert box.go() == 0
    assert not [c for c in box.calls if c.startswith("transcribe")] and "eyeball" in box.apps


# -- how it was installed ------------------------------------------------------------------


def test_the_folder_it_was_installed_from_is_named_and_stays(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    box = Box(tmp_path, monkeypatch, source=source)
    assert box.go() == 0
    assert f"installed from: {source}" in box.shown and source.exists()


def test_without_uv_tool_it_says_what_to_do(box, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "venv"))
    assert box.go() == 0
    assert box.shown.split(REMOVE)[0].count("the way you installed it") == 1
    assert "the way you installed it" in box.shown.split(REMOVE)[1] and box.tool.exists()
    assert not [c for c in box.calls if c.endswith("uninstall eyeball")]


def test_a_uv_that_is_gone_is_told(box):
    (box.home / ".local" / "bin" / "uv").unlink()
    assert box.go() == 1
    assert "was not found" in box.shown.split(REMOVE)[0]
    assert "uv tool uninstall eyeball" in box.shown.split("not found")[-1]


def test_without_systemd_there_is_no_service_to_remove(box, monkeypatch):
    monkeypatch.setattr(runner, "detect", lambda run=None: DetachedRunner())
    taken = []
    monkeypatch.setattr(manager, "take_down", taken.append)
    assert box.go() == 0
    assert len(taken) == 1 and not [c for c in box.calls if c.startswith(("system", "login"))]
    assert "linger" not in box.shown and "service of the projects" not in box.shown


def test_units_of_somebody_else_are_left_alone(box):
    """Under the names of ours, and off."""
    for name in ("eyeball-repo@.service", "eyeball-manager.service"):
        (box.units / name).write_text("[Unit]\nDescription=mine\n")
    box.own_units["eyeball-manager.service"] = ("inactive", "disabled")
    box.active = {"eyeball-repo@my-app.service": 77}
    assert box.go() == 0
    assert sorted(p.name for p in box.units.glob("*.service")) == [
        "eyeball-manager.service", "eyeball-repo@.service"]
    assert box.active == {"eyeball-repo@my-app.service": 77}


def test_a_new_install_finds_the_history(box):
    folder = box.projects[0]
    before = config.server_id(folder / ".eyeball")
    assert box.go() == 0
    setup.run_init(folder)
    assert (folder / ".mcp.json").exists() and config.server_id(folder / ".eyeball") == before
    assert box.runner().install_template() is True


# -- interrupted, and run again ----------------------------------------------------------


def _portable(end, box):
    """Without what differs between two computers by itself."""
    files, active, apps = end
    here = str(box.home).encode()
    return ({name: content.replace(here, b"HOME") if isinstance(content, bytes) else content
             for name, content in files.items() if not name.endswith((".sqlite", "config.json"))},
            {name for name in files}, active, apps)


def _go_with_points(box, monkeypatch, at=None):
    """Presses Ctrl-C at the point `at`: around each question, each command, and
    each change to a file, also those inside a folder that is deleted."""
    passed = []

    def point(name):
        passed.append(name)
        if len(passed) - 1 == at:
            raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        for module, name in ((os, "unlink"), (os, "rmdir"), (os, "replace"), (Path, "touch")):
            real = getattr(module, name)

            def around(*args, _real=real, _name=name, **options):
                point(f"before {_name} {args[0]}")
                answer = _real(*args, **options)
                point(f"after {_name} {args[0]}")
                return answer

            patch.setattr(module, name, around)
        box.point = point
        try:
            code = box.go()
        finally:
            box.point = lambda name: None
    return code, passed


@pytest.mark.parametrize("typed", ["", "delete"])
def test_ctrl_c_anywhere_and_a_second_run_end_the_same(tmp_path, monkeypatch, typed):
    def computer(name):
        box = Box(tmp_path / name, monkeypatch, projects=("my-app",))
        (box.projects[0] / ".claude/skills/eyeball/SKILL.md").write_text("mine")
        box.answers[DELETE] = [typed]
        return box

    whole = computer("whole")
    code, points = _go_with_points(whole, monkeypatch)
    assert code == 0 and len(points) > 60
    expected = _portable(whole.end(), whole)
    for at, name in enumerate(points):
        box = computer(str(at))
        before = box.end()
        assert _go_with_points(box, monkeypatch, at)[0] == 130, name
        if "Nothing was changed." in box.shown:
            _unchanged(box, before)
        else:
            assert "To finish" in box.shown or "To remove it" in box.shown, name
        if box.tool.exists():  # else there is no program to run again
            assert box.go() == 0, (name, box.shown)
        assert _portable(box.end(), box) == expected, name
        shutil.rmtree(box.home)


# -- the real process ----------------------------------------------------------------------


def _waits(terminal):
    """Whether it shows nothing more by itself."""
    return not select.select([terminal._master], [], [], 1.5)[0] and terminal.process.poll() is None


def test_the_real_program_ends_the_real_manager_and_project(tmp_path, monkeypatch):
    """Where there is no systemd. Only uv is a stand-in."""
    home, bin_ = Path.home(), tmp_path / "bin"
    tool = tmp_path / "tools" / "eyeball"
    tool.mkdir(parents=True)
    (tool / "uv-receipt.toml").write_text('[tool]\nrequirements = [{ name = "eyeball" }]\n')
    program(bin_ / "uv", f'[ "$*" = "tool uninstall eyeball" ] && /bin/rm "{tool}/uv-receipt.toml"')
    monkeypatch.setenv("PATH", str(bin_))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv(manager._PORT_VARIABLE, str(free_port()))
    folder = home / "my-app"
    folder.mkdir()
    port = free_port()
    config.save(folder / ".eyeball", {"port": port, "preview_port": free_port()})
    setup.run_init(folder)
    RepoBook().add(folder)
    process = DetachedManager()
    try:
        process.start(process.NAME)
        DetachedRunner().start("my-app")
        deadline = time.monotonic() + 30
        while not (hostservers.manager() and hostservers.live()):
            assert time.monotonic() < deadline
            time.sleep(0.05)
        code = f"import sys; sys.prefix = {str(tool)!r}; from eyeball import cli; "
        code += "sys.exit(cli.main(['uninstall']))"
        with Terminal(tmp_path / "unused", code) as terminal:
            terminal.wait_for(f"{REMOVE} [y/N] ", 30)
            terminal.type("\n")
            terminal.wait_for("Nothing was changed.")
            assert terminal.process.wait(20) == 0
        assert hostservers.manager() and hostservers.live() and tool.joinpath(
            "uv-receipt.toml").exists()
        with Terminal(tmp_path / "unused", code) as terminal:
            terminal.type("y\n")  # before there is a question: it must not answer one
            terminal.wait_for(f"{REMOVE} [y/N] ", 30)
            assert _waits(terminal)
            terminal.type("y\ndelete\n")
            terminal.wait_for("or press Enter to keep them: ")
            assert _waits(terminal) and hostservers.manager() and hostservers.live()
            assert (folder / ".eyeball" / "db.sqlite").exists()
            terminal.type("delete\n")
            shown = terminal.wait_for("Eyeball is removed.", 90)
            assert terminal.process.wait(20) == 0
        print(shown)
        assert hostservers.manager() is None and hostservers.live() == []
        assert process.pid(process.NAME) is None and DetachedRunner().pid("my-app") is None
        assert list(folder.iterdir()) == [] and not (tool / "uv-receipt.toml").exists()
    finally:
        DetachedRunner().stop("my-app")
        process.stop(process.NAME)
        for child in runner._children.values():  # they ended, but nobody has looked
            child.wait(10)
        runner._children.clear()


# -- .gitignore, and a .eyeball that is not a folder ------------------------------------


def test_the_line_in_gitignore_is_named_where_only_a_link_goes(box, tmp_path):
    history = box.projects[0] / ".eyeball"
    history.rename(tmp_path / "outside")
    history.symlink_to(tmp_path / "outside")
    box.answers[DELETE] = ["delete"]
    assert box.go() == 0
    named = box.shown.split("It deletes:")[1].split(DELETE)[0]
    [line] = [line for line in named.splitlines() if f"{history} " in line]
    assert "only the link" in line and "its line in .gitignore, and that file" in line
    assert not (box.projects[0] / ".gitignore").exists()


def test_the_line_in_gitignore_is_named_where_there_is_no_history(box):
    shutil.rmtree(box.projects[0] / ".eyeball")
    assert box.go() == 0
    before = box.shown.split(REMOVE)[0]
    named = before.split("out of .gitignore")[1].split("\n  ", 1)[1]
    assert str(box.projects[0]) in named.split("Remove the program")[0]
    assert "the file, if nothing else is in it" in before.split("out of .gitignore")[1]
    assert "shop: " not in before.split("out of .gitignore")[1]
    assert not (box.projects[0] / ".gitignore").exists()
    assert (box.projects[1] / ".gitignore").exists()


@pytest.mark.parametrize("why", ["history", "changed skill", "no line"])
def test_the_line_in_gitignore_is_not_named_where_it_stays(box, why):
    if why != "history":
        shutil.rmtree(box.projects[0] / ".eyeball")
    if why == "changed skill":  # it is moved to .eyeball, which has to stay out of git
        (box.projects[0] / setup.SKILL).write_text("mine")
    if why == "no line":
        (box.projects[0] / ".gitignore").write_text("other\n")
    kept = (box.projects[0] / ".gitignore").read_text()
    assert box.go() == 0
    assert "out of .gitignore" not in box.shown.split(REMOVE)[0]
    assert (box.projects[0] / ".gitignore").read_text() == kept


@pytest.mark.parametrize("linked", [
    ".claude", ".claude/skills", ".claude/skills/eyeball", ".claude/skills/eyeball/SKILL.md"])
def test_the_line_in_gitignore_is_named_where_a_changed_skill_is_linked(box, tmp_path, linked):
    """Such a skill is not moved to .eyeball, so nothing keeps the line."""
    project = box.projects[0]
    shutil.rmtree(project / ".eyeball")
    (project / setup.SKILL).write_text("mine")
    (project / linked).rename(tmp_path / "elsewhere")
    (project / linked).symlink_to(tmp_path / "elsewhere")
    assert box.go() == 0
    assert "out of .gitignore" in box.shown.split(REMOVE)[0]
    assert not (project / ".gitignore").exists() and not (project / ".eyeball").exists()


@pytest.mark.parametrize("typed", ["", "delete"])
def test_an_eyeball_that_is_a_file_is_told_before_the_question(box, typed):
    file = box.projects[0] / ".eyeball"
    shutil.rmtree(file)
    file.write_text("mine")
    (box.projects[0] / setup.SKILL).write_text("changed")
    box.answers[DELETE] = [typed]
    assert box.go() == 0
    before = box.shown.split(REMOVE)[0]
    assert f"{file} is not a folder" in before and "stays" in before
    assert file.read_text() == "mine"
    assert (box.projects[0] / setup.SKILL).exists() == (typed == "")
    assert "Eyeball is removed." in box.shown


@pytest.mark.parametrize("typed", ["", "delete"])
def test_a_note_of_an_unfinished_upgrade_goes(box, typed):
    """The next install would count as that upgrade, and ask nothing."""
    upgrade.path().write_text("0.2.0\n\n")
    box.answers[DELETE] = [typed]
    assert box.go() == 0
    assert not upgrade.path().exists() and config_dir().exists() == (typed == "")
