"""Moving services to the repo manager and back, on a made-up systemd."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eyeball import access, adoption, cli, config, hostservers, manager_app, network, termlock
from eyeball.errors import ValidationError
from eyeball.machine import Machine
from eyeball.manager_app import create_manager_app
from eyeball.repobook import MachineSettings, Network, Repo, RepoBook
from eyeball.runner import MARKER, DetachedRunner, RunnerError, SystemdRunner
from manager_fakes import Server, free_port, set_up
from test_adoption_plan import EXE, SECRET, Bus, command

OLD = "my-app.service"
NEW = "eyeball-repo@my-app.service"
OTHER = "website.service"
MANAGER = "eyeball-manager.service"
TLS = Network("0.0.0.0", ("my-box.example.ts.net",), "/certs/box.crt", "/certs/box.key")
UP = ("active", "activating", "reloading")


class Crash(BaseException):
    """The manager is gone: nothing catches it, nothing after it runs."""


class Systemd(Bus):
    """A small systemd: units that are enabled or not and run or not."""

    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        self.faults = {}  # (verb, unit) -> what to raise, each time
        self.hooks = {}  # (verb, unit) -> called after it is done
        self.log = []
        self.fails_at_start = {}  # unit -> the state it ends in
        self.changes = []
        self.linger = "yes"
        self.last_pid = 1000

    def runs_manager(self, **changes):
        """This process as the manager that systemd started."""
        self.add(MANAGER, EXE, "manager", text=MARKER + "\n", path=self.links() / MANAGER,
                 **{"MainPID": os.getpid(), **changes})

    def serving(self, repo, pid, ports):
        """What the manager's own look at a server says."""
        unit = self.units[OLD if repo.slug == "my-app" else OTHER]
        ok = unit["ActiveState"] == "active" and unit["MainPID"] == pid != 0
        return ports[0] if ok and not unit.get("silent") else None

    def state(self, name):
        unit = self.units.get(name)
        if unit is None:
            return False, "disabled"
        return unit["ActiveState"] in UP, unit["UnitFileState"]

    def _links_of(self, name, kind):
        return [p for p in self.links(kind).glob("**/*") if p.is_symlink() and (
            p.name == name or ("@" not in name and os.path.realpath(p)
                               == os.path.realpath(self.units[name]["FragmentPath"])))]

    def _enable(self, name, kind):
        """What the [Install] section says, and no more."""
        for line in Path(self.units[name]["FragmentPath"]).read_text().splitlines():
            if line.startswith("WantedBy="):
                for target in line.strip()[9:].split():
                    self.link(f"{target}.wants/{name}", name, kind)
        self._look_at_links(name)

    def _look_at_links(self, name):
        states = [k for k in ("enabled", "enabled-runtime") if self._links_of(name, k)]
        self.units[name]["UnitFileState"] = (states or ["disabled"])[0]

    def reboot(self):
        shutil.rmtree(self.links("enabled-runtime"), ignore_errors=True)
        for name, unit in self.units.items():
            self._look_at_links(name)
            on = unit["UnitFileState"] == "enabled"
            unit["ActiveState"] = "active" if on else "inactive"
            unit["SubState"] = "x"
            self.last_pid += 1
            unit["MainPID"] = self.last_pid if on else 0

    def _known(self, name):
        if name not in self.units:
            template = self.dir / (name.partition("@")[0] + "@.service")
            if "@" not in name or not template.exists():
                raise RunnerError(f"Unit {name} not found.")
            self.add(name, EXE, "serve", "--managed", name[13:-8], path=template,
                     text=template.read_text(), UnitFileState="disabled",
                     ActiveState="inactive", WantedBy=[])
        return self.units[name]

    def __call__(self, argv, **options):
        if argv[0] == "busctl":
            return super().__call__(argv, **options)
        if argv[0] == "loginctl" and "enable-linger" in argv:
            return subprocess.CompletedProcess(argv, 1, "", "refused")
        if argv[0] == "loginctl":
            return subprocess.CompletedProcess(argv, 0, f"Linger={self.linger}\n", "")
        if argv[0] == "journalctl":
            return subprocess.CompletedProcess(argv, 0, "\n".join(self.log) + "\n", "")
        assert argv[:2] == ["systemctl", "--user"]
        verb, *words = argv[2:]
        name = words[-1] if words else ""
        fault = self.faults.get((verb, name))
        if isinstance(fault, BaseException):
            raise fault
        if fault is not None:
            return subprocess.CompletedProcess(argv, 1, "", fault)
        try:
            out = self._do(verb, words, name, options)
        except RunnerError as exc:
            return subprocess.CompletedProcess(argv, 5, "", str(exc))
        if (verb, name) in self.hooks:
            self.hooks[verb, name]()
        return subprocess.CompletedProcess(argv, 0, out, "")

    def _do(self, verb, words, name, options):
        if verb == "show":
            unit = self.units.get(name, {"ActiveState": "inactive"})
            if "MainPID" in words:
                return f"MainPID={unit.get('MainPID', 0)}\n"
            if "UnitFileState" in words:
                return f"UnitFileState={unit.get('UnitFileState', '')}\n"
            return (f"ActiveState={unit['ActiveState']}\n"
                    f"SubState={unit.get('SubState', 'x')}\nNRestarts=0\n")
        if verb in ("daemon-reload", "reset-failed"):
            return ""
        self.changes.append((verb, name))
        unit = self._known(name)
        if verb == "start":
            if unit["ActiveState"] not in UP:
                clash = [n for n, u in self.units.items()
                         if n != name and u["ActiveState"] in (*UP, "deactivating")
                         and {n, name} <= {OLD, NEW}]
                assert not clash, f"{name} started while {clash} has its ports"
                self.last_pid += 1
                unit.update(ActiveState="active", SubState="running", MainPID=self.last_pid)
                unit.update(self.fails_at_start.get(name, {}))
        elif verb == "stop":
            if name == OLD:
                assert options["timeout"] == 120
            unit.update(ActiveState="inactive", SubState="dead", MainPID=0)
        elif verb in ("enable", "disable"):
            kind = "enabled-runtime" if "--runtime" in words else "enabled"
            if verb == "enable":
                self._enable(name, kind)
            else:
                for link in self._links_of(name, kind):
                    link.unlink()
                self._look_at_links(name)
        else:
            raise AssertionError(f"systemctl {verb} is not for the manager to call")
        return ""


