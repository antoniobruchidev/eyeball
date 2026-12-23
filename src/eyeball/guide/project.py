"""The first project: one folder added to the repo manager, set up for Eyeball
and started, through the same routes as the manager's page."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

from .. import catalogue, gitctx, hostservers
from ..errors import ValidationError
from ..repobook import Repo
from ..runner import RunnerError
from .managerapi import ApiError
from .person import GaveUp
from .state import ADD_LATER, Setup

_START_SECONDS = 30.0
_LOG_LINES = 10
_UP = ("running", "running_elsewhere")
_NO_PROJECT = ("A first project", ADD_LATER)
WHAT_RUNS = _ONE_RUNS, _THESE_RUN = "Eyeball is running for ", "Running projects: "
# What `eyeball init` answers about a file it cannot read.
_LEFT_ALONE = re.compile(r"SKIPPED (.+?): (.+?)\. Left it untouched")


def run(s: Setup) -> None:
    try:
        listed = s.api.call("GET", "/api/repos")
    except ApiError as why:
        s.skipped.append(_NO_PROJECT)
        raise GaveUp(f"Your projects could not be looked up: {why.detail}") from why
    at_boot = listed["machine"]["boot_supported"]
    if listed["repos"]:
        [first, *others] = listed["repos"]
        if s.upgraded or others or not _go_on_with(s, first, at_boot):
            _name_the_projects(s, listed["repos"])
        return
    if s.upgraded:
        s.skipped.append(_NO_PROJECT)
        return
    folder, warnings = _choose(s)
    slug = _add(s, folder, warnings, at_boot)
    _start(s, slug, at_boot)
    if at_boot:
        _start_with_the_computer(s, slug)


def _page(s: Setup) -> str:
    return f"http://127.0.0.1:{s.api.port}"


# -- a first project that is there already ---------------------------------------


def _go_on_with(s: Setup, row: dict, at_boot: bool) -> bool:
    """What an interrupted setup may have left undone for its only project, each
    after a yes, as the person may also want it like that. False where nothing
    was done: then the list says how it is."""
    slug, state = row["slug"], row["state"]
    if at_boot and row["at_boot"]:  # the last thing that setup does for it
        return False
    if state in ("running", "starting"):
        if at_boot:
            if s.person.yes(f"Should Eyeball for {slug} start by itself with the computer?"):
                _start_with_the_computer(s, slug)
            else:
                s.skipped.append(_boot_to_do(s, slug))
        return False
    if state not in ("stopped", "not_set_up"):
        return False
    folder, is_set_up = Path(row["path"]), state == "stopped"
    if is_set_up:
        s.person.say(f"{slug} is in the repo manager's list, but it is not running.")
    else:
        s.person.say(f"{slug} is in the repo manager's list, but it is not set up yet.")
    if not _agrees(s, folder, is_set_up, at_boot):
        return False
    if is_set_up:
        _tell_if_claude_cannot_use(s, slug, folder)
    else:
        _set_up(s, slug, folder, at_boot)
    _start(s, slug, at_boot)
    if at_boot:
        _start_with_the_computer(s, slug)
    return True


def _name_the_projects(s: Setup, rows: list[dict]) -> None:
    s.person.say("You already have projects in the repo manager. "
                 f"To add more, open its page: {_page(s)}")

    def named(*states: str) -> list[str]:
        return [row["slug"] for row in rows if row["state"] in states]

    running, failed, not_set_up = named(*_UP), named("failed"), named("not_set_up")
    if running:
        s.works.append(f"{_THESE_RUN}{', '.join(running)}")
    if failed:
        s.skipped.append((f"Starting {', '.join(failed)}, which failed",
                          f"open {_page(s)} to see why and to start it"))
    if not_set_up:
        s.skipped.append((f"Setting up {', '.join(not_set_up)}", _set_up_there(s)))
    if not (running or failed or not_set_up or named("starting")):
        s.skipped.append(("Starting your projects: none of them is running",
                          f"open {_page(s)} to start one"))
    for row in rows:
        if row["state"] not in ("missing", "not_set_up"):
            _tell_if_claude_cannot_use(s, row["slug"], Path(row["path"]))


def look_again(s: Setup, rows: list[dict]) -> None:
    """What works, and a start that was only slow, as they are at the end."""
    s.works[:] = [line for line in s.works if not line.startswith(WHAT_RUNS)]
    running = [row["slug"] for row in rows if row["state"] in _UP]
    if running:
        s.works.append(f"{_THESE_RUN}{', '.join(running)}")
    came_up = [_starting(s, slug) for slug in running]
    s.skipped[:] = [left for left in s.skipped if left not in came_up]


def _starting(s: Setup, slug: str) -> tuple[str, str]:
    return f"Starting Eyeball for {slug}", f"open {_page(s)} to see how it is and to start it"


def _set_up_there(s: Setup) -> str:
    return f"open {_page(s)} to set it up and start it"


def _tell_if_claude_cannot_use(s: Setup, slug: str, folder: Path) -> None:
    """For a project whose .mcp.json does not name Eyeball, such as one that
    setup had to leave alone: everything else about it looks fine."""
    try:
        found = json.loads((folder / ".mcp.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        found = None
    except (OSError, ValueError):
        s.skipped.append(_file_to_repair(slug, folder, ".mcp.json"))
        return
    servers = found.get("mcpServers") if isinstance(found, dict) else None
    if not (isinstance(servers, dict) and "eyeball" in servers):
        s.skipped.append((f"Eyeball in the file .mcp.json of {slug}",
                          f"run eyeball init in {folder}"))


def _file_to_repair(slug: str, folder: Path, name: str) -> tuple[str, str]:
    return (f"Eyeball in the file {name} of {slug}",
            f"repair that file, then run eyeball init in {folder}")


# -- which folder ------------------------------------------------------------


def _choose(s: Setup) -> tuple[Path, list[str]]:
    """A folder that can be added, with its links followed, and what to know
    about it. Nothing is changed here."""
    suggestion = _suggestion(s)
    s.person.say(
        "Now your first project. A project folder is the folder that holds the files of one "
        "thing you are making, such as an app or a website.\n"
        "Type where it is, for example ~/my-app, where ~ stands for your home folder. "
        "The Tab key completes the names of folders.\n"
        + ("Press Enter for the project you are in now. Nothing changes before you say yes."
           if suggestion else
           "If you have none yet, that is fine: press Enter, and add one whenever you like."))
    while True:
        typed = s.person.ask_folder("Which project folder do you want to start with?", suggestion)
        if not typed:
            s.skipped.append(_NO_PROJECT)
            raise GaveUp("No project was added. You can add one later, here or on the "
                         f"repo manager's page: {_page(s)}")
        try:
            folder, warnings = _checked(s, typed)
            _need_not_running(s, folder)
            return folder, warnings
        except ValidationError as why:
            s.person.say(f"This folder cannot be used: {why}.", "This folder cannot be used.")
        suggestion = ""  # else Enter would give the same one for ever
        s.person.say("Type another one, or press Enter to go on without a project.")


def _checked(s: Setup, typed: str) -> tuple[Path, list[str]]:
    """As the manager will check it, but before anything is changed."""
    path = Path(typed)
    with suppress(OSError):  # the current folder may be gone
        path = Path.cwd() / path
    folder, warnings = s.book.check_folder(path)
    try:
        str(folder).encode("utf-8")
    except UnicodeEncodeError:
        raise ValidationError("its name holds characters that are not valid text") from None
    return folder, warnings


def _need_not_running(s: Setup, folder: Path) -> None:
    """The manager would list such a folder but refuse to start it, and one that
    is listed can't be taken over from a service of the person's own."""
    # "-" is no slug; "" would match every server that recorded no folder.
    for entry in catalogue.find_entries(Repo("-", str(folder)), hostservers.live()):
        if not _is_the_managers(s, entry):
            raise ValidationError(
                "Eyeball already runs for it, and the repo manager did not start it. If you "
                "started it in a terminal, stop it there with Ctrl-C first. If it is a service "
                f"of your own, open {_page(s)} to move it to the repo manager")


def _is_the_managers(s: Setup, entry: hostservers.Entry) -> bool:
    """It can run on after its project was lost from the list."""
    if not entry.slug:
        return False
    try:
        return s.runner.pid(entry.slug) == entry.pid
    except RunnerError:
        return False


def _suggestion(s: Setup) -> str:
    """The git repository around the current folder, or "" where that is not
    likely to be the person's project."""
    try:
        root = gitctx.repo_root(Path.cwd())
        if root is None:
            return ""
        folder, _ = _checked(s, str(root))
    # The home folder is not valid here, and git's answer may not be text.
    except (OSError, UnicodeError, ValidationError):
        return ""
    own = Path(__file__).resolve()
    if own.is_relative_to(folder) or folder.is_relative_to(Path(sys.prefix).resolve()):
        return ""
    if any(folder.is_relative_to(place) for place in _temporary_folders()):
        return ""
    return str(folder)


