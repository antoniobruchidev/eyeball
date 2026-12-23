"""The step that installs the repo manager."""

import shutil
import time
from types import SimpleNamespace

import pytest

from eyeball import adoption, cli, hostservers, manager, runner
from eyeball.guide import service
from eyeball.guide.person import Stop
from eyeball.repobook import MachineSettings, Network
from eyeball.runner import RunnerError
from manager_fakes import FakeRunner

from .fakes import Commands, FakeManager, Talk, nothing_real, program, setup_with  # noqa: F401

pytestmark = pytest.mark.usefixtures("nothing_real")

LINGER = ["loginctl", "enable-linger", "me"]
LOG = "the-log-command"


class Machine:
    """What the step finds: a manager that answers, and no units."""

    def __init__(self, port):
        self.port = port
        self.brought_up = 0
        self.refusal = None
        self.running = SimpleNamespace(version="2.0", port=port, pid=1, signature="a")
        self.starts = None  # the manager that runs once it is brought up, if another
        self.units = []
        self.network = Network()

    def bring_up(self):
        self.brought_up += 1
        if self.refusal:
            raise self.refusal
        if self.starts:
            self.running = self.starts
        return manager.Installed(
            self.port, LOG, None, True, MachineSettings(network=self.network))

    def find_units(self, run):
        if isinstance(self.units, Exception):
            raise self.units
        return self.units


@pytest.fixture
def machine(monkeypatch):
    with FakeManager({"GET /api/repos": (200, {"machine": {}, "repos": []})}) as fake:
        found = Machine(fake.port)
        monkeypatch.setattr(manager, "bring_up", found.bring_up)
        monkeypatch.setattr(adoption, "find_units", found.find_units)
        monkeypatch.setattr(hostservers, "manager", lambda: found.running)
        monkeypatch.setattr(cli, "eyeball_version", lambda: "2.0")
        monkeypatch.setattr(service, "_ANSWER_SECONDS", 0.1)
        found.fake = fake
        yield found


def test_the_manager_is_installed_and_answers(tmp_path, machine):
    talk = Talk(tmp_path)
    s = setup_with(talk)
    service.run(s)
    assert machine.brought_up == 1
    assert s.api.port == machine.port and s.api.call("GET", "/api/repos")["repos"] == []
    assert any(f"http://127.0.0.1:{machine.port}" in line for line in s.works)
    assert any("starts with the computer" in line for line in s.works)
    assert s.skipped == [] and s.restart_manager is False
    assert "services of your own" not in talk.shown and "?" not in talk.shown


def test_a_refusal_stops_with_its_reason_and_how_to_go_on(tmp_path, machine):
    machine.refusal = manager.Refused("port 7307 is in use by another program")
    s = setup_with(Talk(tmp_path))
    with pytest.raises(Stop) as stop:
        service.run(s)
    assert str(machine.refusal) in str(stop.value) and "eyeball setup" in str(stop.value)
    assert s.api is None and s.works == []


def test_a_manager_that_does_not_answer_is_not_called_a_success(tmp_path, machine):
    machine.fake.answers.clear()
    talk = Talk(tmp_path)
    s = setup_with(talk, previous="the way back")
    with pytest.raises(Stop) as stop:
        service.run(s)
    assert LOG in str(stop.value) and "eyeball setup" in str(stop.value)
    assert s.api is None and s.works == [] and "the way back" not in talk.shown


def test_an_upgrade_that_does_not_answer_names_the_way_back(tmp_path, machine):
    machine.fake.answers.clear()
    talk = Talk(tmp_path)
    with pytest.raises(Stop):
        service.run(setup_with(talk, upgraded=True, previous="the way back"))
    assert "the way back" in talk.shown
    assert "the way back" not in talk.logged  # it may hold an address with a password


@pytest.mark.parametrize("command,says", [
    ("uv tool install --force --python 3.13 --constraints "
     "https://github.com/x/releases/download/v0.2.0/constraints.txt "
     "https://github.com/x/releases/download/v0.2.0/x.whl", False),
    ("uv tool install --force /home/me/eyeball", True)])
