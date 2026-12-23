"""The guided setup from start to end: `eyeball setup`."""

from __future__ import annotations

import os
import sys

from .. import runner
from ..repobook import RepoBook
from ..runner import RunnerError
from ..termlock import config_dir
from . import claude, phone, project, service, voice
from .person import GaveUp, Person, Stop
from .state import GO_ON, Setup

STEPS = [claude, service, project, phone, voice]  # in this order


def main(upgraded: bool, previous: str | None) -> int:
    if os.geteuid() == 0:
        return _refuse("Run eyeball setup as yourself, not as root or with sudo: "
                       "Eyeball belongs to one person's account.")
    if sys.stdin is None or not sys.stdin.isatty():
        return _refuse("eyeball setup asks questions, so it needs a terminal. "
                       "Open one and run: eyeball setup")
    person = Person(config_dir() / "setup.log", sys.stdin, sys.stdout)
    try:
        return _walk(person, upgraded, previous)
    except Stop as why:
        person.say(str(why))
        return 1
    except KeyboardInterrupt:
        person.show("")  # after the ^C
        person.say(GO_ON)
        return 130


def _refuse(why: str) -> int:
    print(why, file=sys.stderr)
    return 1


def _walk(person: Person, upgraded: bool, previous: str | None) -> int:
    try:
        found = runner.detect()
    except RunnerError as why:
        raise Stop(f"{why}\n{GO_ON}") from why
    s = Setup(
        person, found, RepoBook(), upgraded=upgraded, previous=previous,
        in_eyeball_terminal=bool(os.environ.get("EYEBALL_TERMINAL_SESSION")))
    for step in STEPS:
        person.show("")
        try:
            step.run(s)
        except GaveUp as why:
            person.say(str(why))
    _sum_up(s)
    return 0


def _sum_up(s: Setup) -> None:
    for title, lines in (
        ("What works:", s.works),
        ("What was left out:", [f"{what} ({how})" for what, how in s.skipped]),
    ):
        if lines:
            s.person.show("")
            s.person.say("\n".join([title, *(f"  {line}" for line in lines)]))