@pytest.fixture(autouse=True)
def surroundings(monkeypatch, tmp_path):
    """No real systemd, a home folder of our own and no waiting."""
    popen = subprocess.Popen

    def refuse(argv, *args, **kwargs):
        pytest.fail(f"a test reached the real {argv}")

    def only_python(argv, *args, **kwargs):
        return (popen if argv[0] == sys.executable else refuse)(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", only_python)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(cli, "_tailnet_address", lambda: "100.64.0.7")
    monkeypatch.setattr(adoption, "eyeball_command", lambda exe: EXE)
    monkeypatch.setattr(adoption, "_POLL", 0.01)
    monkeypatch.setattr(adoption, "_BACK_TIME", 0.3, raising=False)


@pytest.fixture
def systemd(tmp_path):
    return Systemd(tmp_path)


@pytest.fixture
def book():
    return RepoBook()


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "code" / "my-app"
    (path / ".git").mkdir(parents=True)
    set_up(path, 7327, base_url="http://localhost:3000")
    stored = path / ".eyeball" / "config.json"
    stored.write_text(json.dumps({**json.loads(stored.read_text()), "mine": 1}))
    return path


def runs(systemd):
    return SystemdRunner(run=systemd, unit_dir=systemd.dir, exe=EXE)


def stored(folder):
    return json.loads((folder / ".eyeball" / "config.json").read_text())


@pytest.fixture
def old(systemd, folder):
    """`old(*flags, **changes)`: the service to move, and its plan."""

    def make(*flags, **changes):
        up = changes.get("ActiveState", "active") == "active"
        systemd.add(OLD, EXE, "serve", "--no-window", *flags, **{
            "WorkingDirectory": str(folder), "Environment": [f"API_TOKEN={SECRET}"],
            "MainPID": 900 if up else 0, **changes})
        return adoption.plan(OLD, systemd, RepoBook().read())

    return make


@pytest.fixture
def adopt(systemd, book):
    def run(plan, accepted=(), healthy=lambda slug: systemd.state(NEW)[0], timeout=5.0, **kw):
        return adoption.adopt(plan, set(accepted), book=book, runner=runs(systemd),
                              run=systemd, healthy=healthy, timeout=timeout,
                              **{"serving": systemd.serving, **kw})

    return run


def recover(systemd, healthy=None):
    """What a manager started later does."""
    return adoption.recover(
        RepoBook(), runs(systemd), systemd, healthy=healthy, serving=systemd.serving)


def record():
    return termlock.config_dir() / "adoption.json"


def assert_as_before(systemd, folder, before, state=(True, "enabled")):
    assert systemd.state(OLD) == state
    assert systemd.state(NEW) == (False, "disabled")
    assert RepoBook().read().repos == ()
    assert stored(folder) == before
    assert not record().exists()


# -- one move ----------------------------------------------------------------


def test_clean_move_keeps_ports_and_boot(systemd, old, adopt, folder, book):
    plan = old("--port", "7411", "--preview-port", "7412", "--terminal")
    before = stored(folder)
    seen = {}

    def healthy(slug):
        seen.update(json.loads(record().read_text()), mode=record().stat().st_mode & 0o777)
        return systemd.state(NEW)[0]

    assert adopt(plan, healthy=healthy) is None
    assert systemd.state(OLD) == (False, "disabled")
    assert systemd.state(NEW) == (True, "enabled")
    [repo] = book.read().repos
    assert repo == plan.repo and repo.at_boot and repo.env == {"API_TOKEN": SECRET}
    assert stored(folder) == {**before, "port": 7411, "preview_port": 7412}
    assert book.assign_ports("my-app") == (7411, 7412)
    assert not record().exists()
    assert (seen["unit"], seen["slug"], seen["was_enabled"], seen["was_active"]) == (
        OLD, "my-app", True, True)
    assert seen["mode"] == 0o600 and SECRET not in json.dumps(seen)


def test_the_record_is_written_before_anything_changes(systemd, old, adopt, folder, monkeypatch):
    plan, before = old(), stored(folder)

    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(adoption, "_write_record", full)
    assert "No space left" in adopt(plan)
    assert not [c for c in systemd.changes if c != ("start", OLD)]
    assert_as_before(systemd, folder, before)


def test_failed_start_rolls_back_and_says_why(systemd, old, adopt, folder):
    plan, before = old("--port", "7411"), stored(folder)
    systemd.fails_at_start[NEW] = {"ActiveState": "activating", "SubState": "auto-restart"}
    systemd.log = ["starting", f"bad token {SECRET}", "port 7411 is in use"]
    started = time.monotonic()
    why = adopt(plan, healthy=lambda slug: False, timeout=60.0)
    assert time.monotonic() - started < 10  # it does not wait for one that has failed
    assert "port 7411 is in use" in why and SECRET not in why
    assert "as before" in why
    assert_as_before(systemd, folder, before)


def test_one_that_never_answers_is_rolled_back(systemd, old, adopt, folder):
    plan, before = old(), stored(folder)
    why = adopt(plan, healthy=lambda slug: False, timeout=0.05)
    assert "7327" in why
    assert_as_before(systemd, folder, before)


def test_a_check_that_fails_now_and_then_is_asked_again(systemd, old, adopt):
    answers = iter([RunnerError("systemd is busy"), True])

    def healthy(slug):
        answer = next(answers)
        if answer is not True:
            raise answer
        return True

    assert adopt(old(), healthy=healthy) is None


@pytest.mark.parametrize("fault", [
    "Job canceled.", subprocess.TimeoutExpired("systemctl", 120)])
def test_a_stop_that_fails_is_rolled_back(systemd, old, adopt, folder, fault):
    plan, before = old(), stored(folder)
    systemd.faults["stop", OLD] = fault
    assert adopt(plan)
    assert_as_before(systemd, folder, before)


def test_a_service_still_running_after_its_stop_is_rolled_back(systemd, old, adopt, folder):
    plan, before = old(), stored(folder)
    systemd.hooks["stop", OLD] = lambda: systemd.units[OLD].update(ActiveState="deactivating")
    assert "did not stop" in adopt(plan)
    assert_as_before(systemd, folder, before)


def test_a_service_that_stays_enabled_is_rolled_back(systemd, old, adopt, folder):
    """As one enabled for every user of the machine does."""
    plan, before = old(), stored(folder)
    systemd.hooks["disable", OLD] = lambda: systemd.units[OLD].update(UnitFileState="enabled")
    assert "with the machine" in adopt(plan)
    assert_as_before(systemd, folder, before)


STEPS = (
    (adoption, "_write_record"), (RepoBook, "update"), (adoption, "_stop_old"),
    (adoption, "_write_ports"), (SystemdRunner, "set_boot"), (SystemdRunner, "start"),
    (adoption, "_wait_until_healthy"), (adoption, "_delete_record"),
)
UNDO_STEPS = (
    (adoption, "_stop_new"), (SystemdRunner, "set_boot"), (adoption, "_restore_ports"),
    (adoption, "_unlist"), (adoption, "_enable_old"), (adoption, "_start_old"),
    (adoption, "_delete_record"),
)


def trip(monkeypatch, step, when, raised):
    """Make one step raise the first time, before or after doing its work."""
    owner, name = step
    real = getattr(owner, name)
    left = [1]

    def tripped(*args, **kwargs):
        if left and when == "before":
            left.clear()
            raise raised
        result = real(*args, **kwargs)
        if left:
            left.clear()
            raise raised
        return result

    monkeypatch.setattr(owner, name, tripped)
    return left


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("step", range(len(STEPS)))
def test_error_at_any_step_leaves_the_old_service_running(
        systemd, old, adopt, folder, monkeypatch, step, when):
    plan, before = old("--port", "7411"), stored(folder)
    left = trip(monkeypatch, STEPS[step], when, RunnerError("it broke"))
    assert "it broke" in adopt(plan)
    assert not left
    assert_as_before(systemd, folder, before)


@pytest.mark.parametrize("verb", ["stop", "disable"])
@pytest.mark.parametrize("kind", ["crash", "power cut"])
@pytest.mark.parametrize("when", ["before", "after"])
def test_a_crash_between_stop_and_disable(systemd, old, adopt, folder, verb, kind, when):
    plan, before = old(), stored(folder)

    def crash():
        raise Crash

    (systemd.faults if when == "before" else systemd.hooks)[verb, OLD] = (
        Crash() if when == "before" else crash)
    with pytest.raises(Crash):
        adopt(plan)
    systemd.faults.clear(), systemd.hooks.clear()
    if kind == "power cut":
        systemd.reboot()
    assert recover(systemd) is None
    assert_as_before(systemd, folder, before)


@pytest.mark.parametrize("kind", ["crash", "power cut"])
@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("step", range(len(STEPS)))
def test_a_crash_at_any_step_is_rolled_back_by_the_next_manager(
        systemd, old, adopt, folder, monkeypatch, step, when, kind):
    plan, before = old("--port", "7411"), stored(folder)
    left = trip(monkeypatch, STEPS[step], when, Crash())
    with pytest.raises(Crash):
        adopt(plan)
    assert not left
    if kind == "power cut":
        systemd.reboot()
    assert recover(systemd) is None
    if (STEPS[step][1], when) == ("_delete_record", "after"):  # it was all done
        assert systemd.state(NEW) == (True, "enabled") and not systemd.state(OLD)[0]
    else:
        assert_as_before(systemd, folder, before)


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("step", range(len(UNDO_STEPS)))
def test_a_crash_while_rolling_back_is_finished_by_the_next_manager(
        systemd, old, adopt, folder, monkeypatch, step, when):
    plan, before = old("--port", "7411"), stored(folder)

    def broken(slug):  # from here on the move is being undone
        trip(monkeypatch, UNDO_STEPS[step], when, Crash())
        systemd.units[NEW]["ActiveState"] = "failed"
        return False

    with pytest.raises(Crash):
        adopt(plan, healthy=broken)
    assert recover(systemd) is None
    assert_as_before(systemd, folder, before)


@pytest.mark.parametrize("step", range(4))
def test_rollback_goes_on_after_a_step_that_fails(
        systemd, old, adopt, folder, monkeypatch, step):
    plan, before = old("--port", "7411"), stored(folder)

    def broken(slug):
        trip(monkeypatch, UNDO_STEPS[step], "before", RunnerError("this part broke"))
        systemd.units[NEW]["ActiveState"] = "failed"
        return False

    why = adopt(plan, healthy=broken)
    assert "this part broke" in why
    assert systemd.state(OLD) == (True, "enabled")
    assert record().exists()  # so that the rest is done later
    assert recover(systemd) is None
    assert_as_before(systemd, folder, before)


def test_an_old_service_that_cannot_be_put_back_says_what_to_run(systemd, old, adopt, folder):
    plan, before = old(), stored(folder)
    systemd.faults["start", OLD] = "Job failed."
    why = adopt(plan, healthy=lambda slug: False, timeout=0.05)
    assert f"systemctl --user start {OLD}" in why and "Job failed." in why
    assert "as before" not in why
    assert json.loads(record().read_text())["unit"] == OLD
    assert "not finished" in adopt(plan)  # and nothing else is moved meanwhile

    assert "systemctl --user start" in recover(systemd)
    assert record().exists()
    del systemd.faults["start", OLD]
    assert recover(systemd) is None
    assert_as_before(systemd, folder, before)


def test_interrupted_adoption_is_rolled_back_at_startup(systemd, old, adopt, folder, monkeypatch):
    plan, before = old(), stored(folder)
    trip(monkeypatch, (adoption, "_wait_until_healthy"), "before", Crash())
    with pytest.raises(Crash):
        adopt(plan)
    assert systemd.state(NEW)[0]
    assert recover(systemd, healthy=lambda slug: False) is None
    assert_as_before(systemd, folder, before)


def test_a_move_that_was_as_good_as_done_is_finished(systemd, old, adopt, monkeypatch, book):
    trip(monkeypatch, (adoption, "_delete_record"), "before", Crash())
    with pytest.raises(Crash):
        adopt(old())
    assert recover(systemd, healthy=lambda slug: systemd.state(NEW)[0]) is None
    assert systemd.state(NEW) == (True, "enabled")
    assert systemd.state(OLD) == (False, "disabled")
    assert [r.slug for r in book.read().repos] == ["my-app"]
    assert not record().exists()


def test_a_healthy_answer_is_not_enough_while_the_old_service_runs(
        systemd, old, adopt, folder, monkeypatch):
    plan, before = old(), stored(folder)
    trip(monkeypatch, (adoption, "_stop_old"), "before", Crash())
    with pytest.raises(Crash):
        adopt(plan)
    assert recover(systemd, healthy=lambda slug: True) is None
    assert_as_before(systemd, folder, before)


@pytest.mark.parametrize("text", ["", "{", "[]", '{"unit": 1}', '{"unit": "my-app.service"}'])
def test_a_damaged_record_is_kept_and_blocks(systemd, old, adopt, text):
    termlock.config_dir().mkdir(parents=True, exist_ok=True)
    record().write_text(text)
    assert str(record()) in recover(systemd)
    assert record().read_text() == text
    assert str(record()) in adopt(old())
    assert systemd.changes == []


def test_nothing_to_recover_touches_nothing(systemd):
    assert recover(systemd) is None
    assert systemd.calls == [] and systemd.changes == []


def test_ports_changed_by_hand_meanwhile_are_left(systemd, old, adopt, folder):
    def healthy(slug):
        config.save(folder / ".eyeball", {"port": 7555})
        systemd.units[NEW]["ActiveState"] = "failed"
        return False

    adopt(old("--port", "7411"), healthy=healthy)
    assert stored(folder)["port"] == 7555
    assert not record().exists()


def test_ports_that_were_not_in_the_file_are_not_there_after_a_rollback(
        systemd, old, adopt, folder):
    (folder / ".eyeball" / "config.json").write_text('{"mine": 1}')
    adopt(old("--port", "7411"), healthy=lambda slug: False, timeout=0.05)
    assert stored(folder) == {"mine": 1}


def test_a_new_service_that_is_still_stopping_is_waited_for(
        systemd, old, adopt, folder, monkeypatch):
    """The manager ends while a rollback stops the new service."""
    plan, before = old(), stored(folder)

    def killed():
        systemd.units[NEW].update(ActiveState="deactivating", SubState="stop-sigterm")
        raise Crash

    systemd.hooks["stop", NEW] = killed
    with pytest.raises(Crash):
        adopt(plan, healthy=lambda slug: False, timeout=0.05)
    systemd.hooks.clear(), systemd.changes.clear()
    assert recover(systemd) is None
    assert systemd.changes.index(("stop", NEW)) < systemd.changes.index(("start", OLD))
    assert systemd.units[NEW]["ActiveState"] == "inactive"
    assert_as_before(systemd, folder, before)


@pytest.mark.parametrize("how", [
    {"silent": True}, {"ActiveState": "failed"},
    {"ActiveState": "activating", "SubState": "auto-restart", "MainPID": 0}])
def test_an_old_service_that_runs_but_does_not_answer_is_not_back(
        systemd, old, adopt, folder, how):
    plan, before = old(), stored(folder)
    systemd.fails_at_start[OLD] = how
    why = adopt(plan, healthy=lambda slug: False, timeout=0.05)
    assert f"systemctl --user start {OLD}" in why and "as before" not in why
    assert record().exists()
    systemd.fails_at_start.clear()
    systemd.units[OLD].update(ActiveState="inactive", silent=False)
    assert recover(systemd) is None
    assert_as_before(systemd, folder, before)


def test_the_old_service_gets_time_to_answer(systemd, old, adopt, folder):
    plan, before = old(), stored(folder)
    asked = []

    def serving(repo, pid, ports):
        asked.append(pid)
        return ports[0] if len(asked) not in (2, 3) else None  # the first is before the move

    assert "as before" in adopt(
        plan, healthy=lambda slug: False, timeout=0.05, serving=serving)
    assert len(asked) == 4 and asked[0] != asked[-1]
    assert_as_before(systemd, folder, before)


def test_one_that_was_on_a_spare_pair_may_come_back_there(systemd, old, adopt, folder):
    plan, before = old(), stored(folder)
    assert "as before" in adopt(plan, healthy=lambda slug: False, timeout=0.05,
                                serving=lambda repo, pid, ports: 57317)
    assert_as_before(systemd, folder, before)


@pytest.mark.parametrize("flags, back", [((), True), (("--port", "7327"), False)])
def test_one_without_fixed_ports_may_come_back_on_another_pair(
        systemd, old, adopt, folder, flags, back):
    """It takes a spare pair when something has its ports by then."""
    plan, before = old(*flags), stored(folder)
    answers = iter([7327])
    why = adopt(plan, healthy=lambda slug: False, timeout=0.05,
                serving=lambda repo, pid, ports: next(answers, 57327))
    assert ("as before" in why) is back and record().exists() is not back
    if back:
        assert_as_before(systemd, folder, before)


def test_a_deleted_eyeball_folder_does_not_keep_the_record(systemd, old, adopt, folder):
    plan = old("--port", "7411")

    def healthy(slug):
        shutil.rmtree(folder / ".eyeball")
        systemd.units[NEW]["ActiveState"] = "failed"
        return False

    assert "as before" in adopt(plan, healthy=healthy)
    assert systemd.state(OLD) == (True, "enabled") and not record().exists()
    assert not (folder / ".eyeball").exists() and RepoBook().read().repos == ()


def test_one_that_does_not_answer_now_is_refused(systemd, old, adopt, folder):
    """After a failure nobody could tell whether it is back."""
    before = stored(folder)
    plan = old(silent=True)
    assert "does not answer" in adopt(plan)
    refused(systemd, folder, before)


@pytest.mark.parametrize("works", [True, False])
def test_the_ports_outlast_a_power_cut_before_the_record_goes(
        systemd, old, adopt, folder, monkeypatch, works):
    order = []
    sync, replace_, delete = adoption.sync_folder, os.replace, adoption._delete_record

    def replaced(a, b):
        replace_(a, b)
        if str(b).endswith("config.json"):
            order.append("written")

    monkeypatch.setattr(os, "replace", replaced)
    monkeypatch.setattr(adoption, "sync_folder", lambda path: (
        sync(path), order.append("synced") if path.name == ".eyeball" else None))
    monkeypatch.setattr(adoption, "_delete_record", lambda: (order.append("done"), delete()))
    adopt(old("--port", "7411"), healthy=lambda slug: works, timeout=0.05)
    assert order == ["written", "synced"] * (1 if works else 2) + ["done"]


def test_a_config_file_the_move_made_goes_with_it(systemd, old, adopt, folder):
    file = folder / ".eyeball" / "config.json"
    file.unlink()
    adopt(old("--port", "7411"), healthy=lambda slug: False, timeout=0.05)
    assert not file.exists() and not record().exists()

    def healthy(slug):  # the new server keeps something there
        file.write_text(json.dumps({**json.loads(file.read_text()), "server_id": "x"}))
        systemd.units[NEW]["ActiveState"] = "failed"
        return False

    adopt(old("--port", "7411"), healthy=healthy)
    assert stored(folder) == {"server_id": "x"}


def test_the_command_for_a_start_without_a_login_is_passed_on(systemd, old, adopt):
    systemd.linger = "no"
    told = []
    assert adopt(old(), tell=told.append) is None
    assert 'loginctl enable-linger "$USER"' in told[0]


# -- refusals ----------------------------------------------------------------


def refused(systemd, folder, before):
    assert systemd.changes == []
    assert_as_before(systemd, folder, before)


def test_unaccepted_drop_refuses_before_touching_anything(systemd, old, adopt, folder):
    before = stored(folder)
    plan = old(ExecStartPre=[command("/usr/bin/prepare")], ExecStop=[command("/usr/bin/end")])
    first, second = plan.drops
    why = adopt(plan, [first, second[:-1]])
    assert second in why and first not in why
    refused(systemd, folder, before)
    assert adopt(plan, plan.drops) is None


def test_a_blocked_plan_is_refused(systemd, old, adopt, folder):
    before = stored(folder)
    plan = old("--fancy")
    assert adopt(plan) == plan.blocked
    refused(systemd, folder, before)


@pytest.mark.parametrize("shared", [7327, 7328])
def test_a_port_of_a_listed_repo_is_refused(systemd, old, adopt, folder, tmp_path, book, shared):
    plan, before = old(), stored(folder)
    website = tmp_path / "website"
    website.mkdir()
    set_up(website, shared)
    listed, _ = book.add(website)
    why = adopt(plan)
    assert "website" in why and str(shared) in why
    assert systemd.changes == [] and not record().exists()
    assert book.read().repos == (listed,)
    assert stored(folder) == before and stored(website)["port"] == shared


@pytest.mark.parametrize("port", [[1], {"a": 1}, "7327", None, True])
def test_a_hand_edited_port_of_another_repo_is_no_obstacle(
        systemd, old, adopt, tmp_path, book, port):
    website = tmp_path / "website"
    website.mkdir()
    file = set_up(website, 7337) / "config.json"
    file.write_text(json.dumps({"port": port, "preview_port": 7338}))
    book.add(website)
    assert adopt(old()) is None


def test_a_repo_listed_since_the_plan_was_made_is_refused(systemd, old, adopt, folder, book):
    plan = old()
    listed, _ = book.add(folder)
    assert "list" in adopt(plan)
    assert book.read().repos == (listed,)
    assert systemd.changes == [] and not record().exists()


def test_a_port_taken_during_the_move_rolls_back(systemd, old, adopt, folder, tmp_path, book):
    plan = old("--port", "7411")
    website = tmp_path / "website"
    website.mkdir()

    def add():
        set_up(website, 7411)
        book.add(website)

    systemd.hooks["disable", OLD] = add
    assert "website" in adopt(plan)
    assert systemd.state(OLD) == (True, "enabled")
    assert [r.slug for r in book.read().repos] == ["website"]


def test_a_service_that_cannot_be_checked_from_here_is_refused(systemd, old, adopt, folder):
    before = stored(folder)
    plan = old("--host", "192.0.2.7")
    assert plan.blocked is None
    why = adopt(plan)
    assert "192.0.2.7" in why and why.index("--host tailscale") < why.index("0.0.0.0")
    refused(systemd, folder, before)


def test_a_service_on_tailscale_answers_here_too_and_moves(old, book, adopt):
    assert adopt(old("--host", "tailscale", "--allowed-host", "my-box.example.ts.net")) is None
    assert book.read().repos[0].network == Network("tailscale", ("my-box.example.ts.net",))


def test_a_unit_file_that_disabling_would_remove_blocks(systemd, old, tmp_path):
    """`systemctl disable` deletes a link in the unit folder, and with it the
    unit: it could not be enabled again."""
    old()
    file = systemd.dir / OLD
    file.rename(tmp_path / OLD)
    file.symlink_to(tmp_path / OLD)
    book = RepoBook().read()
    assert "link" in adoption.plan(OLD, systemd, book).blocked
    systemd.units[OLD]["UnitFileState"] = "disabled"
    assert adoption.plan(OLD, systemd, book).blocked is None


# -- other states ------------------------------------------------------------


def test_the_old_unit_file_is_never_deleted(systemd, old, adopt, folder):
    plan = old()
    file = systemd.dir / OLD
    before = (file.read_bytes(), file.stat().st_mtime_ns, file.stat().st_ino)
    adopt(plan, healthy=lambda slug: False, timeout=0.05)
    assert adopt(plan) is None
    assert (file.read_bytes(), file.stat().st_mtime_ns, file.stat().st_ino) == before


def test_a_unit_that_was_stopped_stays_stopped(systemd, old, adopt, folder, book):
    plan = old("--port", "7411", ActiveState="inactive")
    assert adopt(plan, healthy=lambda slug: pytest.fail("it does not run")) is None
    assert systemd.state(NEW) == (False, "enabled")
    assert systemd.state(OLD) == (False, "disabled")
    assert [r.at_boot for r in book.read().repos] == [True]
    assert stored(folder)["port"] == 7411


def test_a_stopped_unit_is_rolled_back_to_stopped(systemd, old, adopt, folder, monkeypatch):
    plan, before = old(ActiveState="inactive"), stored(folder)
    trip(monkeypatch, (SystemdRunner, "set_boot"), "after", RunnerError("it broke"))
    assert "it broke" in adopt(plan)
    assert_as_before(systemd, folder, before, (False, "enabled"))


def test_a_disabled_unit_is_not_started_with_the_machine(systemd, old, adopt, book):
    assert adopt(old(UnitFileState="disabled")) is None
    assert systemd.state(NEW) == (True, "disabled")
    assert not book.read().repos[0].at_boot
    assert ("disable", OLD) not in systemd.changes


@pytest.mark.parametrize("works", [True, False])
def test_a_unit_enabled_until_the_restart(systemd, old, adopt, folder, works):
    plan, before = old(UnitFileState="enabled-runtime"), stored(folder)
    adopt(plan, healthy=lambda slug: works, timeout=0.05)
    if works:
        assert systemd.state(NEW) == (True, "disabled")
        assert systemd.state(OLD) == (False, "disabled")
    else:
        assert_as_before(systemd, folder, before, (True, "enabled-runtime"))


def test_adopting_never_changes_machine_settings_by_itself(systemd, old, adopt, book):
    book.update(lambda b: replace(b, settings=MachineSettings(terminal=True)))
    before = book.read().settings
    plan = old("--host", "0.0.0.0", "--allowed-host", "my-box.example.ts.net")
    assert adopt(plan) is None
    assert book.read().settings == before
    assert book.read().repos[0].network == Network("0.0.0.0", ("my-box.example.ts.net",))


# -- what counts as healthy ---------------------------------------------------


def test_healthy_is_the_new_server_on_its_ports(systemd, old, adopt, folder, book, monkeypatch):
    pair = (free_port(), free_port())
    config.save(folder / ".eyeball", dict(zip(("port", "preview_port"), pair)))
    book.add(folder)
    pids = {}
    runner = runs(systemd)
    monkeypatch.setattr(runner, "pid", pids.get)
    repos = manager_app._Repos(book, runner, folder.parent)
    assert not repos.healthy("my-app")
    server = Server(folder, ports=pair, slug="my-app")
    try:
        assert not repos.healthy("my-app")  # not the one the runner started
        pids["my-app"] = server.process.pid
        assert repos.healthy("my-app")
        config.save(folder / ".eyeball", {"preview_port": free_port()})
        assert not repos.healthy("my-app")
        config.save(folder / ".eyeball", {"port": free_port(), "preview_port": pair[1]})
        assert not repos.healthy("my-app")
    finally:
        server.close()


def test_serving_is_the_units_own_server_on_a_whole_pair(folder):
    pair = (free_port(), free_port())
    repo = Repo("my-app", str(folder))
    serving = manager_app._Repos.serving
    server = Server(folder, ports=pair)
    try:
        assert serving(repo, server.process.pid, pair) == pair[0]
        # A unit may start eyeball through another program, as `uv run` does.
        assert serving(repo, os.getpid(), pair) == pair[0]
        assert serving(repo, 1 << 30, pair) is None
        assert serving(repo, server.process.pid, (pair[0], free_port())) is None
    finally:
        server.close()
    assert serving(repo, server.process.pid, pair) is None


# -- the API -----------------------------------------------------------------


class Api:
    def __init__(self, systemd, home, runner=None):
        self.systemd = systemd
        if MANAGER not in systemd.units:
            systemd.runs_manager()
        self.book = RepoBook(home=home)
        self.app = create_manager_app(
            Machine(), self.book, runner or runs(systemd), keyring=None, gate=None, lock=None,
            bind_host="127.0.0.1", allowed_hosts=[], on_restart=lambda: None,
            address=lambda: None, home=home, run=systemd)
        self.client = TestClient(
            self.app, base_url="http://localhost:7307", client=("127.0.0.1", 1),
            headers={access.DASHBOARD_HEADER: "1"})

    def get(self):
        r = self.client.get("/api/adoption")
        assert r.status_code == 200, r.text
        assert SECRET not in r.text
        now = r.json()
        for result in now["results"].values():
            assert result.pop("at") > 0  # another one for every move
        return now

    def post(self, *units, agree=False, **body):
        """`agree`: to end every session, though nobody could count them."""
        if agree:
            body["sessions"] = dict.fromkeys(units)
        return self.client.post("/api/adoption", json={"units": list(units), **body})

    def done(self):
        """What it says once nothing is being moved."""
        until = time.monotonic() + 10
        while (now := self.get())["running"] is not None or now["busy"]:
            assert time.monotonic() < until
            time.sleep(0.01)
        return now

    def move(self, *units, **body):
        r = self.post(*units, agree=True, **body)
        assert (r.status_code, r.json()) == (202, {"ok": True})
        return self.done()["results"]


@pytest.fixture
def api(systemd, tmp_path, monkeypatch):
    def healthy(self, slug):
        return systemd.state(f"eyeball-repo@{slug}.service")[0]

    monkeypatch.setattr(manager_app._Repos, "healthy", healthy)
    monkeypatch.setattr(manager_app._Repos, "serving", staticmethod(systemd.serving),
                        raising=False)
    monkeypatch.setattr(manager_app, "_ADOPT_WAIT", 0.3)
    return Api(systemd, tmp_path / "home")


@pytest.fixture
def two(systemd, old, tmp_path):
    """my-app and website, with the same address settings."""
    flags = ("--host", "0.0.0.0", "--allowed-host", "my-box.example.ts.net")
    old(*flags)
    path = tmp_path / "code" / "website"
    (path / ".git").mkdir(parents=True)
    set_up(path, 7337)
    systemd.add(OTHER, EXE, "serve", "--no-window", *flags, WorkingDirectory=str(path),
                MainPID=901)
    return path


MOVED = {"name": "my-app", "moved": True, "message": None}
OTHER_MOVED = {**MOVED, "name": "website"}


COMMON = {"host": "0.0.0.0", "allowed_hosts": ["my-box.example.ts.net"],
          "tls_cert": None, "tls_key": None}


def test_the_list_of_services_and_a_batch(api, systemd, two, folder):
    shown = api.get()
    assert [u["unit"] for u in shown["units"]] == [OLD, OTHER]
    assert shown["units"][0]["sessions"] is None  # it runs, and does not answer
    assert shown["units"][0]["env_names"] == ["API_TOKEN"]
    assert shown["common_network"] == COMMON
    assert (shown["running"], shown["results"], shown["problem"]) == (None, {}, None)

    systemd.fails_at_start[NEW] = {"ActiveState": "failed"}
    results = api.move(OLD, OTHER)
    assert "as before" in results[OLD]["message"] and results[OLD]["moved"] is False
    assert results[OTHER] == OTHER_MOVED
    assert [r.slug for r in api.book.read().repos] == ["website"]
    assert api.book.read().settings == MachineSettings()

    # What was moved is not offered again, unless its old service is back.
    assert [u["unit"] for u in api.get()["units"]] == [OLD]
    systemd.units[OTHER]["ActiveState"] = "active"
    systemd.add("nothing.service", "/usr/bin/web")
    results = api.move("nothing.service")
    # Named by its unit, as its repo is not known; the earlier results stay.
    assert results["nothing.service"]["name"] == "nothing.service"
    assert results["nothing.service"]["message"] and results[OTHER] == OTHER_MOVED
    [_, back] = api.get()["units"]
    assert back["unit"] == OTHER and "list" in back["blocked"] and back["was_active"]


def test_moved_is_not_said_of_a_service_that_can_be_moved_again(api, systemd, two):
    api.move(OLD, OTHER)
    api.book.remove("my-app")
    systemd.units[OLD].update(ActiveState="active", MainPID=900)
    api.app.state.adoptions._seen = None
    now = api.get()
    assert [u["unit"] for u in now["units"]] == [OLD]
    assert now["results"] == {OTHER: OTHER_MOVED}
    assert api.move(OLD)[OLD] == MOVED


@pytest.mark.parametrize("active", [True, False])
@pytest.mark.parametrize("at_boot", [True, False])
def test_an_enabled_service_of_a_listed_repo_says_how_to_switch_it_off(
        systemd, old, folder, book, active, at_boot):
    book.add(folder)
    book.update(lambda b: replace(b, repos=(replace(b.repos[0], at_boot=at_boot),)))
    plan = old(ActiveState="active" if active else "inactive")
    assert plan.listed and "already in the repo manager's list" in plan.blocked
    assert ("both this service and the manager's start" in plan.blocked) is at_boot
    now = "--now " if active else ""
    assert plan.blocked.endswith(f"\nsystemctl --user disable {now}{OLD}")
    assert ("ends its terminal sessions and chats" in plan.blocked) is active
    off = old(UnitFileState="disabled")
    assert off.listed and "disable" not in off.blocked


def test_a_drop_must_be_accepted_as_it_is_now(api, systemd, old):
    old(ExecStartPre=[command("/usr/bin/prepare")])
    [drop] = api.get()["units"][0]["drops"]
    assert drop in api.move(OLD)[OLD]["message"]
    systemd.units[OLD]["Restart"] = "always"
    assert "Restart=always" in api.move(OLD, accepted_drops={OLD: [drop]})[OLD]["message"]
    assert systemd.changes == []
    systemd.units[OLD]["Restart"] = "on-failure"
    assert api.move(OLD, accepted_drops={OLD: [drop]}) == {OLD: MOVED}


def test_open_sessions_need_confirmation(api, systemd, old, folder):
    old()
    server = Server(folder, sessions=2)
    try:
        assert api.get()["units"][0]["sessions"] == 2
        r = api.post(OLD)
        assert (r.status_code, r.json()["sessions"]) == (409, 2)
        assert systemd.changes == [] and api.get()["results"] == {}
    finally:
        server.close()
    systemd.units[OLD].update(ActiveState="inactive", MainPID=0)
    api.app.state.adoptions._seen = None
    assert api.get()["units"][0]["sessions"] == 0
    assert api.post(OLD).status_code == 202  # a service that is stopped has none
    assert api.done()["results"] == {OLD: MOVED}


def test_an_unknown_number_of_sessions_needs_confirmation(api, systemd, old):
    old()
    r = api.post(OLD)
    assert (r.status_code, r.json()["sessions"]) == (409, None)
    assert systemd.changes == []


@pytest.mark.parametrize("now, agreed, goes_on", [
    (0, {}, True), (2, {OLD: 2}, True), (1, {OLD: 2}, True), (None, {OLD: None}, True),
    (3, {OLD: None}, True),
    (3, {OLD: 2}, False), (1, {OLD: 0}, False), (None, {OLD: 2}, False), (None, {OLD: 0}, False),
    (1, {}, False), (None, {}, False), (1, {OTHER: 5}, False),
])
def test_only_the_sessions_the_owner_was_told_of_are_ended(
        api, systemd, old, monkeypatch, now, agreed, goes_on):
    old()
    monkeypatch.setattr(manager_app._Repos, "sessions_of", lambda self, plan: now)
    r = api.post(OLD, sessions=agreed)
    if goes_on:
        assert r.status_code == 202 and api.done()["results"] == {OLD: MOVED}
    else:
        assert r.status_code == 409
        assert (r.json()["sessions"], r.json()["units"]) == (now, {OLD: now})
        assert systemd.changes == [] and api.get()["results"] == {}


def test_one_repo_with_sessions_nobody_was_told_of_refuses_the_batch(
        api, systemd, two, monkeypatch):
    counts = {OLD: 1, OTHER: 2}
    monkeypatch.setattr(
        manager_app._Repos, "sessions_of", lambda self, plan: counts[plan.unit])
    r = api.post(OLD, OTHER, sessions={OLD: 1, OTHER: 0})
    assert (r.status_code, r.json()["sessions"], r.json()["units"]) == (409, 3, counts)
    assert systemd.changes == []


def test_a_session_opened_during_the_batch_keeps_only_that_service(
        api, systemd, two, monkeypatch):
    counts = {OLD: iter([1, 2]), OTHER: iter([1, 1])}
    monkeypatch.setattr(
        manager_app._Repos, "sessions_of", lambda self, plan: next(counts[plan.unit], 1))
    assert api.post(OLD, OTHER, sessions={OLD: 1, OTHER: 1}).status_code == 202
    results = api.done()["results"]
    assert results[OLD]["moved"] is False
    assert "a terminal session or chat was opened there meanwhile" in results[OLD]["message"]
    assert results[OTHER] == OTHER_MOVED
    assert systemd.state(OLD) == (True, "enabled")


def test_a_result_stays_until_its_service_is_moved_again(api, systemd, two):
    systemd.fails_at_start[NEW] = {"ActiveState": "failed"}
    kept = api.move(OLD)[OLD]
    assert not kept["moved"]
    assert api.move(OTHER) == {OLD: kept, OTHER: OTHER_MOVED}
    del systemd.fails_at_start[NEW]
    seen = []
    systemd.hooks["disable", OLD] = lambda: seen.append(api.get())
    assert api.move(OLD) == {OLD: MOVED, OTHER: OTHER_MOVED}
    assert (seen[0]["batch"], seen[0]["results"]) == ({OLD: "my-app"}, {OTHER: OTHER_MOVED})
    assert api.get()["batch"] == {}


def test_a_second_request_while_one_runs_is_409(api, systemd, old, folder):
    old()
    go, there = threading.Event(), threading.Event()

    def hold():
        there.set()
        assert go.wait(10)

    systemd.hooks["disable", OLD] = hold
    assert api.post(OLD, agree=True).status_code == 202
    assert there.wait(10)
    try:
        now = api.get()
        assert (now["running"], now["results"], now["problem"]) == (OLD, {}, None)
        assert api.post(OLD, agree=True).status_code == 409
        # Nothing else may be done to the repo meanwhile.
        for method, path, body in (
            ("POST", "start", None), ("POST", "stop", {"confirm": True}),
            ("PUT", "settings", {"tester": True}), ("PUT", "boot", {"on": False}),
        ):
            r = api.client.request(method, f"/api/repos/my-app/{path}", json=body)
            assert (r.status_code, "busy" in r.json()["detail"]) == (409, True), path
        assert api.client.delete("/api/repos/my-app?confirm=true").status_code == 409
    finally:
        go.set()
    assert api.done()["results"] == {OLD: MOVED}


def test_a_batch_says_which_services_wait(api, systemd, two):
    seen = []
    for unit in (OLD, OTHER):
        systemd.hooks["disable", unit] = lambda: seen.append(api.get())
    api.move(OLD, OTHER)
    assert [(now["running"], now["waiting"]) for now in seen] == [(OLD, [OTHER]), (OTHER, [])]
    assert seen[1]["batch"] == {OLD: "my-app", OTHER: "website"}
    assert api.get()["waiting"] == []


def test_the_batch_ends_when_a_service_cannot_be_put_back(api, systemd, two, folder):
    systemd.fails_at_start[NEW] = {"ActiveState": "failed"}
    systemd.faults["start", OLD] = "Job failed."
    results = api.move(OLD, OTHER)
    assert f"systemctl --user start {OLD}" in results[OLD]["message"]
    assert "not moved" in results[OTHER]["message"]
    assert systemd.state(OTHER) == (True, "enabled")
    assert api.get()["problem"] == results[OLD]["message"]
    r = api.post(OTHER, agree=True)
    assert r.status_code == 409 and OLD in r.json()["detail"]

    # The next manager tries again, before anybody can do anything to the repo.
    del systemd.faults["start", OLD]
    later = Api(systemd, folder.parent)
    later.app.state.adoptions.recover()
    done = later.done()
    assert done["problem"] is None and "undone" in done["results"][OLD]["message"]
    assert systemd.state(OLD) == (True, "enabled") and not record().exists()


def test_recovery_does_not_hold_up_the_manager(api, systemd, old, adopt, monkeypatch):
    trip(monkeypatch, (adoption, "_wait_until_healthy"), "before", Crash())
    with pytest.raises(Crash):
        adopt(old())
    systemd.units[NEW]["ActiveState"] = "failed"
    go = threading.Event()
    systemd.hooks["start", OLD] = lambda: go.wait(10)
    api.app.state.adoptions.recover()
    try:
        assert api.get()["busy"]
        assert api.client.get("/api/repos").status_code == 200
        assert api.client.post("/api/repos/my-app/start").status_code in (404, 409)
        assert api.post(OLD, agree=True).status_code == 409
    finally:
        go.set()
    api.done()
    assert systemd.state(OLD) == (True, "enabled")


def test_a_damaged_record_is_reported_and_blocks(api, systemd, old):
    old()
    termlock.config_dir().mkdir(parents=True, exist_ok=True)
    record().write_text("{")
    api.app.state.adoptions.recover()
    assert str(record()) in api.get()["problem"]
    r = api.post(OLD, agree=True)
    assert r.status_code == 409 and str(record()) in r.json()["detail"]
    assert record().read_text() == "{" and systemd.changes == []
    record().unlink()
    assert api.get()["problem"] is None


def test_use_for_machine_sets_it_and_clears_matching_overrides(api, systemd, two, folder):
    wanted = Network("0.0.0.0", ("my-box.example.ts.net",))
    for name, own in (("one", wanted), ("two", Network("192.0.2.9"))):
        path = folder.parent / name
        path.mkdir()
        api.book.update(lambda b: replace(b, repos=(*b.repos, Repo(name, str(path), network=own))))
    body = {"use_for_machine": True, "common_network": api.get()["common_network"]}
    assert api.move(OLD, OTHER, **body) == {OLD: MOVED, OTHER: OTHER_MOVED}
    now = api.book.read()
    assert now.settings == MachineSettings(network=wanted)
    assert {r.slug: r.network for r in now.repos} == {
        "one": None, "two": Network("192.0.2.9"), "my-app": None, "website": None}


@pytest.mark.parametrize("sent", [None, {**COMMON, "allowed_hosts": []}])
def test_use_for_machine_needs_the_address_the_page_showed(api, systemd, two, sent):
    r = api.post(OLD, agree=True, use_for_machine=True, common_network=sent)
    assert r.status_code == 409
    assert systemd.changes == [] and api.book.read().settings == MachineSettings()
    assert not api.get()["busy"]


def test_use_for_machine_is_refused_when_the_services_no_longer_agree(api, systemd, two):
    systemd.units[OTHER]["ExecStart"] = [command(EXE, "serve", "--no-window")]
    r = api.post(OLD, agree=True, use_for_machine=True, common_network=COMMON)
    assert r.status_code == 409
    assert systemd.changes == [] and api.book.read().settings == MachineSettings()


def test_an_address_that_cannot_be_used_refuses_the_batch(api, systemd, two, monkeypatch):
    def check(value):
        raise ValidationError("the certificate is not usable")

    monkeypatch.setattr(network, "check", check)
    r = api.post(OLD, agree=True, use_for_machine=True, common_network=COMMON)
    assert r.status_code == 422 and "certificate" in r.json()["detail"]
    assert systemd.changes == [] and api.book.read().settings == MachineSettings()


def test_machine_settings_stay_when_every_service_went_back(api, systemd, two):
    systemd.fails_at_start[NEW] = {"ActiveState": "failed"}
    results = api.move(OLD, use_for_machine=True, common_network=COMMON)
    assert "machine's address settings" in results[OLD]["message"]
    assert api.book.read().settings.network.host == "0.0.0.0"
    assert api.book.read().repos == ()


# -- the manager as a service, and its end --------------------------------------


@pytest.mark.parametrize("changes", [
    {"MainPID": 1}, {"MainPID": 0, "ActiveState": "inactive"}, {"UnitFileState": "disabled"},
    {"UnitFileState": "enabled-runtime"}, None])
def test_only_a_manager_that_starts_with_the_machine_moves_services(
        api, systemd, old, changes):
    """Else a power cut in the middle leaves nobody to put the service back."""
    old()
    if changes is None:
        (systemd.links() / MANAGER).unlink()
    else:
        systemd.runs_manager(**changes)
    shown = api.get()
    assert [u["unit"] for u in shown["units"]] == [OLD]
    service = shown["manager_service"]
    assert service["ready"] is False and service["command"] == "eyeball manager install"
    r = api.post(OLD, agree=True)
    assert r.status_code == 409 and "eyeball manager install" in r.json()["detail"]
    assert systemd.changes == [] and not api.get()["busy"]


def test_a_manager_that_waits_for_a_login_says_so_and_goes_on(api, systemd, old):
    old()
    assert api.get()["manager_service"] == {"ready": True, "message": None, "command": None}
    systemd.linger = "no"
    api.app.state.adoptions._seen = None
    service = api.get()["manager_service"]
    assert service["ready"] and "logs in" in service["message"]
    assert service["command"] == 'loginctl enable-linger "$USER"'
    result = api.move(OLD)[OLD]
    assert result["moved"] and 'loginctl enable-linger "$USER"' in result["message"]


def test_nothing_ends_the_manager_during_a_move(api, systemd, old):
    old()
    go, there = threading.Event(), threading.Event()
    systemd.hooks["disable", OLD] = lambda: (there.set(), go.wait(10))
    assert api.post(OLD, agree=True).status_code == 202
    try:
        assert there.wait(10)
        r = api.client.post("/api/restart")
        assert r.status_code == 409 and "moved" in r.json()["detail"]
        assert adoption.claim() is None  # what `eyeball manager uninstall` asks
    finally:
        go.set()
    api.done()
    adoption.claim()()
    assert api.client.post("/api/restart").status_code == 202
    r = api.post(OLD, agree=True)  # it is on its way out
    assert r.status_code == 409 and "restart" in r.json()["detail"]


def test_nothing_ends_the_manager_between_two_moves(api, systemd, two, monkeypatch):
    """Nobody holds the lock of a single move then."""
    claims, move = [], manager_app._Adoptions._move

    def moved(*args):
        claims.append(adoption.claim())
        why = move(*args)
        claims.append(adoption.claim())
        return why

    monkeypatch.setattr(manager_app._Adoptions, "_move", moved)
    assert api.move(OLD, OTHER) == {OLD: MOVED, OTHER: OTHER_MOVED}
    assert claims == [None] * 4
    adoption.claim()()


def test_nothing_is_moved_while_the_manager_is_installed_or_uninstalled(api, systemd, old):
    old()
    release = adoption.claim()
    r = api.post(OLD, agree=True)
    assert r.status_code == 409 and "uninstall" in r.json()["detail"]
    assert systemd.changes == [] and not api.get()["busy"]
    release()
    assert api.move(OLD) == {OLD: MOVED}


def test_a_refused_batch_lets_go(api, systemd, old, monkeypatch):
    old()
    assert api.post(OLD).status_code == 409  # nobody agreed to end its sessions
    adoption.claim()()


def test_polls_get_the_last_list_while_one_is_made(api, systemd, old, monkeypatch):
    old()
    adoptions = api.app.state.adoptions
    first = api.get()
    look = adoptions._look
    go, there = threading.Event(), threading.Event()

    def slow():
        there.set()
        assert go.wait(10)
        return look()

    monkeypatch.setattr(adoptions, "_look", slow)
    monkeypatch.setattr(manager_app, "_PLANS_AGE", 0.0)
    refresh = threading.Thread(target=api.get)
    refresh.start()
    try:
        assert there.wait(10)
        assert api.get() == first  # at once
        adoptions._moved += 1  # one from before a move is no answer
        waiting = threading.Thread(target=api.get)
        waiting.start()
        waiting.join(0.2)
        assert waiting.is_alive()
    finally:
        go.set()
    refresh.join(10), waiting.join(10)


def test_without_systemd_there_is_nothing_to_adopt(systemd, old, tmp_path):
    old()
    systemd.calls.clear()
    api = Api(systemd, tmp_path / "home", runner=DetachedRunner(exe=EXE))
    assert api.get()["units"] == []
    r = api.post(OLD, agree=True)
    assert r.status_code == 409 and "systemd" in r.json()["detail"]
    assert systemd.calls == [] and systemd.changes == []


def test_a_systemd_that_does_not_answer_still_lets_the_page_report(api, systemd):
    def silent(argv, **options):
        raise subprocess.TimeoutExpired(argv, 10)

    api.app.state.adoptions._run = silent
    shown = api.get()
    assert shown["units"] == [] and "did not finish" in shown["units_error"]


def test_polling_does_not_ask_systemd_each_time(api, systemd, old):
    old()
    api.get()
    asked = len(systemd.calls)
    api.get()
    assert len(systemd.calls) == asked


def test_a_list_made_while_a_service_moved_is_not_shown_afterwards(api, systemd, old, monkeypatch):
    old()
    adoptions = api.app.state.adoptions
    look, before = adoptions._look, adoptions._look()
    late = [before]

    def slow():
        if not late:
            return look()
        found = late.pop()
        assert api.post(OLD, agree=True).status_code == 202
        until = time.monotonic() + 10
        while adoptions._busy.locked():
            assert time.monotonic() < until
            time.sleep(0.01)
        return found

    monkeypatch.setattr(adoptions, "_look", slow)
    api.get()
    now = api.get()
    assert (now["units"], now["results"]) == ([], {OLD: MOVED})