def _temporary_folders() -> list[Path]:
    return [Path(place).resolve() for place in (tempfile.gettempdir(), "/tmp", "/var/tmp")]


# -- adding, setting up and starting it ----------------------------------------


def _agrees(s: Setup, folder: Path, is_set_up: bool, at_boot: bool) -> bool:
    """Whether to start it, after saying what that changes."""
    if not is_set_up:
        s.person.say(
            f"The project is {folder}\n"
            "This adds Eyeball to the project's .mcp.json, .claude folder and .gitignore. "
            "It also makes a folder .eyeball there, for your checks and their history.")
    if at_boot:
        s.person.say("Eyeball for this project will also start by itself with the computer, as the "
                     "repo manager does.")
    return s.person.yes("Start Eyeball for this project?" if is_set_up else
                        "Set up this project and start Eyeball for it?")


def _add(s: Setup, folder: Path, warnings: list[str], at_boot: bool) -> str:
    """Asks, adds the folder and sets it up; its name in the manager's list."""
    for warning in warnings:
        s.person.say(warning)
    is_set_up = catalogue.is_set_up(str(folder))
    if is_set_up:
        s.person.say(f"{folder} is already set up for Eyeball. If other programs use its ports, "
                     "it gets new ones.")
    if not _agrees(s, folder, is_set_up, at_boot):
        s.skipped.append(_NO_PROJECT)
        raise GaveUp(f"Nothing was changed in {folder}.")
    try:
        added = s.api.call("POST", "/api/repos", {"path": str(folder)})
    except ApiError as why:
        s.skipped.append(_NO_PROJECT)
        raise GaveUp(f"The project could not be added: {why.detail}") from why
    slug = added["slug"]
    for warning in added["warnings"]:
        if warning not in warnings:
            s.person.say(warning)
    _tell_ports(s, slug, added["ports_changed"])
    if is_set_up:
        _tell_if_claude_cannot_use(s, slug, folder)
    else:
        _set_up(s, slug, folder, at_boot)
    return slug