def test_the_way_back_to_a_folder_says_that_it_may_have_changed(
        tmp_path, machine, command, says):
    machine.fake.answers.clear()
    talk = Talk(tmp_path)
    with pytest.raises(Stop):
        service.run(setup_with(talk, upgraded=True, previous=command))
    assert ("may have changed since" in talk.shown) is says


@pytest.mark.parametrize("command,by_hand,says", [
    ("uv tool install --force /home/me/eyeball", ["stop them"], True),
    ("uv tool install --force git+https://github.com/x/y@v0.1.0", ["stop them"], True),
    ("uv tool install --force /home/me/eyeball", [], False),
    # Every release that can be downloaded has a repo manager.
    ("uv tool install --force https://github.com/x/releases/download/v0.2.0/x.whl", ["stop them"],
     False)])
def test_the_way_back_to_a_version_without_a_manager_stops_the_services_first(
        tmp_path, machine, command, by_hand, says):
    machine.fake.answers.clear()
    talk = Talk(tmp_path)
    s = setup_with(talk, upgraded=True, previous=command)
    s.runner.by_hand = by_hand
    with pytest.raises(Stop):
        service.run(s)
    assert ("has no repo manager, as 0.1.0 has none" in talk.shown) is says
    # One that was moved to the manager is off, and nothing else would start it again.
    again = "systemctl --user enable --now eyeball@my-app.service"
    assert (again in talk.shown) is says
    if says:
        assert talk.shown.index("    stop them\n") < talk.shown.index(command)
        assert talk.shown.index(command) < talk.shown.index(again)


@pytest.mark.parametrize("refusal,upgraded,shows", [
    (manager.DidNotStart("the repo manager did not start"), True, True),
    (manager.DidNotStart("the repo manager did not start"), False, False),
    (manager.Refused("port 7307 is in use by another program"), True, False),
])
def test_the_way_back_is_for_a_new_version_that_did_not_start(
        tmp_path, machine, refusal, upgraded, shows):
    machine.refusal = refusal
    talk = Talk(tmp_path)
    with pytest.raises(Stop, match=str(refusal)):
        service.run(setup_with(talk, upgraded=upgraded, previous="the way back"))
    assert ("the way back" in talk.shown) is shows and "the way back" not in talk.logged


@pytest.mark.parametrize("network", [Network("100.64.0.7"), Network("0.0.0.0", (), "/c", "/k")])
def test_a_manager_that_waits_for_tailscale_gets_the_time(
        tmp_path, machine, monkeypatch, network):
    machine.network = network
    monkeypatch.setattr(cli, "TAILNET_WAIT", 10.0)
    ready = time.monotonic() + 0.6  # after the usual wait
    machine.fake.answers["GET /api/repos"] = lambda _: (
        (200, {"repos": []}) if time.monotonic() > ready else (503, {}))
    talk = Talk(tmp_path)
    s = setup_with(talk, upgraded=True, previous="the way back")
    service.run(s)
    assert s.api is not None and "Tailscale" in talk.shown and "3 minutes" in talk.shown
    assert "the way back" not in talk.shown


@pytest.mark.parametrize("version,upgraded,restart", [
    ("2.0", False, False), ("1.0", False, True), ("", False, True), ("2.0", True, True)])
def test_an_older_manager_is_marked_for_a_restart(tmp_path, machine, version, upgraded, restart):
    machine.running.version = version
    s = setup_with(Talk(tmp_path), upgraded=upgraded)
    service.run(s)
    assert s.restart_manager is restart


@pytest.mark.parametrize("before,after,restart", [
    ((1, "a"), None, True),  # it kept running over the files that were replaced
    ((1, "a"), (2, "b"), False), ((1, "a"), (1, "b"), False), (None, (2, "b"), False),
    (None, None, True)])  # not on record: nobody can tell
def test_an_upgrade_restarts_only_a_manager_from_before(
        tmp_path, machine, before, after, restart):
    def one(which):
        return which and SimpleNamespace(version="2.0", port=1, pid=which[0], signature=which[1])

    machine.running, machine.starts = one(before), one(after)
    s = setup_with(Talk(tmp_path), upgraded=True)
    service.run(s)
    assert s.restart_manager is restart


# -- starting with the computer ----------------------------------------------


def _boot(missing=("nobody logged in", LINGER)):
    found = FakeRunner()
    found.boot_missing = missing
    return found


