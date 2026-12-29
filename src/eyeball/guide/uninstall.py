"""`eyeball uninstall`: takes Eyeball off this computer and out of the projects
in the repo manager's list, and keeps the checks and their history.

It looks at everything first and refuses there, then lists what it will do and
asks. Each step can be repeated, so a second run finishes one that was cut
short: the list of projects goes last but for the program itself, which is what
runs this.
"""

from __future__ import annotations

import fnmatch
import json
import os
import subprocess
import sys
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

from .. import adoption, config, hostservers, manager, manager_app, repobook, runner, voice_setup
from ..errors import ValidationError
from ..install import setup
from ..repobook import Repo, RepoBook
from ..runner import LINGER_OFF, DetachedManager, RunnerError, SystemdManager, SystemdRunner
from ..supervisor import Owned, Supervisor, process_signature
from ..termlock import config_dir
from . import upgrade, voice
from .person import Person, Stop, find_program, plain

_AGAIN = "To finish, run: eyeball uninstall"
_RUNS = ("active", "activating", "reloading", "deactivating")
_AT_BOOT = ("enabled", "enabled-runtime")
# What Eyeball itself writes in its config folder. Anything else there is the
# person's own, such as a certificate or a file with a token.
_CONFIG_FILES = (
    "manager.json", "manager-running.json", "service.env", "setup.log", "transcribe.json",
    "machine_id", "remote_token", "host.sqlite", "terminal_password", "terminal_failures.json",
    "adoption.json", "adoption.batch", "unit-reload-pending", "detached-*.json",
    upgrade.NAME,
)
_BESIDE_THEM = ("{}", "{}.lock", "{}-wal", "{}-shm", "{}-journal", ".{}.*.tmp")
_CONFIG_NAMES = (*(form.format(name) for name in _CONFIG_FILES for form in _BESIDE_THEM),
                 ".transcribe-*.tmp")
_LOCK_NAMES = tuple(f"{name}.lock" for name in _CONFIG_FILES)
_SERVER_NAMES = ("*.json", ".*.json.*.tmp")
_LOG_NAMES = ("*.log", "*.log.1")
_AND_IGNORED = ", and its line in .gitignore, and that file, if nothing else is in it"


@dataclass
class _Project:
    slug: str
    path: str  # as the list has it
    root: Path | None = None  # what it leads to; None: nothing there is touched
    why_not: str = ""
    terminals: int | None = 0  # None: nobody knows
    programs: dict[int, Owned] = field(default_factory=dict)  # started here, and outlive it
    shown: setup.Deletable = setup.Deletable()  # what the person was asked about


@dataclass(frozen=True)
class _Voice:
    # What makes and revokes tokens. None: the token stays, and so does the file
    # that holds it, as it cannot be read again elsewhere.
    program: str | None
    left: str = ""  # what the person may still have to do


@dataclass(frozen=True)
class _Tool:
    """How this program was installed. Without a command, uv did not do it."""

    command: list[str] | None
    env: dict[str, str]
    source: str = ""  # the folder it was installed from
    uv_missing: bool = False


def main(run=subprocess.run) -> int:
    if os.geteuid() == 0:
        return _refuse("Run eyeball uninstall as yourself, not as root or with sudo: "
                       "Eyeball belongs to one person's account.")
    if sys.stdin is None or not sys.stdin.isatty():
        return _refuse("eyeball uninstall asks before it removes anything, so it needs a "
                       "terminal. Open one and run: eyeball uninstall")
    if os.environ.get("EYEBALL_TERMINAL_SESSION"):
        return _refuse("This terminal is inside Eyeball and would end halfway. Open a terminal "
                       "outside Eyeball and run: eyeball uninstall")
    # No log before the yes: until then nothing is written at all.
    person = Person(None, sys.stdin, sys.stdout, run=run)
    person.command = "eyeball uninstall"
    job = _Uninstall(person, run)
    try:
        return job.walk()
    except Stop as why:
        job.person.say(str(why))
        return 1
    except KeyboardInterrupt:
        job.person.show("")  # after the ^C
        job.person.say(job.if_interrupted)
        return 130
    except OSError as why:
        job.person.say(f"{_reason(why)}\n{job.if_interrupted}")
        return 1


def _refuse(why: str) -> int:
    print(why, file=sys.stderr)
    return 1


