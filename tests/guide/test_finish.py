"""The end of setup: restarts, the page, a first device, and the summary."""

import os
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from eyeball import adoption, cli, hostservers, manager_app, pairall
from eyeball.guide import finish, phone, voice
from eyeball.guide.managerapi import ManagerApi
from eyeball.guide.person import Stop
from eyeball.repobook import Network, RepoBook
from eyeball.runner import RunnerError, SystemdRunner

from .fakes import FakeManager, Talk, nothing_real, program, setup_with  # noqa: F401

pytestmark = pytest.mark.usefixtures("nothing_real")

LINK = "http://my-box.example.ts.net:7307/login?token=tok-secret-123"
ASK = "Restart them now? Their open terminals and chats end. [y/N]"
PAIR = "eyeball://connect?host=my-box.example.ts.net&manager=c2VjcmV0"
SCAN = "Scan it with your phone's camera"
SHOW = "Show a code to connect a phone now? [y/N]"
GO = "Press Enter to go on."
SMALL = "This window is too small to show the code"
LARGER = "Press Enter when the window is larger."
CODE = "\u2580"  # what the code is drawn with
OUTSIDE = "In a terminal outside Eyeball, run: eyeball setup"
OPEN = "Eyeball is open to your other devices, over Tailscale only"
SECRETS = ("tok-secret", "/login")


class Window(Talk):
    """A Talk whose output is a terminal; `w` gives it a large window."""

    def __init__(self, folder, *lines):
        super().__init__(folder, *lines)
        self._stdout.isatty = lambda: True


def row(slug, state="running", **more):
    return {"slug": slug, "path": f"/home/me/{slug}", "state": state, "port": 7317,
            "preview_port": 7318, "outdated": False, "restart_needed": False, "remote": False,
            "custom_address": False, "log": [], **more}


def device(name="Linux Firefox", state="pending", **more):
    return {"id": f"id-{len(name)}", "name": name, "kind": "owner", "state": state,
            "last_ip": "100.64.0.9", "first_ip": "100.64.0.9", **more}


class World(FakeManager):
    """A manager that restarts, with projects that restart."""

    def __init__(self):
        self.machine = {
            "instance": "1", "name": "my-box", "boot_supported": True, "network_error": None,
            "network_host": "127.0.0.1", "tailscale": None, "remote": False,
            "restart_needed": False}
        self.settings = {
            "network": {"host": "127.0.0.1", "allowed_hosts": [], "tls_cert": None,
                        "tls_key": None},
            "terminal": False, "voice": False, "terminal_password": False}
        self.rows = []
        self.sessions = {}  # open terminals by project; None: nobody knows
        self.comes_up_as = {}  # the state of a project after its restart
        self.devices = []
        self.units = {}  # of the person's own, with how they are
        self.inside = {}  # the processes of each
        self.live = []  # the servers on record
        self.silent = ()  # ports that do not answer on Tailscale
        self.running = SimpleNamespace(version="2.0")
        self.after_restart = lambda: None
        super().__init__({
            "GET /api/repos": lambda _: (200, {"machine": self.machine, "repos": self.rows}),
            "GET /api/settings": lambda _: (200, self.settings),
            "GET /api/devices": lambda _: (200, {"devices": self.devices}),
            "GET /api/login-link": (200, {"url": LINK}),
            "GET /api/phone-link": (200, {"link": PAIR, "host": "my-box", "app": "1.1.0"}),
            "POST /api/restart": lambda _: (self.restart(), (202, {"ok": True}))[1]})

    def restart(self):
        self.machine.update(
            instance=self.machine["instance"] + "1", restart_needed=False,
            network_host=self.settings["network"]["host"],
            remote=self.settings["network"]["host"] != "127.0.0.1")
        self.running.version = "2.0"
        self.after_restart()

    def add(self, *rows):
        for one in rows:
            self.rows.append(one)
            self.answers[f"POST /api/repos/{one['slug']}/restart"] = (
                lambda body, one=one: self._restart(one, body))
        return self

    def _restart(self, one, body):
        count = self.sessions.get(one["slug"], 0)
        if count != 0 and not body["confirm"]:
            return 409, {"detail": "open terminal sessions would end", "sessions": count}
        one.update(outdated=False, restart_needed=False,
                   remote=self.machine["remote"],
                   state=self.comes_up_as.get(one["slug"], "running"))
        return 202, {"ok": True}

    def save_host(self, host):
        self.settings["network"]["host"] = host
        RepoBook().update(lambda old: replace(
            old, settings=replace(old.settings, network=Network(host))))

    def opened(self, restarted=True, **settings):
        """Saved so that the phone can come in."""
        self.save_host("tailscale")
        self.settings.update(terminal_password=True, **settings)
        self.machine.update(tailscale="100.64.0.7", restart_needed=not restarted)
        if restarted:
            self.machine.update(network_host="tailscale", remote=True)
        return self

    def asks(self, name="Linux Firefox", **more):
        """A device waits, until the person has decided."""
        one = device(name, **more)
        self.devices.insert(0, one)
        for what, state in (("allow", "allowed"), ("deny", "denied")):
            self.answers[f"POST /api/devices/{one['id']}/{what}"] = (
                lambda _, state=state: (one.update(state=state), (200, one))[1])
        return one

    @property
    def changes(self):
        return [(what.removeprefix("POST /api/"), body) for what, body in self.requests
                if not what.startswith("GET")]