def test_yes_lets_it_start_before_a_login(tmp_path, machine):
    boot = _boot()

    def enable(argv):
        boot.boot_missing = None
        return 0

    talk = Talk(tmp_path, "y", commands=Commands({"sudo": enable}))
    s = setup_with(talk, boot)
    service.run(s)
    assert talk.commands.calls == [["sudo", *LINGER]]
    assert "lets Eyeball start with the computer, before anybody logs in" in talk.shown
    assert "sudo loginctl enable-linger me" in talk.shown
    assert s.skipped == [] and any("starts with the computer" in line for line in s.works)


@pytest.mark.parametrize("answer,code", [("", 0), ("y", 1), ("y", 0)])
def test_declined_failed_or_without_effect_is_in_the_summary(tmp_path, machine, answer, code):
    talk = Talk(tmp_path, answer, commands=Commands({"sudo": code}))
    s = setup_with(talk, _boot())
    machine.units = ["mine.service"]
    service.run(s)
    assert len(talk.commands.calls) == bool(answer)
    [(what, how)] = s.skipped
    assert "computer" in what and "eyeball setup" in how
    assert not any("starts with the computer" in line for line in s.works)
    assert s.api is not None and "service of your own" in talk.shown  # the step went on


def test_where_nothing_can_start_it_the_summary_says_so(tmp_path, machine):
    talk = Talk(tmp_path)
    s = setup_with(talk, _boot(("there is nothing here to start it", None)))
    service.run(s)
    [(what, how)] = s.skipped
    assert "computer" in what and "there is nothing here to start it" in what
    assert "eyeball manager install" in how and "?" not in talk.shown


def test_an_upgrade_does_not_ask_about_it(tmp_path, machine):
    talk = Talk(tmp_path)
    s = setup_with(talk, _boot(), upgraded=True)
    service.run(s)
    assert "?" not in talk.shown and len(s.skipped) == 1


# -- the person's own services -----------------------------------------------


@pytest.mark.parametrize("units,said", [
    (["a.service"],
     "You already run 1 Eyeball service of your own. The manager's page offers to move it."),
    (["a.service", "b.service"],
     "You already run 2 Eyeball services of your own. The manager's page offers to move them."),
])
def test_services_of_their_own_are_counted_and_left_alone(tmp_path, machine, units, said):
    machine.units = units
    talk = Talk(tmp_path)
    service.run(setup_with(talk))
    assert said in talk.shown and talk.commands.calls == []


def test_not_knowing_about_other_services_is_no_problem(tmp_path, machine):
    machine.units = RunnerError("cannot run busctl")
    s = setup_with(Talk(tmp_path))
    service.run(s)
    assert s.api is not None


# -- the saved PATH ----------------------------------------------------------


def test_claude_is_added_to_a_path_saved_before_it(tmp_path, machine, monkeypatch):
    program(tmp_path / "new" / "claude")
    monkeypatch.setenv("PATH", f"{tmp_path}/new:/terminal")
    runner.write_service_env("/edited/in/settings")
    for _ in range(2):  # once is enough
        service.run(setup_with(Talk(tmp_path)))
        assert runner.read_service_env()["PATH"] == f"/edited/in/settings:{tmp_path}/new"


def test_programs_beside_claude_do_not_win_over_the_saved_ones(tmp_path, machine, monkeypatch):
    for folder, name in (("new", "claude"), ("new", "node"), ("chosen", "node")):
        program(tmp_path / folder / name)
    monkeypatch.setenv("PATH", f"{tmp_path}/new")
    runner.write_service_env(f"{tmp_path}/chosen")
    service.run(setup_with(Talk(tmp_path)))
    saved = runner.read_service_env()["PATH"]
    assert shutil.which("node", path=saved) == f"{tmp_path}/chosen/node"
    assert shutil.which("claude", path=saved) == f"{tmp_path}/new/claude"


def test_a_saved_path_is_left_alone_without_claude(tmp_path, machine, monkeypatch):
    monkeypatch.setenv("PATH", "/terminal")
    runner.write_service_env("/edited/in/settings")
    service.run(setup_with(Talk(tmp_path)))
    assert runner.read_service_env()["PATH"] == "/edited/in/settings"
