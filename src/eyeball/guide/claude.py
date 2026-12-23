"""Claude Code. It comes before the manager, which saves the PATH that the
projects start with: `claude` has to be on it."""

from __future__ import annotations

import os
import shutil

from .person import GaveUp, find_program
from .state import ADD_LATER, Setup

_INSTALLER = "https://claude.ai/install.sh"
_MISSING = ("Claude Code", ADD_LATER)


def run(s: Setup) -> None:
    found = find_program("claude")
    if found is not None:
        _put_on_path(found)
        s.person.say("Claude Code is installed.")
        s.works.append("Claude Code is installed")
        return
    if s.upgraded:
        s.skipped.append(_MISSING)
        return
    s.person.say("Claude Code is not on this computer. It is the assistant that Eyeball is "
                 "made to work with; without it you still get the dashboard.")
    try:
        s.person.official_installer("Claude Code", _INSTALLER, "bash", calls_sudo=False)
        found = find_program("claude")
        if found is None:
            raise GaveUp("The installer of Claude Code ended, but the program cannot be found.")
    except GaveUp:
        s.skipped.append(_MISSING)
        raise
    _put_on_path(found)
    s.works.append("Claude Code is installed")
    s.person.say("Claude Code is installed. Now sign in to it.")
    if s.person.attach([found, "auth", "login"]):
        s.person.say("Signing in to Claude Code did not finish. You can do it later.")
        s.skipped.append(("Signing in to Claude Code", "to do it, run claude auth login"))


def _put_on_path(program: str) -> None:
    """For this process and what it starts. The installer changes only the PATH
    of terminals opened later."""
    if shutil.which("claude") is None:
        folder, before = os.path.dirname(program), os.environ.get("PATH")
        os.environ["PATH"] = f"{folder}{os.pathsep}{before}" if before else folder