@pytest.fixture
def w(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(cli, "eyeball_version", lambda: "2.0")
    monkeypatch.setattr(finish, "_ANSWER_SECONDS", 0.6)
    monkeypatch.setattr(finish, "_START_SECONDS", 0.6)
    monkeypatch.setattr(finish, "_POLL_SECONDS", 0.01)
    monkeypatch.setattr(finish, "_size", lambda stream: (100, 50))
    monkeypatch.setenv("TERM", "xterm")
    with World() as world:
        monkeypatch.setattr(hostservers, "manager", lambda: world.running)
        monkeypatch.setattr(
            manager_app, "open_sessions", lambda repo, port: world.sessions.get(repo.slug, 0))
        monkeypatch.setattr(adoption, "find_units", lambda run: list(world.units))
        monkeypatch.setattr(adoption, "unit_state", lambda unit, run: world.units[unit])
        monkeypatch.setattr(finish, "_runs_in", lambda unit, pid: pid in world.inside.get(unit, ()))
        monkeypatch.setattr(hostservers, "live", lambda: list(world.live))
        monkeypatch.setattr(
            phone, "answers_on_tailscale", lambda *where: where[1] not in world.silent)
        yield world


@pytest.fixture
def no_screen(monkeypatch):
    monkeypatch.delenv("DISPLAY")


def go(w, talk, runner=None, **settings):
    s = setup_with(talk, runner, manager_log="the-log-command", **settings)
    s.api = ManagerApi(w.port)
    finish.run(s)
    return s


def summary(talk):
    return talk.shown.split("What works:")[-1] if "What works:" in talk.shown else talk.shown


def stops(w, talk, **settings):
    s = setup_with(talk, manager_log="the-log-command", **settings)
    s.api = ManagerApi(w.port)
    with pytest.raises(Stop) as why:
        finish.run(s)
    return s, str(why.value)


# -- the manager -----------------------------------------------------------------


@pytest.mark.parametrize("marked", [False, True])
def test_the_manager_restarts_only_when_needed_or_marked(tmp_path, w, marked):
    """The step that brings it up marks one that an upgrade did not start anew."""
    w.add(row("my-app"))
    talk = Talk(tmp_path)
    go(w, talk, restart_manager=marked)
    assert w.changes == [("restart", None)] * marked and "[y/N]" not in talk.shown


@pytest.mark.parametrize("before", [{"restart_needed": True}, {"network_host": "0.0.0.0"}, "1.0"])
def test_the_manager_restarts_for_what_is_saved_or_a_new_version(tmp_path, w, before):
    """Also what an interrupted setup left: nothing here was marked in this run."""
    if before == "1.0":
        w.running.version = before
    else:
        w.machine.update(before)
    go(w, Talk(tmp_path))
    assert w.changes == [("restart", None)] and w.machine["instance"] == "11"


def test_one_that_is_not_on_record_restarts_only_when_marked(tmp_path, w, monkeypatch):
    monkeypatch.setattr(hostservers, "manager", lambda: None)
    go(w, Talk(tmp_path))
    assert w.changes == []
    go(w, Talk(tmp_path), restart_manager=True)
    assert w.changes == [("restart", None)]


@pytest.mark.parametrize("upgraded", [True, False])
def test_a_manager_that_does_not_come_back(tmp_path, w, upgraded):
    w.running.version = "1.0"
    w.after_restart = lambda: w.answers.update({"GET /api/repos": (503, {})})
    talk = Talk(tmp_path)
    with pytest.raises(Stop) as stop:
        go(w, talk, upgraded=upgraded, previous="uv tool install eyeball==1.0")
    assert "the-log-command" in str(stop.value) and "eyeball setup" in str(stop.value)
    assert ("uv tool install eyeball==1.0" in talk.shown) is upgraded
    assert "uv tool install" not in talk.logged


def test_one_that_waits_for_its_tailscale_address_gets_the_time(tmp_path, w, monkeypatch):
    monkeypatch.setattr(cli, "TAILNET_WAIT", 10.0)
    monkeypatch.setattr(finish, "_ANSWER_SECONDS", 0.1)
    w.save_host("100.64.0.7")
    w.machine["restart_needed"] = True
    answer = w.answers["GET /api/repos"]

    def away():
        back = time.monotonic() + 0.7
        w.answers["GET /api/repos"] = lambda body: (
            answer(body) if time.monotonic() > back else (503, {}))

    w.after_restart = away
    talk = Talk(tmp_path)
    go(w, talk)
    assert "3 minutes" in talk.shown and "To remove Eyeball" in talk.shown


def test_an_old_one_that_stays_is_not_called_new(tmp_path, w):
    w.opened(restarted=False)
    w.answers["POST /api/restart"] = (202, {"ok": True})
    s = go(w, Talk(tmp_path))
    assert OPEN not in s.works
    assert any("Restarting the repo manager" in what for what, _ in s.skipped)


def test_a_refused_restart_is_said_and_setup_goes_on(tmp_path, w):
    w.machine["restart_needed"] = True
    w.answers["POST /api/restart"] = (409, {"detail": "a service is being moved"})
    talk = Talk(tmp_path)
    s = go(w, talk)
    assert "a service is being moved" in talk.shown and len(s.skipped) == 1


@pytest.mark.parametrize("answer", [404, 405])
def test_one_too_old_to_restart_itself_is_restarted_by_systemd(tmp_path, w, monkeypatch, answer):
    w.running.version = "0.1"
    w.answers["POST /api/restart"] = (answer, {"detail": "Not Found"})
    monkeypatch.setattr(finish, "SystemdManager", lambda: SimpleNamespace(
        request_restart=w.restart))
    s = go(w, Talk(tmp_path), SystemdRunner())
    assert w.machine["instance"] == "11" and s.skipped == []


def test_one_too_old_to_know_its_settings_is_restarted_first(tmp_path, w, monkeypatch):
    w.running.version = "0.1"
    new = {what: w.answers.pop(what) for what in ("GET /api/settings", "POST /api/restart")}
    full = w.answers["GET /api/repos"]
    w.answers["GET /api/repos"] = (200, {"machine": {}, "repos": []})

    def restart():
        w.answers.update({**new, "GET /api/repos": full})
        w.restart()

    monkeypatch.setattr(finish, "SystemdManager", lambda: SimpleNamespace(
        request_restart=restart))
    talk = Talk(tmp_path)
    s = go(w, talk, SystemdRunner(), upgraded=True)
    assert "The repo manager has restarted." in talk.shown and s.skipped == []


def test_or_as_a_process_where_there_is_no_systemd(tmp_path, w, monkeypatch):
    w.running.version = "0.1"
    del w.answers["POST /api/restart"]
    named = []
    monkeypatch.setattr(finish, "DetachedManager", lambda: SimpleNamespace(
        NAME="_manager", restart=lambda name: (named.append(name), w.restart())))
    go(w, Talk(tmp_path))
    assert named == ["_manager"] and w.machine["instance"] == "11"


def test_a_restart_that_fails_there_shows_the_way_back(tmp_path, w, monkeypatch):
    w.running.version = "0.1"
    del w.answers["POST /api/restart"]

    def broken(_):
        w.answers["GET /api/repos"] = (503, {})
        raise RunnerError("no bus")

    monkeypatch.setattr(finish, "DetachedManager", lambda: SimpleNamespace(
        NAME="_manager", restart=broken))
    talk = Talk(tmp_path)
    with pytest.raises(Stop):
        go(w, talk, upgraded=True, previous="the way back")
    assert "no bus" in talk.shown and "the way back" in talk.shown


# -- the projects ----------------------------------------------------------------


def test_one_started_in_this_run_restarts_without_a_question(tmp_path, w):
    w.add(row("my-app", restart_needed=True))
    talk = Talk(tmp_path)
    s = go(w, talk, started_here={"my-app"}, restart_repos={"my-app"},
           works=["Eyeball is running for my-app"])
    assert w.changes == [("repos/my-app/restart", {"confirm": False})]
    assert "[y/N]" not in talk.shown and s.skipped == []
    assert s.works == ["Running projects: my-app"]


@pytest.mark.parametrize("sessions,said", [
    (1, "my-app: 1 open terminal or chat"), (None, "my-app: it may have open terminals or chats")])
def test_unless_it_has_open_terminals_now(tmp_path, w, sessions, said):
    w.add(row("my-app", restart_needed=True))
    w.sessions["my-app"] = sessions
    talk = Talk(tmp_path, "")
    s = go(w, talk, started_here={"my-app"})
    assert said in talk.shown and ASK in talk.shown
    assert w.changes == []
    assert any("Restart to apply" in how for _, how in s.skipped)


def test_a_terminal_opened_at_the_last_moment_is_not_ended(tmp_path, w, monkeypatch):
    monkeypatch.setattr(manager_app, "open_sessions", lambda repo, port: 0)
    w.add(row("my-app", restart_needed=True))
    w.sessions["my-app"] = 1
    talk = Talk(tmp_path, "")
    s = go(w, talk, started_here={"my-app"})
    assert "my-app: 1 open terminal or chat" in talk.shown and ASK in talk.shown
    assert w.changes == [("repos/my-app/restart", {"confirm": False})]  # which was refused
    assert w.rows[0]["restart_needed"] and len(s.skipped) == 1


def test_those_that_ran_before_are_asked_about_once(tmp_path, w):
    w.add(row("one", outdated=True), row("two", restart_needed=True), row("fine"),
          row("three", outdated=True), row("off", "stopped", outdated=False))
    w.sessions.update(one=2, two=0, three=None)
    talk = Talk(tmp_path, "y")
    s = go(w, talk)
    asked = talk.shown.split(ASK)[0]
    assert talk.shown.count("[y/N]") == 1
    assert "one: 2 open terminals or chats" in asked and "two: no open terminals or chats" in asked
    assert "three: it may have open terminals or chats" in asked
    assert "fine" not in asked and "off" not in asked
    assert w.changes == [
        ("repos/one/restart", {"confirm": True}), ("repos/two/restart", {"confirm": False}),
        ("repos/three/restart", {"confirm": True})]
    assert s.skipped == []


@pytest.mark.parametrize("told,later,again", [
    (0, 1, True), (1, 2, True), (1, None, True), (2, 1, False), (None, 5, False)])
def test_terminals_opened_while_it_asked_are_asked_about(
        tmp_path, w, monkeypatch, told, later, again):
    """More than the person was told of do not end without another yes."""
    w.add(row("my-app", outdated=True))
    w.sessions["my-app"] = told
    talk = Talk(tmp_path, "y", "")
    yes = talk.person.yes

    def asked(question):
        answer = yes(question)
        w.sessions["my-app"] = later
        return answer

    monkeypatch.setattr(talk.person, "yes", asked)
    s = go(w, talk)
    assert talk.shown.count(ASK) == 1 + again
    assert w.changes == [] if again else w.changes == [("repos/my-app/restart", {"confirm": True})]
    assert len(s.skipped) == again


def test_one_opened_during_the_restart_before_it(tmp_path, w):
    w.add(row("one", outdated=True), row("two", outdated=True))
    first = w.answers["POST /api/repos/one/restart"]
    w.answers["POST /api/repos/one/restart"] = (
        lambda body: (w.sessions.update(two=1), first(body))[1])
    talk = Talk(tmp_path, "y", "y")
    s = go(w, talk)
    assert "two: no open terminals or chats" in talk.shown and "two: 1 open terminal or chat" in talk.shown
    assert w.changes == [("repos/one/restart", {"confirm": False}),
                         ("repos/two/restart", {"confirm": True})]
    assert s.skipped == []


def test_after_an_upgrade_every_project_from_before_has_to_restart(tmp_path, w):
    """Also with the same version number: a release in the place of a folder."""
    w.add(row("my-app"), row("mine", "running_elsewhere"))
    talk = Talk(tmp_path, "")
    s = go(w, talk, upgraded=True)
    assert "my-app: no open terminals or chats" in talk.shown and w.changes == []
    hows = dict(s.skipped)
    assert hows["Restarting my-app"].endswith("click Restart")
    assert any("mine" in what for what in hows)


def test_in_an_eyeball_terminal_the_page_does_what_the_next_run_would_not_see(tmp_path, w):
    w.add(row("my-app"))
    talk = Talk(tmp_path)
    s = go(w, talk, upgraded=True, in_eyeball_terminal=True)
    assert dict(s.skipped)["Restarting my-app"].endswith("click Restart")
    assert OUTSIDE not in talk.shown


@pytest.mark.parametrize("restarted", [True, False])
@pytest.mark.parametrize("known", [True, False])
def test_a_lost_answer_to_a_restart_is_looked_up(tmp_path, w, monkeypatch, restarted, known):
    """`known`: whether the list tells that it had to restart."""
    w.add(row("my-app", outdated=known))
    process = SimpleNamespace(slug="my-app", pid=1, signature="a")
    monkeypatch.setattr(hostservers, "live", lambda: [process])
    done = w.answers["POST /api/repos/my-app/restart"]

    def lost(body):
        if restarted:
            done(body)
            process.signature = "b"
        raise ConnectionAbortedError

    monkeypatch.setattr(w._server, "handle_error", lambda *_: None)
    w.answers["POST /api/repos/my-app/restart"] = lost
    talk = Talk(tmp_path, "y")
    s = go(w, talk, restart_repos={"my-app"})
    assert ("was not restarted" in talk.shown) is not restarted
    assert [what for what, _ in s.skipped] == ([] if restarted else ["Restarting my-app"])


def test_one_that_a_lost_restart_left_down_is_not_called_as_before(tmp_path, w, monkeypatch):
    w.add(row("my-app", outdated=True))
    monkeypatch.setattr(w._server, "handle_error", lambda *_: None)

    def lost(body):
        w.rows[0]["state"] = "failed"
        raise ConnectionAbortedError

    w.answers["POST /api/repos/my-app/restart"] = lost
    s = go(w, Talk(tmp_path, "y"))
    assert [what for what, _ in s.skipped] == ["Starting my-app again after its restart"]


def test_enter_leaves_them_and_names_the_button_on_the_page(tmp_path, w):
    w.add(row("one", outdated=True), row("two", restart_needed=True),
          row("three", outdated=True, restart_needed=True), row("four"))
    talk = Talk(tmp_path, "")
    s = go(w, talk, upgraded=True, restart_repos={"four"})  # four: the page doesn't know
    assert w.changes == []
    hows = {what: how for what, how in s.skipped}
    assert "Restart to update" in hows["Restarting one"]
    assert "Restart to apply" in hows["Restarting two"]
    assert "Restart to update and apply" in hows["Restarting three"]
    assert hows["Restarting four"].endswith("click Restart")
    assert "Restarting one (open http://127.0.0.1" in summary(talk)


def test_what_was_marked_restarts_though_the_page_does_not_know(tmp_path, w):
    w.add(row("my-app"))
    go(w, Talk(tmp_path, "y"), restart_repos={"my-app"})
    assert w.changes == [("repos/my-app/restart", {"confirm": False})]


def test_the_old_version_is_known_only_after_the_manager_restarted(tmp_path, w):
    w.running.version = "1.0"
    w.add(row("my-app"))
    w.after_restart = lambda: w.rows[0].update(outdated=True)
    talk = Talk(tmp_path, "y")
    go(w, talk, upgraded=True)
    assert [what for what, _ in w.changes] == ["restart", "repos/my-app/restart"]


def test_in_an_eyeball_terminal_only_the_manager_restarts(tmp_path, w):
    w.machine["restart_needed"] = True
    w.add(row("my-app", restart_needed=True))
    talk = Talk(tmp_path)
    s = go(w, talk, in_eyeball_terminal=True, started_here={"my-app"})
    assert w.changes == [("restart", None)] and "[y/N]" not in talk.shown
    assert any("my-app" in what for what, _ in s.skipped)
    assert talk.shown.rstrip().endswith(OUTSIDE)


def test_there_the_end_is_plain_when_nothing_has_to_restart(tmp_path, w):
    w.add(row("my-app"))
    talk = Talk(tmp_path)
    go(w, talk, in_eyeball_terminal=True)
    assert OUTSIDE not in talk.shown


@pytest.mark.parametrize("state", ["failed", "starting", "stopped"])
def test_one_that_does_not_come_up_again_is_not_called_running(tmp_path, w, state):
    w.add(row("my-app", restart_needed=True))
    w.comes_up_as["my-app"] = state
    s = go(w, Talk(tmp_path), started_here={"my-app"}, works=["Eyeball is running for my-app"])
    assert s.works == []
    [(what, how)] = s.skipped
    assert "Starting my-app" in what and "http://127.0.0.1" in how


def test_a_refused_restart_of_a_project_is_said(tmp_path, w):
    w.add(row("one", restart_needed=True), row("two", restart_needed=True))
    w.answers["POST /api/repos/one/restart"] = (409, {"detail": "one is busy"})
    talk = Talk(tmp_path, "y")
    s = go(w, talk)
    assert "one is busy" in talk.shown
    assert [what for what, _ in s.skipped] == ["Restarting one"]


def test_one_still_starting_is_waited_for(tmp_path, w):
    late = row("my-app", "starting")
    w.add(late)
    ready = time.monotonic() + 0.2
    answer = w.answers["GET /api/repos"]

    def look(body):
        if late["state"] == "starting" and time.monotonic() > ready:
            late.update(state="running", restart_needed=True)
        return answer(body)

    w.answers["GET /api/repos"] = look
    s = go(w, Talk(tmp_path, "y"), restart_repos={"my-app"})
    assert w.changes == [("repos/my-app/restart", {"confirm": False})] and s.skipped == []


def test_one_started_elsewhere_is_left_to_the_person(tmp_path, w):
    w.add(row("my-app", "running_elsewhere", outdated=True))
    talk = Talk(tmp_path)
    s = go(w, talk)
    assert w.changes == [] and "[y/N]" not in talk.shown
    assert any("my-app" in what and "where" in how for what, how in s.skipped)


RELEASE = "uv tool install --force https://github.com/x/releases/download/v1.0/x.whl"
FOLDER = "uv tool install --force /home/me/eyeball"
INIT = "eyeball init"


def server(repo, pid, version="", **more):
    """As 0.1.0 records it, unless it has a version."""
    return hostservers.Entry(repo, 7300 + pid, pid, version=version, **more)


def test_after_an_upgrade_what_the_person_runs_is_named_and_left_alone(tmp_path, w):
    w.units = {"eyeball@my-app.service": ("active", "enabled"),
               "eyeball@a\\x2db.service": ("active", "enabled"),
               "eyeball@off.service": ("inactive", "disabled")}
    w.inside = {"eyeball@my-app.service": [1]}
    w.live = [server("my-app", 1), server("shop", 2)]
    talk = Talk(tmp_path)
    s = go(w, talk, upgraded=True, previous=FOLDER)
    assert w.changes == [] and "[y/N]" not in talk.shown and talk.commands.calls == []
    left = summary(talk).split("What was left out:")[1]
    assert left.count("systemctl --user restart") == 2 and "off.service" not in left
    assert "run systemctl --user restart eyeball@my-app.service)" in left
    assert "run systemctl --user restart 'eyeball@a\\x2db.service')" in left
    [shop] = [how for what, how in s.skipped if "shop" in what]
    assert "port 7302" in left and shop == "restart it where you started it"
    assert left.count("my-app") == 2 and INIT in left  # one line, with its command
    assert "closes the terminals" in left


def test_the_service_of_a_process_is_the_one_that_systemd_says(tmp_path):
    groups = [line.split("/") for line in Path("/proc/self/cgroup").read_text().splitlines()]
    for name in {part for path in groups for part in path[1:] if part}:
        assert finish._runs_in(name, os.getpid())
    assert not finish._runs_in("eyeball@my-app.service", os.getpid())
    assert not finish._runs_in("eyeball@my-app.service", 2**22 + 1)  # there is none


def test_that_is_said_only_after_an_upgrade(tmp_path, w):
    w.units = {"eyeball@my-app.service": ("active", "enabled")}
    w.live = [server("shop", 2)]
    talk = Talk(tmp_path)
    assert go(w, talk).skipped == [] and "closes the terminals" not in talk.shown


@pytest.mark.parametrize("previous,version,named,init", [
    (RELEASE, "1.0", True, False),  # its projects have the hooks that they need
    (RELEASE, "2.0", False, False),  # restarted since, in a setup that was cut short
    (FOLDER, "2.0", True, True),  # the same number tells nothing
    (None, "2.0", True, False), (None, "", True, True)])
def test_only_what_is_true_for_the_version_before(tmp_path, w, previous, version, named, init):
    w.units = {"mine.service": ("active", "enabled")}
    w.inside = {"mine.service": [1]}
    w.live = [server("my-app", 1, version), server("shop", 2, version)]
    talk = Talk(tmp_path)
    go(w, talk, upgraded=True, previous=previous)
    assert ("restart mine.service" in talk.shown) is ("shop" in talk.shown) is named
    assert ("closes the terminals" in talk.shown) is named
    assert (INIT in talk.shown) is init


def test_what_the_list_or_a_unit_has_is_named_once(tmp_path, w):
    w.add(row("mine", "running_elsewhere"), row("by-hand", "running_elsewhere"), row("my-app"))
    w.units = {"mine.service": ("active", "enabled")}
    w.inside = {"mine.service": [1]}
    w.live = [server("mine", 1, "1.0", path="/home/me/mine"),
              server("by-hand", 2, "1.0", path="/home/me/by-hand"),
              server("my-app", 3, "1.0", path="/home/me/my-app", slug="my-app")]
    s = go(w, Talk(tmp_path, ""), upgraded=True, previous=RELEASE)
    whats = [what for what, _ in s.skipped]
    assert [sum(name in what for what in whats) for name in ("mine", "by-hand", "my-app")] == [
        1, 1, 1] and len(whats) == 3


def test_without_an_answer_from_systemd_the_servers_are_named_all_the_same(
        tmp_path, w, monkeypatch):
    def broken(run):
        raise RunnerError("no bus")

    monkeypatch.setattr(adoption, "find_units", broken)
    w.live = [server("my-app", 1)]
    s = go(w, Talk(tmp_path), upgraded=True, previous=FOLDER)
    assert any("my-app" in what for what, _ in s.skipped)


# -- what works ------------------------------------------------------------------


def test_remote_access_works_only_once_the_restarted_manager_has_it(tmp_path, w):
    w.opened(restarted=False).add(row("my-app", restart_needed=True))
    talk = Window(tmp_path, "")
    s = go(w, talk, started_here={"my-app"}, restart_repos={"my-app"}, restart_manager=True,
           opened_now=True)
    assert OPEN in s.works and s.skipped == [] and SCAN in talk.shown


@pytest.mark.parametrize("change,missing", [
    ({"tailscale": None}, "sudo tailscale up"),
    ({"network_error": "The saved address settings cannot be used: x."}, "correct the address")])
def test_what_is_missing_for_it_is_said_before_a_code_is_scanned(tmp_path, w, change, missing):
    w.opened().add(row("my-app", remote=True))
    w.machine.update(change)
    talk = Window(tmp_path)
    s = go(w, talk, works=[OPEN], opened_now=True)  # said before the restart
    assert OPEN not in s.works and SCAN not in talk.shown
    assert [missing in how for _, how in s.skipped] == [True]


@pytest.mark.parametrize("upgraded", [False, True])
def test_a_manager_that_does_not_answer_on_tailscale_is_not_called_open(tmp_path, w, upgraded):
    """Such as when another program has the port on that address."""
    w.opened().add(row("my-app", remote=True))
    w.silent = {w.port}
    talk = Window(tmp_path)
    s = go(w, talk, works=[OPEN], upgraded=upgraded, started_here={"my-app"},
           opened_now=True)
    assert OPEN not in s.works and SCAN not in talk.shown
    assert "does not answer on this computer's Tailscale address" in talk.shown
    assert f"port {w.port}" in talk.shown
    assert ["the-log-command" in how for _, how in s.skipped] == [True]


def test_a_project_that_does_not_answer_there_is_named_with_its_log(tmp_path, w):
    w.opened().add(row("my-app", remote=True), row("shop", remote=True, port=7319),
                   row("own", remote=True, port=7321, custom_address=True))
    w.silent = {7317, 7321}  # that one may listen somewhere else
    talk = Window(tmp_path, "")
    s = go(w, talk, opened_now=True)
    assert OPEN in s.works and SCAN in talk.shown
    [(what, how)] = s.skipped
    assert "my-app" in what and "the log command of my-app" in how
    assert "my-app does not answer on this computer's Tailscale address" in talk.shown


def test_the_code_leads_to_the_manager_whatever_the_projects_do(tmp_path, w):
    w.opened().add(row("my-app", remote=True))
    w.silent = {7317}
    talk = Window(tmp_path, "")
    go(w, talk, opened_now=True)
    assert SCAN in talk.shown


@pytest.mark.parametrize("host", ["0.0.0.0", "100.64.0.7"])
def test_other_addresses_were_open_from_the_start(tmp_path, w, host):
    w.opened()
    w.save_host(host)
    w.machine["network_host"] = host
    w.silent = {w.port}
    assert any(phone.OPEN in line for line in go(w, Talk(tmp_path)).works)


def test_without_a_password_it_is_not_called_working(tmp_path, w):
    w.opened().add(row("my-app", remote=True))
    w.settings["terminal_password"] = False
    talk = Window(tmp_path)
    s = go(w, talk, works=[OPEN], opened_now=True)
    assert OPEN not in s.works and SCAN not in talk.shown


def test_tailscale_connected_meanwhile_is_not_left_out(tmp_path, w):
    w.opened()
    s = go(w, Talk(tmp_path), skipped=[phone.NOT_CONNECTED])
    assert phone.NOT_CONNECTED not in s.skipped and OPEN in s.works


@pytest.mark.parametrize("found,works,says", [
    (("ready", None), True, ""), (("loading", None), False, "loading its model"),
    (("unreachable", "transcribe does not answer"), False, "transcribe does not answer")])
def test_voice_works_only_with_transcribe(tmp_path, w, monkeypatch, found, works, says):
    monkeypatch.setattr(voice, "as_projects_see_it", lambda: found)
    w.settings.update(terminal=True, voice=True)
    w.add(row("my-app", restart_needed=True))
    talk = Talk(tmp_path)
    s = go(w, talk, started_here={"my-app"}, works=[voice.WORKS])
    assert (voice.WORKS in s.works) is works and says in talk.shown
    assert (voice.BROKEN in s.skipped) is (found[1] is not None)


def test_voice_does_not_work_before_the_projects_have_restarted(tmp_path, w, monkeypatch):
    monkeypatch.setattr(voice, "as_projects_see_it", lambda: ("ready", None))
    w.settings.update(terminal=True, voice=True)
    w.add(row("my-app", restart_needed=True))
    assert voice.WORKS not in go(w, Talk(tmp_path, "")).works


@pytest.mark.parametrize("others", [[], [row("other")]])
def test_voice_is_not_promised_for_a_project_of_somebody_elses(tmp_path, w, monkeypatch, others):
    """Its server may have been started before voice was on, or without it."""
    monkeypatch.setattr(voice, "as_projects_see_it", lambda: ("ready", None))
    w.settings.update(terminal=True, voice=True)
    w.add(row("my-app", "running_elsewhere"), *others)
    talk = Talk(tmp_path)
    s = go(w, talk, works=[voice.WORKS])
    assert voice.WORKS not in s.works
    assert [line for line in s.works if line.startswith(voice.WORKS)] == (
        [f"{voice.WORKS}, except my-app"] if others else [])
    assert any("Voice in my-app" in what and "where" in how for what, how in s.skipped)


def test_the_microphone_of_a_phones_browser_needs_https(tmp_path, w, monkeypatch):
    monkeypatch.setattr(voice, "as_projects_see_it", lambda: ("ready", None))
    w.opened(terminal=True, voice=True).add(row("my-app", remote=True))
    talk = Talk(tmp_path)
    go(w, talk)
    assert "https" in talk.shown and "docs/tls.md" in talk.shown


# -- the page --------------------------------------------------------------------


def _xdg_open(tmp_path, body):
    program(tmp_path / "bin" / "xdg-open", body)


def test_the_page_is_opened_apart_from_setup(tmp_path, w):
    seen = tmp_path / "seen"
    _xdg_open(tmp_path, f'echo "$1" > {seen}; echo noise; read -r x < /proc/$$/stat; '
                        f'echo "$x" >> {seen}')
    talk = Talk(tmp_path)
    go(w, talk)
    address, stat = seen.read_text().splitlines()
    assert address == f"http://127.0.0.1:{w.port}"
    pid, _, _, _, group, session = stat.split()[:6]
    assert pid == group == session  # Ctrl-C and a closed terminal do not reach it
    assert "opens in your browser" in talk.shown and "noise" not in talk.shown


def test_a_browser_that_stays_does_not_hold_setup_up(tmp_path, w, monkeypatch):
    monkeypatch.setattr(finish, "_BROWSER_SECONDS", 0.2)
    _xdg_open(tmp_path, "exec /bin/sleep 3")
    talk, start = Talk(tmp_path), time.monotonic()
    go(w, talk)
    assert time.monotonic() - start < 2 and "opens in your browser" in talk.shown


@pytest.mark.parametrize("body", ["exit 3", None])
def test_a_browser_that_does_not_open_leaves_the_address(tmp_path, w, body):
    if body:
        _xdg_open(tmp_path, body)
    talk = Talk(tmp_path)
    go(w, talk)
    assert f"Open this address in your browser: http://127.0.0.1:{w.port}" in talk.shown


def test_no_screen_and_only_this_computer_gives_a_tunnel(tmp_path, w, no_screen):
    w.add(row("resting", "stopped", port=7400, preview_port=7401), row("my-app"))
    talk = Talk(tmp_path)
    go(w, talk)
    account = finish._account()
    assert (f"ssh -L {w.port}:127.0.0.1:{w.port} -L 7317:127.0.0.1:7317 "
            f"-L 7318:127.0.0.1:7318 {account}@my-box\n") in talk.shown
    assert f"http://127.0.0.1:{w.port}" in talk.shown.split("ssh -L")[1]


def test_no_screen_and_no_project_leaves_out_its_ports(tmp_path, w, no_screen):
    talk = Talk(tmp_path)
    go(w, talk)
    assert talk.shown.count(" -L ") == 1


def test_no_screen_and_tailscale_off_gives_the_tunnel_too(tmp_path, w, no_screen):
    w.opened()
    w.machine["tailscale"] = None
    talk = Talk(tmp_path)
    go(w, talk)
    assert "ssh -L" in talk.shown and LINK not in talk.shown


# -- letting a device in -----------------------------------------------------------


def test_the_link_is_shown_and_a_device_let_in(tmp_path, w, no_screen):
    w.opened()
    w.asks()  # it was there before the link was shown
    talk = Talk(tmp_path, "y")
    s = go(w, talk)
    assert LINK in talk.shown
    asked = talk.shown.split("Let it in? [y/N]")[0]
    assert "Linux Firefox" in asked and "100.64.0.9" in asked
    assert w.changes == [("devices/id-13/allow", {"name": "Linux Firefox"})]
    for secret in (*SECRETS, "Linux Firefox", "100.64.0.9"):
        assert secret not in talk.logged
    assert s.skipped == []


def test_one_that_is_refused_is_denied_and_the_wait_goes_on(tmp_path, w, no_screen):
    w.opened()
    first = w.asks("Stranger")
    deny = w.answers["POST /api/devices/id-8/deny"]
    w.answers["POST /api/devices/id-8/deny"] = lambda body: (w.asks("Mine"), deny(body))[1]
    talk = Talk(tmp_path, "", "y")
    go(w, talk)
    assert [what for what, _ in w.changes] == ["devices/id-8/deny", "devices/id-4/allow"]
    assert first["state"] == "denied" and talk.shown.count("Let it in?") == 2
    after = talk.shown.split("Let it in?")[1]
    _tells_the_two_ways_on(w, after)


def _tells_the_two_ways_on(w, text):
    assert "private window or another browser" in text
    assert f"ssh -L {w.port}:127.0.0.1:{w.port} " in text
    assert "Devices" in text and "Forget" in text


def test_a_later_run_with_only_refused_devices_says_it_too(
        tmp_path, w, no_screen, monkeypatch):
    w.opened()
    w.devices.append(device("Mine", "denied"))

    def pressed(*_):
        raise KeyboardInterrupt

    monkeypatch.setattr(finish.time, "sleep", pressed)
    talk = Talk(tmp_path)
    go(w, talk)
    _tells_the_two_ways_on(w, talk.shown.split("tok-secret-123")[1])
    assert talk.shown.count("private window") == 1


def test_the_wait_ends_when_nothing_answers_for_a_while(tmp_path, w, no_screen, monkeypatch):
    """A manager that takes a request and never answers it, too."""
    monkeypatch.setattr(finish, "_SILENT_SECONDS", 0.4)
    monkeypatch.setattr(finish, "_LOOK_SECONDS", 0.2)
    w.opened()
    w.answers["GET /api/devices"] = lambda _: (time.sleep(1), (200, {"devices": []}))[1]
    start = time.monotonic()
    _, why = stops(w, Talk(tmp_path))
    assert "the-log-command" in why and time.monotonic() - start < 3


@pytest.mark.parametrize("where", ["waiting", "question"])
def test_ctrl_c_there_still_gives_the_summary(tmp_path, w, no_screen, monkeypatch, where):
    w.opened()
    talk = Talk(tmp_path)

    def pressed(*_):
        raise KeyboardInterrupt

    if where == "waiting":
        monkeypatch.setattr(finish.time, "sleep", pressed)
    else:
        w.asks()
        monkeypatch.setattr(talk.person, "yes", pressed)
    s = go(w, talk)
    assert w.changes == [] and "To remove Eyeball" in talk.shown
    assert any("eyeball setup" in how for _, how in s.skipped)


def test_with_a_device_let_in_already_nobody_waits(tmp_path, w, no_screen):
    w.opened()
    w.devices.append(device("Mine", "allowed"))
    talk = Talk(tmp_path)
    go(w, talk)
    assert LINK in talk.shown and "[y/N]" not in talk.shown


def test_a_name_cannot_write_on_the_terminal(tmp_path, w, no_screen):
    w.opened()
    w.asks("\x1b[2JMine\nLet it in? [y/N] y")
    talk = Talk(tmp_path, "y")
    go(w, talk)
    assert "\x1b" not in talk.shown and "Mine\n" not in talk.shown


def test_a_device_that_is_gone_when_let_in_is_waited_for_again(tmp_path, w, no_screen):
    w.opened()
    old = w.asks("Old")

    def gone(_):
        w.devices.remove(old)
        w.asks("Newest")
        return 404, {"detail": "no device"}

    w.answers["POST /api/devices/id-3/allow"] = gone
    go(w, Talk(tmp_path, "y", "y"))
    assert w.changes[-1][0] == "devices/id-6/allow"


def test_a_manager_that_ends_meanwhile_ends_the_wait(tmp_path, w, no_screen):
    w.opened()
    w.answers["GET /api/devices"] = (500, {"detail": "broken"})
    talk = Talk(tmp_path)
    s, _ = stops(w, talk, works=[OPEN])
    assert "broken" in talk.shown and "To remove Eyeball" in talk.shown
    assert OPEN in s.works  # that was looked at just before


# -- the phone -------------------------------------------------------------------


def _links(w):
    return [what for what, _ in w.requests if what == "GET /api/phone-link"]


@pytest.mark.parametrize("rows", [[], [row("my-app", remote=True)]], ids=["none", "one"])
def test_setup_ends_with_the_code_with_and_without_a_project(tmp_path, w, rows):
    w.opened().add(*rows)
    talk = Window(tmp_path, "")
    go(w, talk, opened_now=True)
    assert SCAN in talk.shown and CODE in talk.shown and GO in talk.shown
    assert "the app, 1.1.0 or newer" in talk.shown
    assert "works once, for 10 minutes" in talk.shown
    assert "Connect phone on the repo manager's page" in talk.shown
    assert talk.unused == ""  # it waited for Enter
    assert "What works:" in talk.shown.split(GO)[1]
    assert "add your first project" not in talk.shown
    assert PAIR not in talk.shown and PAIR not in talk.logged and CODE not in talk.logged
    assert "c2VjcmV0" not in talk.shown + talk.logged


def test_ctrl_c_at_the_code_ends_setup_as_elsewhere(tmp_path, w, monkeypatch):
    w.opened()
    talk = Window(tmp_path)

    def pressed(*_):
        raise KeyboardInterrupt

    monkeypatch.setattr(talk.person, "ask", pressed)
    with pytest.raises(KeyboardInterrupt):
        go(w, talk, opened_now=True)


@pytest.mark.parametrize("answer", ["", "n"])
def test_a_later_run_shows_it_only_if_asked(tmp_path, w, answer):
    w.opened()
    talk = Window(tmp_path, answer)
    go(w, talk)
    assert SHOW in talk.shown and CODE not in talk.shown and not _links(w)
    assert "click Connect phone" in talk.shown


def test_a_later_run_shows_it_after_a_yes(tmp_path, w):
    w.opened()
    talk = Window(tmp_path, "y", "")
    go(w, talk)
    assert CODE in talk.shown.split(SHOW)[1] and talk.unused == ""


@pytest.mark.parametrize("opened_now", [True, False])
def test_output_that_is_no_terminal_never_gets_the_link(tmp_path, w, opened_now):
    w.opened()
    talk = Talk(tmp_path)
    go(w, talk, opened_now=opened_now)
    assert not _links(w)  # no code is even made
    assert CODE not in talk.shown and SHOW not in talk.shown and GO not in talk.shown
    assert "shown only on a terminal" in talk.shown and "click Connect phone" in talk.shown


def _sizes(monkeypatch, *sizes):
    """What the window measures, look after look; the last one stays."""
    left = list(sizes)
    monkeypatch.setattr(
        finish, "_size", lambda stream: left.pop(0) if len(left) > 1 else left[0])


@pytest.mark.parametrize("size", [(64, 50), (100, 36), (80, 24)])
def test_a_small_window_is_asked_to_grow_before_any_code_is_made(tmp_path, w, monkeypatch, size):
    w.opened()
    _sizes(monkeypatch, size, (65, 37))
    talk = Window(tmp_path, "", "")
    go(w, talk, opened_now=True)
    before, after = talk.shown.split(LARGER)
    assert SMALL in before and "65 characters wide and 37 lines high" in before
    assert CODE not in before and CODE in after and len(_links(w)) == 1
    assert talk.unused == ""


def test_a_window_that_stays_small_gets_the_way_to_the_page(
        tmp_path, w, monkeypatch, no_screen):
    w.opened()
    w.devices.append(device("Mine", "allowed"))
    _sizes(monkeypatch, (80, 24))
    talk = Window(tmp_path, "")
    go(w, talk, opened_now=True)
    assert not _links(w) and CODE not in talk.shown and GO not in talk.shown
    assert "still too small" in talk.shown and "click Connect phone" in talk.shown
    assert "asks for your terminal password" in talk.shown
    assert talk.unused == "" and "What works:" in talk.shown


def test_the_code_and_the_text_around_it_fit_in_the_window_asked_for(tmp_path, w, monkeypatch):
    w.opened()
    w.answers["GET /api/phone-link"] = (200, {"link": _a_long_link(), "app": "1.1.0"})
    _sizes(monkeypatch, (65, 37))
    talk = Window(tmp_path, "")
    go(w, talk, opened_now=True)
    screen = talk.shown.split(GO)[0].split("\n")
    first = next(n for n, line in enumerate(screen) if "Scan it" in line)
    seen = screen[first:]  # the last line is where the question is
    assert len(seen) <= 37 and CODE in talk.shown
    assert all(len(line) <= 65 for line in seen if CODE not in line)


def _a_long_link():
    return pairall.computer_link(
        "a-rather-long-computer-name.tail1234abcd.ts.net", 7307, True, "t" * 43, "p" * 43)


def test_a_code_larger_than_the_window_is_not_cut_off(tmp_path, w, monkeypatch):
    w.opened()
    w.answers["GET /api/phone-link"] = (200, {"link": _a_long_link() * 2, "app": "1.1.0"})
    _sizes(monkeypatch, (65, 37))
    talk = Window(tmp_path)
    go(w, talk, opened_now=True)
    assert CODE not in talk.shown and "too small" in talk.shown
    assert "click Connect phone" in talk.shown


@pytest.mark.parametrize("why", ["dumb", "character set"])
def test_a_terminal_that_cannot_show_it_gets_no_code_made(tmp_path, w, monkeypatch, why):
    w.opened()
    if why == "dumb":
        monkeypatch.setenv("TERM", "dumb")
    else:
        monkeypatch.setattr(finish, "_can_write", lambda stream, text: False)
    talk = Window(tmp_path)
    go(w, talk, opened_now=True)
    assert not _links(w) and "\x1b" not in talk.shown and CODE not in talk.shown
    assert "not able to show the code" in talk.shown and "click Connect phone" in talk.shown


@pytest.mark.parametrize("found,size", [
    ((0, 0), (80, 24)), ((0, 50), (80, 50)), ((120, 0), (120, 24)), (OSError(), (80, 24))])
def test_a_terminal_that_does_not_say_its_size_counts_as_80_by_24(monkeypatch, found, size):
    def measure(fd):
        if isinstance(found, OSError):
            raise found
        return os.terminal_size(found)

    monkeypatch.setattr(finish.os, "get_terminal_size", measure)
    assert finish._size(SimpleNamespace(fileno=lambda: 1)) == size


def test_the_code_comes_before_the_browser(tmp_path, w):
    """The browser may cover the terminal."""
    w.opened()
    seen = tmp_path / "seen"
    _xdg_open(tmp_path, f'echo "$1" > {seen}')
    talk = Window(tmp_path, "")
    ask, opened = talk.person.ask, []
    talk.person.ask = lambda *a: (opened.append(seen.exists()), ask(*a))[1]
    go(w, talk, opened_now=True)
    assert opened == [False] and seen.exists()
    assert talk.shown.index(GO) < talk.shown.index("opens in your browser")


def test_a_manager_that_dies_before_the_code_is_not_summed_up_as_working(tmp_path, w):
    w.opened()
    w.answers["GET /api/phone-link"] = lambda _: _gone()
    w._server.handle_error = lambda *_: None
    talk = Window(tmp_path)
    _, why = stops(w, talk, opened_now=True)
    assert "does not answer" in why and "What works:" not in talk.shown


def test_a_refused_code_is_said_and_setup_goes_on(tmp_path, w):
    w.opened()
    w.answers["GET /api/phone-link"] = (409, {"detail": "Tailscale is not connected."})
    talk = Window(tmp_path)
    s = go(w, talk, opened_now=True)
    assert "No code for your phone could be made: Tailscale is not connected." in talk.shown
    assert [what for what, _ in s.skipped] == ["Connecting your phone"]
    assert "What works:" in talk.shown


def test_without_a_screen_the_code_comes_after_the_first_device(tmp_path, w, no_screen):
    w.opened()
    w.devices.append(device("Mine", "allowed"))
    talk = Window(tmp_path, "")
    go(w, talk, opened_now=True)
    assert talk.shown.index(LINK) < talk.shown.index(SCAN)


def test_an_upgrade_does_not_explain_the_phone_again(tmp_path, w):
    w.opened().add(row("my-app", remote=True))
    talk = Window(tmp_path, "y")
    s = go(w, talk, upgraded=True)
    assert SCAN not in talk.shown and SHOW not in talk.shown and OPEN in s.works


def test_a_phone_that_was_not_wanted_is_not_mentioned(tmp_path, w):
    w.add(row("my-app"))
    talk = Window(tmp_path)
    go(w, talk)
    assert "Connect phone" not in talk.shown and SHOW not in talk.shown


# -- the summary -----------------------------------------------------------------


def test_the_summary(tmp_path, w):
    talk = Talk(tmp_path)
    go(w, talk, works=["Claude Code is installed"],
       skipped=[("A first project", "to add it, run eyeball setup")] * 2)
    end = talk.shown.split("What works:\n")[1]
    assert "  Claude Code is installed\n" in end
    assert end.count("  A first project (to add it, run eyeball setup)\n") == 1
    assert "curl -fsSL https://antoniobruchi.dev/install/eyeball.sh | bash" in end
    assert "To remove Eyeball, run: eyeball uninstall" in end


MANAGER = "The repo manager answers on http://127.0.0.1:"
LINES = ["Claude Code is installed", "Eyeball starts with the computer, before anybody logs in",
         "Eyeball is running for my-app", OPEN, voice.WORKS]


@pytest.mark.parametrize("upgraded", [True, False])
@pytest.mark.parametrize("what", ["GET /api/repos", "GET /api/settings"])
def test_an_error_leaves_only_what_is_still_known(tmp_path, w, what, upgraded):
    w.answers[what] = (500, {"detail": "broken"})
    talk = Talk(tmp_path)
    s, why = stops(w, talk, upgraded=upgraded, previous="the way back",
                   works=[*LINES, f"{MANAGER}{w.port}"])
    assert "broken" in talk.shown and "To remove Eyeball" in talk.shown
    assert s.works == LINES[:2]
    assert "the-log-command" in why
    assert ("the way back" in talk.shown) is upgraded and "the way back" not in talk.logged


@pytest.mark.parametrize("upgraded", [True, False])
def test_a_manager_that_is_gone_is_a_failed_restart(tmp_path, w, upgraded):
    w.answers["GET /api/settings"] = lambda _: _gone()
    w._server.handle_error = lambda *_: None
    talk = Talk(tmp_path)
    _, why = stops(w, talk, upgraded=upgraded, previous="the way back", works=LINES)
    assert "does not answer" in why and "the-log-command" in why
    assert "What works:" not in talk.shown
    assert ("the way back" in talk.shown) is upgraded


def _gone():
    raise ConnectionAbortedError


def test_the_managers_line_keeps_its_place(tmp_path, w):
    line = f"{MANAGER}{w.port}"
    s = go(w, Talk(tmp_path), works=[LINES[0], line, LINES[1]])
    assert s.works == [LINES[0], line, LINES[1]]