class _Uninstall:
    def __init__(self, person: Person, run):
        self.person = person
        self.run = run
        self.if_interrupted = "Nothing was changed."
        self.logs_were = None  # which folder of logs the person was asked about
        self.still_there: list[Path] = []  # folders that "delete" did not delete

    def walk(self) -> int:
        self._look()
        self._tell()
        if not self._agreed():
            self.person.say("Nothing was changed.")
            return 0
        delete = self._asked_to_delete()
        while self._more_terminals():
            if not self._agreed():
                self.person.say("Nothing was changed.")
                return 0
        self._act(delete)
        return self._remove_the_tool(delete)

    # -- looking: nothing is changed, and all reasons to refuse are here -------

    def _look(self) -> None:
        self._refuse_an_unfinished_move()
        try:
            if adoption.busy():
                raise Stop("A service is being moved to the repo manager. Try again in a few "
                           "minutes.")
            self.runner = runner.detect(self.run)
            self.systemd = isinstance(self.runner, SystemdRunner)
            repos = RepoBook().read().repos
            self.live = hostservers.live()
            self.off_units = self._refuse_what_is_theirs()
            self.template_is_theirs = self.systemd and self.runner.template_is_theirs()
            self.config_was = setup.identity(config_dir())
        except (RunnerError, repobook.Corrupt, OSError) as why:
            raise Stop(f"Nothing was changed, because Eyeball could not look at everything: "
                       f"{_reason(why)}") from why
        self.listed = [(repo.slug, repo.path) for repo in repos]
        self.projects = [self._project(repo) for repo in repos]
        listed = {project.slug for project in self.projects}
        # One can run on after it was lost from the list.
        self.orphans = {entry.slug: _Project(entry.slug, entry.path)
                        for entry in self.live if entry.slug not in listed}
        self._count_terminals()
        self.had_config = self.config_was is not None
        for project in self.projects:
            self._find_programs(project)
        self.voice = self._look_at_voice()
        self.tool = _tool()

    def _look_again(self) -> None:
        """The questions can stay open for long. From here on no service is moved."""
        self._refuse_an_unfinished_move()
        try:
            self.live = hostservers.live()
            self._refuse_what_is_theirs()
        except (RunnerError, OSError) as why:
            raise Stop(f"Nothing was changed, because Eyeball could not look at everything: "
                       f"{_reason(why)}") from why

    def _refuse_an_unfinished_move(self) -> None:
        if os.path.lexists(adoption.record_path()):  # only a manager puts this right
            raise Stop(
                "A service was being moved to the repo manager, and that was not brought to an "
                "end. To put the service back, run: eyeball manager install\nThe manager's page "
                "says if something is left to do. After that, run eyeball uninstall again.")

    def _find_programs(self, project: _Project) -> None:
        """What was started from the page of the project, such as a dev server."""
        if project.root:
            running = Supervisor(project.root / config.DIRNAME).still_running()
            project.programs.update({owned.pid: owned for owned in running.values()})

    def _programs(self) -> Iterable[tuple[str, Owned]]:
        for project in self.projects:
            for owned in project.programs.values():
                if process_signature(owned.pid) == owned.signature:
                    yield (f"{project.slug}: {plain(str(owned.name))} (process {owned.pid})",
                           owned)

    def _refuse_what_is_theirs(self) -> list[str]:
        """Stop where something runs Eyeball that Eyeball did not start: it
        would fail from then on. Gives the services that are off already."""
        reasons, off = [], []
        own_manager = SystemdManager(run=self.run) if self.systemd else DetachedManager()
        if self.systemd:
            units = adoption.find_units(self.run)
            if own_manager.is_theirs() and runner.MANAGER_UNIT not in units:
                units.append(runner.MANAGER_UNIT)
            on = []
            for unit in units:
                try:
                    active, enabled = adoption.unit_state(unit, self.run)
                except (LookupError, TypeError, ValueError) as why:
                    raise RunnerError(f"systemd does not say how {unit} is") from why
                (on if active in _RUNS or enabled in _AT_BOOT else off).append(unit)
            if on:
                reasons.append("\n".join([
                    "These services of your own run Eyeball. To stop them and turn them off, run:",
                    *(f"    systemctl --user disable --now {plain(unit)}" for unit in on)]))
        by_hand = [f"    {plain(entry.repo)}, on port {entry.port} (process {entry.pid})"
                   for entry in self.live
                   if not entry.slug or self.runner.pid(entry.slug) != entry.pid]
        running = hostservers.manager()
        own = own_manager.pid() if self.systemd else own_manager.pid(DetachedManager.NAME)
        self.manager_runs = own is not None
        self.manager_is_theirs = self.systemd and own_manager.is_theirs()
        self.manager_unit = (
            own_manager.unit_path if self.systemd and not self.manager_is_theirs
            and own_manager.unit_path.exists() else None)
        if running is not None and running.pid != own:
            by_hand.append(f"    the repo manager, on port {running.port} (process {running.pid})")
        if by_hand:
            reasons.append("\n".join([
                "These run without having been started by the repo manager or its service. Stop "
                "each one where you started it, with Ctrl-C in its terminal:", *by_hand]))
        if reasons:
            raise Stop("\n".join(["Nothing was changed, because Eyeball is still in use here.",
                                  *reasons, "Then run eyeball uninstall again."]))
        return off

    def _project(self, repo: Repo) -> _Project:
        found = _Project(repo.slug, repo.path)
        try:
            found.root = setup.project_root(repo.path)
        except FileNotFoundError:
            found.why_not = "its folder is not there"
        except setup.NotAProject as why:
            found.why_not = f"it is left alone, because {why}"
        except OSError as why:
            found.why_not = f"it is left alone, because it cannot be looked at: {why.strerror}"
        return found

    def _count_terminals(self) -> None:
        live = hostservers.live()
        for project in (*self.projects, *self.orphans.values()):
            counts = [manager_app.open_sessions(Repo(entry.slug, entry.path), entry.port)
                      for entry in live if entry.slug == project.slug]
            project.terminals = None if None in counts else sum(counts)

    def _look_at_voice(self) -> _Voice | None:
        path = voice_setup.saved_path()
        if not os.path.lexists(path):
            return None
        try:
            data = json.loads(path.read_text())
            token, named = data.get("token"), data.get("token_file")
            address = voice_setup.saved_address() or config.DEFAULT_VOICE_URL
        except (OSError, ValueError, AttributeError, ValidationError):
            return _Voice(None, "The file with Eyeball's access to transcribe cannot be read. If "
                                "transcribe has a token for Eyeball, take it back where "
                                "transcribe runs: transcribe token revoke eyeball")
        if token is None and named is None:
            return _Voice(None)
        if token is None:
            return _Voice(None, f"The token for transcribe is in a file of your own, "
                                f"{plain(str(named))}. The file and the token stay. To take the "
                                "token back, run this where transcribe runs: transcribe token "
                                "revoke eyeball")
        program = find_program("transcribe") or voice.in_uvs_folder(self.person)
        if program and voice_setup.is_here(address) and voice.is_own(address):
            return _Voice(program)
        parts = urlsplit(address)  # shown without a name and password in it
        return _Voice(None, "Eyeball's token stays valid in the transcribe at "
                            f"{plain(parts.netloc.rpartition('@')[2])}. To take it back, run this "
                            "on the computer where that runs: transcribe token revoke eyeball")

    # -- telling and asking ----------------------------------------------------

    def _tell(self) -> None:
        there = [project for project in self.projects if project.root]
        not_there = [project for project in self.projects if not project.root]
        steps = []
        if self.manager_unit:
            steps.append(f"Stop the repo manager, and remove its service {self.manager_unit}")
        elif self.manager_runs:
            steps.append("Stop the repo manager")
        if slugs := [project.slug for project in (*self.projects, *self.orphans.values())]:
            steps.append(f"Stop Eyeball for {', '.join(slugs)}"
                         + (", also at the start of the computer" if self.systemd else ""))
        if self.systemd and not self.template_is_theirs and self.runner.template_path.exists():
            steps.append(f"Remove the service of the projects, {self.runner.template_path}")
        if there:
            steps.append("\n".join([
                "Take Eyeball out of these projects: its skill in .claude/skills/eyeball; its "
                "entry in .mcp.json, and the file, if nothing else is in it; its hooks in "
                ".claude/settings.json, and the file, if nothing else is in it",
                *(f"      {_where(project)}" for project in there)]))
        if ignored := [project for project in there if setup.ignored_goes(project.root)]:
            steps.append("\n".join([
                "Take the line .eyeball/ out of .gitignore, and delete the file, if nothing else "
                "is in it, in these projects, which have no history:",
                *(f"      {_where(project)}" for project in ignored)]))
        if self.voice and self.voice.program:
            steps.append("Take back Eyeball's token for transcribe, and delete "
                         f"{voice_setup.saved_path()}")
        if self.tool.command and not self.tool.uv_missing:
            steps.append(f"Remove the program: {' '.join(self.tool.command)}")
        self.person.say("\n".join(["This removes Eyeball from this computer:",
                                   *(f"  {step}" for step in steps)]))
        if self.tool.command is None:
            self.person.say(
                f"The program itself stays, in {sys.prefix}, because it was not installed with "
                "uv tool install. Remove it afterwards, the way you installed it.")
        elif self.tool.uv_missing:
            self.person.say("The program itself stays for now, because uv, which installed it, "
                            "was not found.")
        if there:
            self.person.say("If .mcp.json or .claude/settings.json was there before Eyeball with "
                            "nothing in it, that cannot be told any more, and it goes too.")
        for project in not_there:
            self.person.say(f"In {project.slug} ({plain(project.path)}) nothing is changed: "
                            f"{project.why_not}.")
        if any(project.why_not == "its folder is not there" for project in not_there):
            self.person.say("If a folder is on a disk that is not connected, press Enter, connect "
                            "it, and start again.")
        for project in there:
            shown = setup.deletable(project.root)
            if shown.stays == setup.NOT_A_FOLDER:
                self.person.say(f"{plain(str(project.root / config.DIRNAME))} is not a folder, "
                                "so Eyeball did not make it, and it stays."
                                + (" The skill in that project was changed, and there is no "
                                   "place to move it to, so it stays too, unless you type delete "
                                   "later." if shown.skill else ""))
            for name, why in setup.unreadable(project.root):
                self.person.say(f"{plain(str(project.root / name))} will stay as it is, because "
                                f"{why}. To have Eyeball taken out of it, press Enter, repair it, "
                                "and start again.")
        if self.off_units:
            self.person.say("These services of your own are turned off, and stay. They need "
                            f"Eyeball to work: {', '.join(map(plain, self.off_units))}")
        if self.template_is_theirs:
            self.person.say(f"{self.runner.template_path} was not written by Eyeball, and stays.")
        if self.voice and self.voice.left:
            self.person.say(self.voice.left)
        if there or self.had_config:
            self.person.say(
                "Your checks and their history stay in each project, and your settings stay in "
                f"{config_dir()}, unless you say otherwise after this.")
        self.person.say(
            "Projects that were set up with eyeball init but never added to the repo manager "
            "cannot be found. To have Eyeball taken out of those too, press Enter and add them "
            "on the manager's page first.")
        self._tell_terminals()
        if programs := [f"  {told}" for told, _ in self._programs()]:
            self.person.say("\n".join([
                "These programs were started from a project's page and go on running. To stop "
                "them there, press Enter first:", *programs]))

    def _tell_terminals(self) -> None:
        lines = []
        for project in (*self.projects, *self.orphans.values()):
            if project.terminals is None:
                lines.append(f"  {project.slug}: it may have open terminals or chats")
            elif project.terminals:
                what = "terminal or chat" if project.terminals == 1 else "terminals or chats"
                lines.append(f"  {project.slug}: {project.terminals} open {what}")
        if lines:
            self.person.say("\n".join(["These open terminals and chats end, with what runs in them:",
                                       *lines]))

    def _agreed(self) -> bool:
        self.person.forget_typed()
        return self.person.yes("Remove Eyeball from this computer?")

    def _more_terminals(self) -> bool:
        """The questions can stay open for long. No terminal ends that the
        person was not told of."""
        everyone = (*self.projects, *self.orphans.values())
        told = [project.terminals for project in everyone]
        self._count_terminals()
        if not any(before is not None and (project.terminals is None
                                           or project.terminals > before)
                   for before, project in zip(told, everyone)):
            return False
        self.person.say("More terminals were opened meanwhile.")
        self._tell_terminals()
        return True

    def _asked_to_delete(self) -> bool:
        lines = []
        for project in self.projects:
            if project.root is None:
                continue
            folder = project.root / config.DIRNAME
            shown = setup.deletable(project.root)
            if self._holds_a_project(folder):
                shown = replace(shown, stays="a project of the list is in it")
            project.shown = shown
            if shown.stays:
                self.person.say(f"{plain(str(folder))} stays in any case, because "
                                f"{plain(shown.stays)}.")
            elif shown.is_link:
                lines.append(f"{plain(str(folder))} (only the link: what it leads to stays)"
                             f"{_AND_IGNORED}")
            elif shown.folder:
                lines.append(f"{plain(str(folder))}{_AND_IGNORED}")
                lines += [f"{plain(str(folder / name))} (a skill that was changed, kept by an "
                          "earlier uninstall)" for name in shown.kept]
            if shown.skill:
                lines.append(f"{plain(str(project.root / setup.SKILL))} (it was changed, or is "
                             "from another version)")
        if config_dir().is_symlink():
            lines.append(f"{config_dir()} (only the link: what it leads to stays)")
        elif self.had_config:
            lines.append(f"{config_dir()} (the list of projects, all settings, the terminal "
                         "password, and the devices you let in)")
        logs = DetachedManager().log_dir
        try:
            if _names_in(logs, _LOG_NAMES):
                self.logs_were = setup.identity(logs)
                lines.append(f"{logs} (logs)")
        except OSError as why:
            self.person.say(f"{logs} stays in any case, because it cannot be looked at: "
                            f"{why.strerror}.")
        if not lines:
            return False
        self.person.gap()
        self.person.say("\n".join([
            "You can also delete your checks, their history and your settings. That cannot be "
            "undone. It deletes:", *(f"  {line}" for line in lines)]))
        self.person.forget_typed()
        typed = self.person.ask("Type delete to delete all of these, or press Enter to keep them:")
        self.person.say("They will be deleted." if typed == "delete" else "They stay.")
        return typed == "delete"

    def _holds_a_project(self, folder: Path) -> bool:
        return any(other.root and other.root.is_relative_to(folder) for other in self.projects)

    # -- acting ----------------------------------------------------------------

    def _act(self, delete: bool) -> None:
        try:
            release = adoption.claim()
        except OSError as why:
            raise Stop(f"Nothing was changed: {_reason(why)}") from why
        if release is None:
            raise Stop("Nothing was changed, because a service is being moved to the repo "
                       "manager. Try again in a few minutes.")
        try:
            self._look_again()
            self.if_interrupted = f"Eyeball is only partly removed. {_AGAIN}"
            if self.had_config:
                self.person.log = config_dir() / "setup.log"
            self.person.gap()
            self._stop_the_manager()
            failed = [f"  {project.slug}: {why}"
                      for project in (*self.projects, *self.orphans.values())
                      if (why := self._take_out(project, delete)) is not None]
            if failed:
                raise Stop("\n".join(["Eyeball is only partly removed, because this did not "
                                      "work:", *failed, f"Put that right first. {_AGAIN}"]))
            try:
                if self.systemd and self.runner.remove_template():
                    self.person.say("The service of the projects is removed.")
                self._disconnect_voice()
                upgrade.path().unlink(missing_ok=True)  # or a new install would go on with it
                if delete:
                    self._delete_logs()
                if delete or not self.had_config:
                    self.person.log = None
                    self._delete_config(delete)
            except (RunnerError, OSError) as why:
                raise Stop(f"Eyeball is only partly removed: {_reason(why)}\nPut that right "
                           f"first. {_AGAIN}") from why
        finally:
            release()

    def _stop_the_manager(self) -> None:
        """First: nobody may add or start a project from here on."""
        if self.manager_runs or self.manager_unit:
            self.person.say("Stopping the repo manager.")
        try:
            if not self.manager_is_theirs:
                manager.take_down(self.run)
            now = [(repo.slug, repo.path) for repo in RepoBook().read().repos]
        except (RunnerError, repobook.Corrupt, OSError) as why:
            raise Stop(f"The repo manager could not be removed: {_reason(why)}\n{_AGAIN}") from why
        if now != self.listed:
            raise Stop("The list of projects changed meanwhile, so nothing was done but to stop "
                       f"the repo manager. {_AGAIN}")

    def _take_out(self, project: _Project, delete: bool) -> str | None:
        """Why it did not work, or None."""
        try:
            self._switch_off(project)
            if project.root is None:
                return None
            if setup.project_root(project.path) != project.root:
                return "its folder is another one than a moment ago"
            if why := self._served_by(project.root):
                return why
            self._find_programs(project)
            self.person.say(f"Taking Eyeball out of {project.slug}.")
            for action in setup.run_remove(project.root, not delete, project.shown):
                # Not logged: it can hold a command of the person's own.
                self.person.show(f"  {plain(action)}")
            folder = project.root / config.DIRNAME
            if delete and os.path.lexists(folder):
                self.still_there.append(folder)
        except (RunnerError, OSError, setup.NotAProject, repobook.Corrupt) as why:
            return _reason(why)
        return None

    def _served_by(self, root: Path) -> str | None:
        """Why the folder is in use, if a server was started there meanwhile."""
        inside = root / config.DIRNAME
        for entry in hostservers.live():
            # An older version did not record the folder, only its name.
            at = Path(os.path.realpath(entry.path)) if entry.path else None
            if at == root or at and at.is_relative_to(inside) or not at and entry.repo == root.name:
                return (f"Eyeball was started there meanwhile, on port {entry.port} (process "
                        f"{entry.pid}). Stop it where you started it, with Ctrl-C in its terminal")
        return None

    def _switch_off(self, project: _Project) -> None:
        """Without our template, a unit of that name is not ours to stop."""
        slug = project.slug
        if not self.template_is_theirs:
            if self.runner.boot_supported:
                self.runner.set_boot(slug, False)
            if self.runner.state(slug) not in ("inactive", "failed"):
                self.person.say(f"Stopping {slug}. This can take half a minute.")
                self.runner.stop(slug)
        if any(repo.slug == slug and repo.at_boot for repo in RepoBook().read().repos):
            # The list stays, and must not promise what no service does.
            RepoBook().update(lambda book: replace(book, repos=tuple(
                replace(repo, at_boot=False) if repo.slug == slug else repo
                for repo in book.repos)))

    def _disconnect_voice(self) -> None:
        if self.voice is None or not self.voice.program:
            return  # that file goes with the settings, if they go
        path = voice_setup.saved_path()
        how = f"To go on without that, delete {path}"
        listed = self.person.run([self.voice.program, "token", "list"], private=True)
        if listed.code:
            raise RunnerError(f"transcribe does not say which tokens it has. {how}")
        # None is left where a run ended between this and the next line.
        if voice_setup.APP in listed.out.split() and self.person.run(
                [self.voice.program, "token", "revoke", voice_setup.APP]).code:
            raise RunnerError(f"transcribe did not take back Eyeball's token. {how}")
        path.unlink(missing_ok=True)
        self.person.say("Eyeball is disconnected from transcribe.")

    def _delete_logs(self) -> None:
        logs = DetachedManager().log_dir
        if self.logs_were is not None and setup.identity(logs) == self.logs_were:
            _delete_files(logs, _LOG_NAMES)
            return
        try:
            _delete_files(logs, ())  # empty, where an earlier run was cut short
        except OSError:
            pass  # the person was told
        if os.path.lexists(logs):
            self.person.say(f"{logs} stays.")

    def _delete_config(self, tell: bool) -> None:
        folder = config_dir()
        if not self.had_config:  # made by the lock files of this run, unless more is in it
            _delete_files(folder, _LOCK_NAMES)
            if not os.path.lexists(folder):
                return
        if setup.identity(folder) != self.config_was:
            if tell:
                self.person.say(f"{folder} stays, because it was not there, or was another one, "
                                "when you were asked.")
            return
        if folder.is_symlink():
            folder.unlink()
        else:
            _delete_files(folder / "servers", _SERVER_NAMES)
            _delete_files(folder, _CONFIG_NAMES)
        if tell and os.path.lexists(folder):
            self.person.say(f"{folder} stays, because it holds files that are not Eyeball's: "
                            f"{', '.join(plain(name) for name in sorted(os.listdir(folder)))}")
        elif tell:
            self.person.say(f"{folder} is deleted.")

    # -- the end: this program itself --------------------------------------------

    def _remove_the_tool(self, deleted: bool) -> int:
        """Once uv has run, the files of this program are gone: nothing after it
        may need another one."""
        self.person.gap()
        self.person.say("\n".join(["What stays on this computer:",
                                   *(f"  {line}" for line in self._what_stays(deleted))]))
        self.person.say("Claude Code sessions that are open now know Eyeball until you start them "
                        "again.")
        self.person.gap()
        tool = self.tool
        if tool.command is None:
            self.person.say(
                f"The program itself is still here, in {sys.prefix}, because it was not installed "
                "with uv tool install. Remove it the way you installed it. If uv has another "
                "Eyeball, run: uv tool uninstall eyeball")
            return 0
        by_hand = "uv tool uninstall eyeball"
        failed = f"The program itself is still here. To remove it, run: {by_hand}"
        self.if_interrupted = failed
        if tool.uv_missing:
            self.person.say(f"uv, which installed Eyeball, was not found. {failed}")
            return 1
        if self.person.attach(tool.command, tool.env):
            self.person.say(failed)
            return 1
        self.person.say("Eyeball is removed.")
        return 0

    def _what_stays(self, deleted: bool) -> Iterable[str]:
        if not deleted and any(project.root for project in self.projects):
            yield ("Your checks and their history, in the folder .eyeball of each project. "
                   "After a new install, eyeball setup or eyeball init finds them")
        if not deleted and self.had_config:
            yield ("Your settings, the list of projects and the terminal password, in "
                   f"{config_dir()}")
        if not deleted and self.voice and not self.voice.program:
            yield (f"Eyeball's settings for transcribe, in {voice_setup.saved_path()}. After a "
                   "new install, eyeball setup finds them")
        for folder in self.still_there:
            yield f"{plain(str(folder))}, for the reason above"
        for told, owned in self._programs():
            yield (f"{told}, which was started from the project's page and still runs. To stop "
                   f"it, run: kill -- -{owned.pgid}")
        if self.tool.source:
            yield f"The folder that Eyeball was installed from: {plain(self.tool.source)}"
        yield "Claude Code, Tailscale and uv, if you have them"
        if find_program("transcribe"):
            service = "systemctl --user disable --now transcribe, then: " if self.systemd else ""
            yield ("transcribe, which turns speech into text. To remove it, run: "
                   f"{service}uv tool uninstall transcribe-service")
        if self.voice and self.voice.left:
            yield self.voice.left
        if self.systemd and self.runner.boot_problem() is None:
            yield ("Services that start before anybody logs in, which other programs may need. "
                   f"To turn that off, run: {LINGER_OFF}")


