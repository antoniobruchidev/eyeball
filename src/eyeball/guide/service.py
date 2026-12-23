"""The repo manager: installed, answering, and started with the computer."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable

from .. import adoption, cli, hostservers, manager
from ..repobook import Network
from ..runner import RunnerError, read_service_env, write_service_env
from .managerapi import ManagerApi
from .person import GaveUp, Stop
from .state import ADD_LATER, GO_ON, Setup

_ANSWER_SECONDS = 60.0
ANSWERS_ON = "The repo manager answers on "
_AT_BOOT = "Starting with the computer, before anybody logs in"


def run(s: Setup) -> None:
    s.person.say("Starting the repo manager, the page where you add, start and open your "
                 "projects.")
    before = hostservers.manager()
    try:
        installed = manager.bring_up()
        _let_projects_find_claude(s)
    except (manager.Refused, RunnerError) as why:
        if isinstance(why, manager.DidNotStart):
            show_the_way_back(s)
        raise Stop(f"The repo manager could not be set up: {why}\n{GO_ON}") from why
    api = ManagerApi(installed.port)
    if not answers(s, api, installed.settings.network, _ANSWER_SECONDS):
        show_the_way_back(s)
        raise Stop(
            f"The repo manager does not answer yet. To see why, run: {installed.log}\n{GO_ON}")
    s.api, s.manager_log = api, installed.log
    address = api.page
    s.person.say(f"{ANSWERS_ON}{address}")
    s.works.append(f"{ANSWERS_ON}{address}")
    running = hostservers.manager()
    if (running is not None and running.version != cli.eyeball_version()) or (
            s.upgraded and _is_from_before(before, running)):
        s.restart_manager = True
    _start_with_the_computer(s)
    _name_their_own_services(s)


def _is_from_before(before: hostservers.Entry | None, now: hostservers.Entry | None) -> bool:
    """Installing starts a manager, but leaves one that runs already as it is.
    After an upgrade that one runs files that are gone, and its version may not
    tell: a release can replace a folder with the same number."""
    if now is None:
        return True  # not on record, so nobody can tell
    return before is not None and (
        (before.pid, before.signature) == (now.pid, now.signature))


def answers(s: Setup, api: ManagerApi, network: Network, seconds: float,
            is_it: Callable[[dict], bool] = lambda _: True) -> bool:
    """Whether the manager answers in time. `is_it` tells the one that is
    waited for from the one before a restart."""
    if api.wait_for(is_it, seconds) is not None:
        return True
    if not cli.needs_tailnet(network.host, bool(network.tls_cert)):
        return False
    s.person.say("The repo manager may still be waiting for Tailscale, which its address "
                 "settings need. That can take 3 minutes.")
    return api.wait_for(is_it, cli.TAILNET_WAIT) is not None


def show_the_way_back(s: Setup) -> None:
    """After an upgrade whose manager does not work."""
    if s.upgraded and s.previous:
        released = "/releases/download/" in s.previous  # each of those has a manager
        commands = [] if released else s.runner.stop_by_hand()
        if commands:
            s.person.say("If the version you had before has no repo manager, as 0.1.0 has none, "
                         "first stop the new services. They would fail with it, and be started "
                         "again and again:")
            s.person.say("\n".join(f"    {command}" for command in commands))
        s.person.say("To go back to the version you had before, run:")
        s.person.show(f"    {s.previous}")  # an address in it may hold a password
        if not released:
            s.person.say("This installs what that folder or address holds now, which may have "
                         "changed since.")
        if commands:
            s.person.say("If the repo manager took over a service of your own, turn that one on "
                         "again after that, with its own name in place of my-app:\n"
                         "    systemctl --user enable --now eyeball@my-app.service")


def _let_projects_find_claude(s: Setup) -> None:
    """A PATH saved earlier may be from before Claude Code was installed. Its
    folder goes last: other programs in it must not win over the ones that the
    person may have chosen in Settings."""
    found, saved = shutil.which("claude"), read_service_env().get("PATH")
    if found is None or not saved or shutil.which("claude", path=saved):
        return
    write_service_env(f"{saved}{os.pathsep}{os.path.dirname(found)}")
    s.person.say("Your projects can now find Claude Code. Those that run already need a "
                 "restart for that.")


def _start_with_the_computer(s: Setup) -> None:
    problem = s.runner.boot_problem()
    if problem is not None:
        why, command = problem
        if command is None:
            s.skipped.append((f"{_AT_BOOT}: {why}",
                              "after each restart of the computer, run eyeball manager install"))
            return
        if s.upgraded or not _allow_it(s, command):
            s.skipped.append((_AT_BOOT, ADD_LATER))
            return
    s.works.append("Eyeball starts with the computer, before anybody logs in")


def _allow_it(s: Setup, command: list[str]) -> bool:
    try:
        s.person.sudo(
            "This lets Eyeball start with the computer, before anybody logs in.", command)
    except GaveUp as why:
        s.person.say(str(why))
        return False
    if s.runner.boot_problem() is not None:  # its exit code alone proves little
        s.person.say("That did not work, so Eyeball starts once you log in.")
        return False
    return True


def _name_their_own_services(s: Setup) -> None:
    try:
        count = len(adoption.find_units(subprocess.run))
    except RunnerError:
        return  # the manager's page looks for them too, and says what is wrong
    if count:
        services, them = ("service", "it") if count == 1 else ("services", "them")
        s.person.say(f"You already run {count} Eyeball {services} of your own. "
                     f"The manager's page offers to move {them}.")
