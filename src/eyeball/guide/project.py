"""The first project: one folder added to the repo manager, set up for Eyeball
and started, through the same routes as the manager's page."""

from __future__ import annotations

import os
import re
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

from .. import catalogue, gitctx, hostservers
from ..errors import ValidationError
from ..repobook import Repo
from .managerapi import ApiError
from .person import GaveUp
from .state import ADD_LATER, Setup

_START_SECONDS = 30.0
_LOG_LINES = 10
_UP = ("running", "running_elsewhere")
_NO_PROJECT = ("A first project", ADD_LATER)
# What `eyeball init` answers about a file it cannot read.
_LEFT_ALONE = re.compile(r"SKIPPED (.+?): (.+?)\. Left it untouched")


def run(s: Setup) -> None:
    try:
        listed = s.api.call("GET", "/api/repos")
    except ApiError as why:
        s.skipped.append(_NO_PROJECT)
        raise GaveUp(f"Your projects could not be looked up: {why.detail}") from why
    if listed["repos"]:
        _name_the_projects(s, listed["repos"])
        return
    if s.upgraded:
        s.skipped.append(_NO_PROJECT)
        return
    folder, warnings = _choose(s)
    slug = _add(s, folder, warnings, listed["machine"]["boot_supported"])
    _start(s, slug)
    if listed["machine"]["boot_supported"]:
        _start_with_the_computer(s, slug)


def _page(s: Setup) -> str:
    return f"http://127.0.0.1:{s.api.port}"


def _name_the_projects(s: Setup, rows: list[dict]) -> None:
    s.person.say("You already have projects in the repo manager. "
                 f"To add more, open its page: {_page(s)}")
    running = [row["slug"] for row in rows if row["state"] in _UP]
    if running:
        s.works.append(f"Running projects: {', '.join(running)}")
    elif not any(row["state"] == "starting" for row in rows):
        s.skipped.append(("Starting your projects: none of them is running",
                          f"open {_page(s)} to start one"))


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
            s.person.say(f"This folder cannot be used: {why}.")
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
    if catalogue.find_entries(Repo("-", str(folder)), hostservers.live()):
        raise ValidationError(
            "Eyeball already runs for it, and the repo manager did not start it. If you started "
            "it in a terminal, stop it there with Ctrl-C first. If it is a service of your own, "
            f"open {_page(s)} to move it to the repo manager")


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


def _add(s: Setup, folder: Path, warnings: list[str], at_boot: bool) -> str:
    """Asks, adds the folder and sets it up; its name in the manager's list."""
    for warning in warnings:
        s.person.say(warning)
    is_set_up = catalogue.is_set_up(str(folder))
    if is_set_up:
        s.person.say(f"{folder} is already set up for Eyeball. If other programs use its ports, "
                     "it gets new ones.")
    else:
        s.person.say(
            f"The project is {folder}\n"
            "This adds Eyeball to the project's .mcp.json, .claude folder and .gitignore. "
            "It also makes a folder .eyeball there, for your checks and their history.")
    if at_boot:
        s.person.say("Eyeball for this project will also start by itself with the computer, as the "
                     "repo manager does.")
    question = ("Start Eyeball for this project?" if is_set_up else
                "Set up this project and start Eyeball for it?")
    if not s.person.yes(question):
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
    if not is_set_up:
        _set_up(s, slug, folder)
    return slug


def _set_up(s: Setup, slug: str, folder: Path) -> None:
    try:
        done = s.api.call("POST", f"/api/repos/{slug}/setup")
    except ApiError as why:
        # Its page offers Set up only as long as nothing at all was written.
        how = (f"run eyeball init in {folder}, then start it on {_page(s)}"
               if catalogue.is_set_up(str(folder)) else f"open {_page(s)} and press Set up")
        s.skipped.append((f"Setting up {slug}", how))
        raise GaveUp(f"{slug} is in the repo manager's list, but it could not be set up: "
                     f"{why.detail}\nTo go on, {how}.") from why
    left = {}  # by file: each of them can be named several times
    for action in done["actions"]:
        if found := _LEFT_ALONE.match(action):
            left[found[1]] = found[2]
        elif action.startswith(("SKIPPED", "replaced")):
            s.person.say(f"In {slug}: {action}")
    for name, reason in left.items():
        s.person.say(f"{folder / name} was left as it is, because {reason}. Until that is "
                     "repaired, Claude Code cannot fully work with Eyeball in this project.")
        s.skipped.append((f"Eyeball in the file {name} of {slug}",
                          f"repair that file, then run eyeball init in {folder}"))
    _tell_ports(s, slug, done["ports_changed"])


def _tell_ports(s: Setup, slug: str, changed: dict | None) -> None:
    if changed is None:
        return
    old, new = (" and ".join(map(str, changed[key])) for key in ("old", "new"))
    why = f"The ports {old} of {slug} are taken" if old else f"The ports of {slug} cannot be used"
    s.person.say(f"{why}, so it now has {new}. Connect your phones to it again, and change "
                 "bookmarks and firewall rules that name the old ones.")


def _start(s: Setup, slug: str) -> None:
    s.person.say(f"Starting Eyeball for {slug}. This can take half a minute.")
    try:
        s.api.call("POST", f"/api/repos/{slug}/start")
    except ApiError as why:
        raise _not_started(s, slug, f"it could not be started: {why.detail}") from why

    def row(listed: dict) -> dict:
        return next((row for row in listed["repos"] if row["slug"] == slug), {})

    listed = s.api.wait_for(lambda listed: row(listed).get("state") == "running", _START_SECONDS)
    if listed is None:
        try:
            found = row(s.api.call("GET", "/api/repos"))
        except ApiError as why:
            raise _not_started(s, slug, f"nobody can tell whether it runs: {why.detail}") from why
        if found.get("state") == "starting":
            raise _not_started(s, slug, "it is still starting")
        if found.get("state") != "running":
            log = "".join(f"\n    {line}" for line in found.get("log", [])[-_LOG_LINES:])
            raise _not_started(
                s, slug, "it did not start" + (f". The end of its log:{log}" if log else ""))
    s.started_here.add(slug)
    s.works.append(f"Eyeball is running for {slug}")
    s.person.say(f"Eyeball is running for {slug}. Open it from the repo manager's page: "
                 f"{_page(s)}")


def _not_started(s: Setup, slug: str, why: str) -> GaveUp:
    how = f"open {_page(s)} to see how it is and to start it"
    s.skipped.append((f"Starting Eyeball for {slug}", how))
    return GaveUp(f"{slug} is in the repo manager's list, but {why}\nTo go on, {how}.")


def _start_with_the_computer(s: Setup, slug: str) -> None:
    try:
        s.api.call("PUT", f"/api/repos/{slug}/boot", {"on": True})
    except ApiError as why:
        s.person.say(f"{slug} will not start with the computer: {why.detail}")
        s.skipped.append((f"Starting {slug} with the computer",
                          f"open {_page(s)} and choose at boot"))