def _set_up(s: Setup, slug: str, folder: Path, at_boot: bool) -> None:
    try:
        done = s.api.call("POST", f"/api/repos/{slug}/setup")
    except ApiError as why:
        if catalogue.is_set_up(str(folder)):  # only its ports are left
            raise _not_started(
                s, slug, f"it was not started: {why.detail}", at_boot) from why
        s.skipped.append((f"Setting up {slug}", _set_up_there(s)))
        raise _left(s, slug, f"it could not be set up: {why.detail}", _set_up_there(s),
                    at_boot) from why
    left = {}  # by file: each of them can be named several times
    for action in done["actions"]:
        if found := _LEFT_ALONE.match(action):
            left[found[1]] = found[2]
        elif action.startswith(("SKIPPED", "replaced")):
            s.person.say(f"In {slug}: {action}")
    for name, reason in left.items():
        s.person.say(f"{folder / name} was left as it is, because {reason}. Until that is "
                     "repaired, Claude Code cannot fully work with Eyeball in this project.")
        s.skipped.append(_file_to_repair(slug, folder, name))
    _tell_ports(s, slug, done["ports_changed"])


def _tell_ports(s: Setup, slug: str, changed: dict | None) -> None:
    if changed is None:
        return
    old, new = (" and ".join(map(str, changed[key])) for key in ("old", "new"))
    why = f"The ports {old} of {slug} are taken" if old else f"The ports of {slug} cannot be used"
    s.person.say(f"{why}, so it now has {new}. Connect your phones to it again, and change "
                 "bookmarks and firewall rules that name the old ones.")