def _where(project: _Project) -> str:
    path = plain(project.path)
    leads_to = "" if str(project.root) == project.path else (
        f", which leads to {plain(str(project.root))}")
    return f"{project.slug}: {path}{leads_to}"


def _reason(why: Exception) -> str:
    text = str(why)
    if isinstance(why, OSError) and why.strerror:
        where = "" if why.filename is None else f"{os.fsdecode(why.filename)}: "
        text = f"{where}{why.strerror}"
    return "\n".join(plain(line) for line in text.splitlines())


def _tool() -> _Tool:
    """What uv noted beside this program, if uv tool installed it."""
    prefix = Path(sys.prefix)
    receipt = prefix / "uv-receipt.toml"
    if prefix.name != "eyeball" or not receipt.is_file():
        return _Tool(None, {})
    source = ""
    try:
        for one in tomllib.loads(receipt.read_text())["tool"]["requirements"]:
            if one["name"] == "eyeball":
                source = str(one.get("directory") or one.get("editable") or "")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass  # it is uv's all the same
    uv = find_program("uv")
    # The folder it really is in: uv may have been told of another one since.
    return _Tool([uv or "uv", "tool", "uninstall", "eyeball"],
                 {"UV_TOOL_DIR": str(prefix.parent)}, source, uv_missing=uv is None)


def _names_in(folder: Path, patterns: Iterable[str]) -> list[str]:
    """The files there whose names Eyeball gives; none in what a link leads to."""
    if folder.is_symlink() or not folder.is_dir():
        return []
    return [entry.name for entry in os.scandir(folder)
            if not entry.is_dir(follow_symlinks=False)
            and any(fnmatch.fnmatchcase(entry.name, pattern) for pattern in patterns)]


def _delete_files(folder: Path, patterns: Iterable[str]) -> None:
    """Those files, and the folder if nothing else is in it."""
    for name in sorted(_names_in(folder, patterns), key=lambda name: name == "manager.json"):
        (folder / name).unlink(missing_ok=True)
    if folder.is_dir() and not folder.is_symlink() and not os.listdir(folder):
        folder.rmdir()
