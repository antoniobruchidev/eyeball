"""The phone and other computers: let in over Tailscale, and only once a terminal
password protects this computer."""

from __future__ import annotations

import json

from .. import cli, termlock
from .managerapi import ApiError
from .person import GaveUp, find_program, has_screen
from .state import ADD_LATER, Setup

_INSTALLER = "https://tailscale.com/install.sh"
_ADDRESS_SECONDS = 5.0
_NOT_SET_UP = ("Using Eyeball from your phone or another computer", ADD_LATER)
_CLOSED = "Nothing was opened to other devices."


def done(s: Setup) -> bool:
    """Whether the machine's saved settings let other devices in and a terminal
    password is set. It does not say that Tailscale is connected right now."""
    try:
        settings = s.api.call("GET", "/api/settings")
    except ApiError:
        return False
    return _is_open(settings) and settings["terminal_password"]


def run(s: Setup) -> None:
    try:
        settings = s.api.call("GET", "/api/settings")
        if _is_open(settings):
            if not settings["terminal_password"]:
                if s.upgraded:
                    return
                s.person.say("Other devices can open Eyeball already, but no terminal password "
                             "is set.")
                _choose_password(s, "Without a terminal password other devices can only look: "
                                    "they cannot use the terminal or let a new device in.")
            _tell_how_it_is(s, settings)
        elif not s.upgraded:
            _set_up(s, settings)
    except ApiError as why:
        s.skipped.append(_NOT_SET_UP)
        raise GaveUp(f"The settings could not be read or saved: {why.detail}") from why
    except GaveUp:
        s.skipped.append(_NOT_SET_UP)
        raise


def _is_open(settings: dict) -> bool:
    return not cli.is_loopback(settings["network"]["host"])


def _page(s: Setup) -> str:
    return f"http://127.0.0.1:{s.api.port}"


# -- settings that are there already -------------------------------------------


def _tell_how_it_is(s: Setup, settings: dict) -> None:
    """For settings that let other devices in: they stay as they are."""
    listed = s.api.call("GET", "/api/repos")
    problem = listed["machine"]["network_error"]
    if problem:
        s.person.say(problem)
        s.skipped.append(("Reaching Eyeball from other devices",
                          f"open {_page(s)} and correct the address in Settings"))
    else:
        _tell_reach(s, settings["network"]["host"], settings["tailscale"])
    if s.upgraded:
        return
    # Such as after a setup that was interrupted once these were saved.
    if listed["machine"]["restart_needed"]:
        s.restart_manager = True
    s.restart_repos.update(row["slug"] for row in listed["repos"] if row["restart_needed"])
    if not settings["terminal"]:
        s.skipped.append(_terminal_to_do(s))


def _tell_reach(s: Setup, host: str, address: str | None) -> None:
    """`address`: this computer's on Tailscale, None while it has none."""
    if host != cli.TAILSCALE:
        s.person.say("Eyeball is open to your other devices.")
        s.works.append("Eyeball is open to your other devices")
    elif address is not None:
        s.person.say("Eyeball is open to your other devices, over Tailscale only.")
        s.works.append("Eyeball is open to your other devices, over Tailscale only")
    else:
        s.person.say("Eyeball is open to your other devices over Tailscale only, and this computer "
                     "has no address there now. They can reach it once Tailscale is connected.")
        if not s.upgraded:
            s.skipped.append(("Connecting Tailscale, which your other devices need",
                              "run sudo tailscale up"))


# -- setting it up -------------------------------------------------------------


def _set_up(s: Setup, settings: dict) -> None:
    question = "Will you use Eyeball from your phone or another computer?"
    if not has_screen():
        question += " This computer has no screen, so that is how you would open the page."
    if not s.person.yes(question):
        raise GaveUp(_CLOSED)
    try:
        name = _connect_tailscale(s)
    except GaveUp as why:
        raise GaveUp(f"{why}\n{_CLOSED} They need Tailscale to reach Eyeball.") from why
    if settings["terminal_password"]:
        s.person.say("The terminal password you have is kept.")
    else:
        _choose_password(
            s, f"Without a terminal password other devices are not let in. {_CLOSED}")
    _open_over_tailscale(s, settings["network"], name)
    if not settings["terminal"]:
        _offer_terminal(s)
    s.person.say(
        "Now the other device:\n"
        "1. Install Tailscale on it and sign in to the same account. Leave it on, at home too: "
        "that is how the device reaches Eyeball.\n"
        "2. On a phone, get the Eyeball app. For Android it is on the Eyeball page at "
        "antoniobruchi.dev; for an iPhone, ask Antonio for a TestFlight invite, at "
        "antoniobruchi.dev. Another computer needs only its browser.")
    listed = s.api.wait_for(lambda listed: listed["machine"]["tailscale"], _ADDRESS_SECONDS)
    _tell_reach(s, cli.TAILSCALE, listed and listed["machine"]["tailscale"])
    s.person.say("This takes effect when the repo manager and your projects restart.")