def _start(s: Setup, slug: str, at_boot: bool) -> None:
    """Returns once it runs. `at_boot`: the person agreed to have it start with
    the computer. One that is only slow gets that; one that failed would fail
    at every boot, so for that one it is said to be left."""
    def state_of(listed: dict) -> str | None:
        return row(listed).get("state")

    def row(listed: dict) -> dict:
        return next((row for row in listed["repos"] if row["slug"] == slug), {})

    s.person.say(f"Starting Eyeball for {slug}. This can take half a minute.")
    try:
        ran_before = state_of(s.api.call("GET", "/api/repos")) == "running"
        if not ran_before:
            s.api.call("POST", f"/api/repos/{slug}/start")
    except ApiError as why:
        raise _not_started(
            s, slug, f"it could not be started: {why.detail}", at_boot) from why
    # systemd starts a failed one again; without it nobody does.
    final = ("running",) if at_boot else ("running", "failed")
    listed = s.api.wait_for(lambda listed: state_of(listed) in final, _START_SECONDS)
    if listed is None:
        try:
            listed = s.api.call("GET", "/api/repos")
        except ApiError as why:
            raise _not_started(
                s, slug, f"nobody can tell whether it runs: {why.detail}", at_boot) from why
    if state_of(listed) == "starting":
        if at_boot:
            _start_with_the_computer(s, slug)
        raise _not_started(s, slug, "it is still starting", at_boot=False)
    if state_of(listed) != "running":
        log = "".join(f"\n    {line}" for line in row(listed).get("log", [])[-_LOG_LINES:])
        raise _not_started(
            s, slug, "it did not start" + (f". The end of its log:{log}" if log else ""), at_boot)
    if not ran_before:
        s.started_here.add(slug)
    s.works.append(f"{_ONE_RUNS}{slug}")
    s.person.say(f"Eyeball is running for {slug}. Open it from the repo manager's page: "
                 f"{_page(s)}")


def _not_started(s: Setup, slug: str, why: str, at_boot: bool) -> GaveUp:
    left = _starting(s, slug)
    s.skipped.append(left)
    return _left(s, slug, why, left[1], at_boot)


def _left(s: Setup, slug: str, why: str, how: str, at_boot: bool) -> GaveUp:
    text = f"{slug} is in the repo manager's list, but {why}\nTo go on, {how}."
    if at_boot:
        s.skipped.append(_boot_to_do(s, slug))
        text += "\nIt will not start with the computer yet. Choose at boot there once it runs."
    return GaveUp(text)


def _start_with_the_computer(s: Setup, slug: str) -> None:
    """Whether that is also before anybody logs in, the person has answered."""
    try:
        s.api.call("PUT", f"/api/repos/{slug}/boot", {"on": True, "linger": False})
    except ApiError as why:
        s.person.say(f"{slug} will not start with the computer: {why.detail}")
        s.skipped.append(_boot_to_do(s, slug))


def _boot_to_do(s: Setup, slug: str) -> tuple[str, str]:
    return f"Starting {slug} with the computer", f"open {_page(s)} and choose at boot"
