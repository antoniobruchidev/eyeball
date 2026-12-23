"""Claude Code. It comes before the manager, which saves the PATH that the
projects start with: `claude` has to be on it."""

from __future__ import annotations

import json
import os
import shutil

from .person import GaveUp, find_program
from .state import ADD_LATER, Setup

_INSTALLER = "https://claude.ai/install.sh"
_MISSING = ("Claude Code", ADD_LATER)
_SIGNED_OUT = ("Signing in to Claude Code", "to do it, run eyeball setup")


def run(s: Setup) -> None:
    found = find_program("claude")
    if found is not None:
        _put_on_path(found)
        s.person.say("Claude Code is installed.")
        s.works.append("Claude Code is installed")
        if _signed_out(s, found):
            if s.upgraded:
                s.skipped.append(_SIGNED_OUT)
            elif s.person.yes("You are not signed in to Claude Code. Sign in now?"):
                _sign_in(s, found)
            else:
                s.skipped.append(_SIGNED_OUT)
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
    _sign_in(s, found)


def _signed_out(s: Setup, program: str) -> bool:
    """Only when Claude Code says so itself. Its exit code is no answer: a
    version without this command fails with the same one."""
    status = s.person.run([program, "auth", "status"], timeout=20, private=True)
    try:
        answer = json.loads(status.out)
    except ValueError:
        return False
    return isinstance(answer, dict) and answer.get("loggedIn") is False


def _sign_in(s: Setup, program: str) -> None:
    if s.person.attach([program, "auth", "login"]):
        s.person.say("Signing in to Claude Code did not finish. You can do it later.")
        s.skipped.append(_SIGNED_OUT)


def _put_on_path(program: str) -> None:
    """For this process and what it starts. The installer changes only the PATH
    of terminals opened later."""
    if shutil.which("claude") is None:
        folder, before = os.path.dirname(program), os.environ.get("PATH")
        os.environ["PATH"] = f"{folder}{os.pathsep}{before}" if before else folder