def _connect_tailscale(s: Setup) -> str:
    """This computer's name on Tailscale, "" if it has none that works."""
    program = find_program("tailscale")
    if program is None:
        s.person.say("Your devices reach Eyeball through Tailscale, a private and encrypted "
                     "network of your own devices. Eyeball is not put on the internet or opened to "
                     "the Wi-Fi. Tailscale is not on this computer, and needs a free account.")
        s.person.official_installer("Tailscale", _INSTALLER, "sh", calls_sudo=True)
        program = find_program("tailscale")
        if program is None:
            raise GaveUp("The installer of Tailscale ended, but the program cannot be found.")
    connected, name = _status(s, program)
    if not connected:
        s.person.say("Tailscale has to connect this computer. If it wants you to sign in, a link "
                     "appears, which you can open on any device.")
        s.person.sudo("This connects this computer to your private network.", ["tailscale", "up"])
        connected, name = _status(s, program)  # its exit code alone proves little
        if not connected:
            raise GaveUp("Tailscale is not connected.")
    s.person.say("Tailscale is connected.")
    return name


def _status(s: Setup, program: str) -> tuple[bool, str]:
    """Whether Tailscale is connected, and this computer's name there. The
    answer names the person's devices, so it is kept out of the log."""
    result = s.person.run([program, "status", "--json"], timeout=20, private=True)
    try:
        found = json.loads(result.out)
    except ValueError:
        found = None  # such as when its service is stopped
    if not isinstance(found, dict):
        return False, ""
    own, network = found.get("Self"), found.get("CurrentTailnet")
    name = own.get("DNSName") if isinstance(own, dict) else None
    # Without MagicDNS there can be a name that no other device finds.
    if isinstance(network, dict) and network.get("MagicDNSEnabled") is False:
        name = None
    return (found.get("BackendState") == "Running",
            name.rstrip(".") if isinstance(name, str) else "")


def _choose_password(s: Setup, without: str) -> None:
    """`without` is what giving up means here."""
    s.person.say("Choose a terminal password. Other devices need it to use the terminal, which "
                 "can run any command on this computer, and to let a new device in. This computer "
                 f"never asks for it. It takes at least {termlock.MIN_LENGTH} characters, and is "
                 "not shown while you type. Press Enter to go on without one.")
    file = termlock.TerminalLock.default("").password
    while True:
        first = s.person.ask_secret("New terminal password:")
        if not first:
            raise GaveUp(without)
        try:
            file.set_typed(first, lambda: s.person.ask_secret("Repeat it:"))
            break
        except termlock.NotAccepted as why:
            s.person.say(f"This was not saved: {why}.\n"
                         "Try again, or press Enter to go on without a password.")
        except OSError as error:
            raise GaveUp(f"The password could not be saved: {error.strerror}. {without}") from error
    s.person.say("The terminal password is set.")


def _open_over_tailscale(s: Setup, before: dict, name: str) -> None:
    names = [name] if name else []
    names += [other for other in before["allowed_hosts"] if other != name]
    repos = s.api.call("GET", "/api/repos")["repos"]  # first: nothing is saved if it fails
    s.api.call("PUT", "/api/settings", {"network": {
        "host": cli.TAILSCALE, "allowed_hosts": names, "tls_cert": None, "tls_key": None}})
    # They read it when they start, and one that is starting may have done so.
    s.restart_manager = True
    s.restart_repos.update(
        row["slug"] for row in repos if row["state"] in ("running", "starting"))


def _offer_terminal(s: Setup) -> None:
    if not s.person.yes("Turn on the terminal in your projects? It is how you talk to Claude from "
                        "the phone, and it runs commands on this computer."):
        s.skipped.append(_terminal_to_do(s))
        return
    try:
        s.api.call("PUT", "/api/settings", {"terminal": True})
    except ApiError as why:
        s.person.say(f"The terminal could not be turned on: {why.detail}")
        s.skipped.append(_terminal_to_do(s))


def _terminal_to_do(s: Setup) -> tuple[str, str]:
    return ("The terminal in your projects, to talk to Claude from the phone",
            f"open {_page(s)} and turn on Terminal in Settings")
