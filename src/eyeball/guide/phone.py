"""The phone and other computers: let in over Tailscale, and only once a terminal
password protects this computer."""

from __future__ import annotations

import http.client
import json
import ssl
import time

from .. import cli, remoteauth, termlock
from .managerapi import ApiError
from .person import INTERRUPTED, GaveUp, find_program, has_screen
from .state import ADD_LATER, Setup

_INSTALLER = "https://tailscale.com/install.sh"
_ADDRESS_SECONDS = 5.0
_ANSWER_SECONDS = 6.0  # a server looks for the address every two
_POLL_SECONDS = 0.5
_LOGIN_PAGE_BYTES = 4096
_NOT_SET_UP = ("Using Eyeball from your phone or another computer", ADD_LATER)
TERMINAL_OFF = ("The terminal in your projects, to talk to Claude from the phone", ADD_LATER)
NOT_CONNECTED = ("Connecting Tailscale, which your other devices need",
                 "run sudo tailscale up")
_CLOSED = "Nothing was opened to other devices."


def done(s: Setup) -> bool:
    """Whether the machine's saved settings let other devices in and a terminal
    password is set. It does not say that Tailscale is connected right now."""
    try:
        settings = s.api.call("GET", "/api/settings")
    except ApiError:
        return False
    return is_open(settings) and settings["terminal_password"]


def run(s: Setup) -> None:
    try:
        settings = s.api.call("GET", "/api/settings")
        if not is_open(settings):
            if not s.upgraded:
                _set_up(s, settings)
        elif settings["terminal_password"] or not s.upgraded:
            if not settings["terminal_password"]:
                _add_a_password(s)
            _tell_how_it_is(s, settings)
    except ApiError as why:
        s.skipped.append(_NOT_SET_UP)
        raise GaveUp(f"The settings could not be read or saved: {why.detail}") from why


def answers_on_tailscale(address: str, port: int, secure: bool) -> bool:
    """Whether Eyeball answers on this computer's Tailscale address, where it is
    served as soon as it can be. It is known by its login page, as another
    program may have the port there: a connection alone proves nothing, and no
    token is sent to find out."""
    deadline = time.monotonic() + _ANSWER_SECONDS
    while True:
        if _has_the_login_page(address, port, secure):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(_POLL_SECONDS)


def _has_the_login_page(address: str, port: int, secure: bool) -> bool:
    if secure:  # the certificate is for a name, and only the page counts here
        connection = http.client.HTTPSConnection(
            address, port, timeout=_POLL_SECONDS * 4,
            context=ssl._create_unverified_context())
    else:
        connection = http.client.HTTPConnection(address, port, timeout=_POLL_SECONDS * 4)
    try:
        connection.request("GET", remoteauth.LOGIN_PATH)
        return remoteauth.LOGIN_TITLE in connection.getresponse().read(_LOGIN_PAGE_BYTES)
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def is_open(settings: dict) -> bool:
    return not cli.is_loopback(settings["network"]["host"])


OPEN = "Eyeball is open to your other devices"


def open_line(host: str) -> str:
    """For what works, once the running manager listens there."""
    return f"{OPEN}{_over(host)}"


def bad_address(s: Setup) -> tuple[str, str]:
    return ("Reaching Eyeball from other devices",
            f"open {_page(s)} and correct the address in Settings")


def _page(s: Setup) -> str:
    return f"http://127.0.0.1:{s.api.port}"


# -- settings that are there already -------------------------------------------


def _add_a_password(s: Setup) -> None:
    s.person.say("Your settings let other devices open Eyeball, but no terminal password is set.")
    try:
        _choose_password(s, "Without a terminal password other devices cannot "
                            f"{cli._PASSWORD_COVERS}. A device that was let in can do the rest.")
    except GaveUp:
        s.skipped.append(("A terminal password for your other devices", ADD_LATER))
        raise


def _tell_how_it_is(s: Setup, settings: dict) -> None:
    """For settings that let other devices in: where they listen stays as it is."""
    host = settings["network"]["host"]
    listed = s.api.call("GET", "/api/repos")
    machine = listed["machine"]
    if not s.upgraded:
        # Such as after a setup that was interrupted once these were saved.
        s.restart_repos.update(row["slug"] for row in listed["repos"] if row["restart_needed"])
        if not settings["terminal"]:
            if _offer_terminal(s, listed["repos"]):
                s.person.say(
                    "The terminal works in your running projects once they have restarted."
                    if s.restart_repos else
                    "The terminal is on for the projects you start from now on.")
            _tell_the_phones_part(s, host)
        _name_projects_only_here(s, listed["repos"])
    problem = machine["network_error"]
    # Where it could not listen as saved, it listens elsewhere; a restart helps
    # only once the settings have changed.
    if machine["restart_needed"] or (not problem and machine["network_host"] != host):
        s.restart_manager = True
        _tell_reach(s, host, machine["tailscale"], after_restart=True)
    elif problem:
        s.person.say(problem)
        s.skipped.append(bad_address(s))
    else:
        _tell_reach(s, host, machine["tailscale"], after_restart=False,
                    secure=bool(settings["network"]["tls_cert"]))


def _tell_reach(s: Setup, host: str, address: str | None, after_restart: bool,
                secure: bool = False) -> None:
    """`address`: this computer's on Tailscale, None while it has none. Only what
    the running manager does already goes under what works."""
    if after_restart:
        s.person.say(f"Eyeball opens to your other devices{_over(host)}, once the repo manager "
                     "and your projects have restarted.")
    if host == cli.TAILSCALE and address is None:
        s.person.say("This computer has no Tailscale address now. Your other devices can reach it "
                     "once Tailscale is connected.")
        if not s.upgraded:
            s.skipped.append(NOT_CONNECTED)
    elif not after_restart and (
            host != cli.TAILSCALE or answers_on_tailscale(address, s.api.port, secure)):
        # Where it does not answer, the end of setup looks again and says so.
        s.person.say(f"{open_line(host)}.")
        s.works.append(open_line(host))


def _over(host: str) -> str:
    return ", over Tailscale only" if host == cli.TAILSCALE else ""


def _name_projects_only_here(s: Setup, rows: list[dict]) -> None:
    """Those with an address of their own do not follow the machine's."""
    here = []
    for row in rows:
        if row["custom_address"]:
            try:
                own = s.api.call("GET", f"/api/repos/{row['slug']}/settings")["network"]
            except ApiError:
                continue  # no reason to end a step that is done
            if own is not None and cli.is_loopback(own["host"]):
                here.append(row["slug"])
    if here:
        have, its = ("has", "its") if len(here) == 1 else ("have", "their")
        s.person.say(f"{', '.join(here)} {have} an address setting for this computer only, so the "
                     f"phone will not reach {'it' if len(here) == 1 else 'them'} until you change "
                     f"that in {its} settings: {_page(s)}")


# -- setting it up -------------------------------------------------------------


def _set_up(s: Setup, settings: dict) -> None:
    try:
        names, rows = _let_them_in(s, settings)
    except GaveUp:
        s.skipped.append(_NOT_SET_UP)
        raise
    if not settings["terminal"]:
        _offer_terminal(s, rows)
    _tell_the_phones_part(s, cli.TAILSCALE)
    _name_projects_only_here(s, rows)
    listed = s.api.wait_for(lambda listed: listed["machine"]["tailscale"], _ADDRESS_SECONDS)
    address = listed and listed["machine"]["tailscale"]
    if names:  # on the terminal only, as they name the person's computers
        s.person.show(f"Tailscale gives this computer no name. These older names are kept: "
                      f"{', '.join(names)}. If a link with one of them does not open, put the "
                      f"address {address or 'that tailscale ip prints'} in its place.")
    _tell_reach(s, cli.TAILSCALE, address, after_restart=True)


def _let_them_in(s: Setup, settings: dict) -> tuple[list[str], list[dict]]:
    """Up to the saved setting. Gives the older allowed names, if there is no
    name on Tailscale to go before them, and the projects."""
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
    older = [other for other in settings["network"]["allowed_hosts"] if other != name]
    rows = _open_over_tailscale(s, [name, *older] if name else older)
    return [] if name else older, rows


def _tell_the_phones_part(s: Setup, host: str) -> None:
    app = ("On a phone, get the Eyeball app. For Android it is on the Eyeball page at "
           "antoniobruchi.dev; for an iPhone, ask Antonio for a TestFlight invite, at "
           "antoniobruchi.dev. Another computer needs only its browser.")
    if host != cli.TAILSCALE:
        s.person.say(app)
        return
    s.person.say(
        "Now the other device:\n"
        "1. Install Tailscale on it and sign in to the same account. Leave it on, at home too: "
        "that is how the device reaches Eyeball.\n"
        f"2. {app}")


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
        code = s.person.sudo("This connects this computer to your private network.",
                             ["tailscale", "up"], can_skip=True)
        if code == INTERRUPTED:
            raise GaveUp("Connecting Tailscale was skipped.")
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
    s.person.say("Choose a terminal password. Other devices need it before they can "
                 f"{cli._PASSWORD_COVERS}. The terminal can run any command on this computer. "
                 "This computer never asks for the password. It takes at least "
                 f"{termlock.MIN_LENGTH} characters, and is not shown while you type. "
                 "Press Enter to go on without one.")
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


def _open_over_tailscale(s: Setup, names: list[str]) -> list[dict]:
    rows = s.api.call("GET", "/api/repos")["repos"]  # first: nothing is saved if it fails
    save(s, {"network": {
        "host": cli.TAILSCALE, "allowed_hosts": names, "tls_cert": None, "tls_key": None}})
    s.restart_manager = True
    s.restart_repos |= running(rows)
    return rows


def save(s: Setup, changes: dict) -> None:
    try:
        s.api.call("PUT", "/api/settings", changes)
    except ApiError as why:
        if why.status:
            raise
        # Only the answer may be lost: what is saved now decides.
        now = s.api.call("GET", "/api/settings")
        if any(now[key] != value for key, value in changes.items()):
            raise


def running(rows: list[dict]) -> set[str]:
    """The projects that need a restart to follow changed settings: they read
    them when they start, and one that is starting may have done so."""
    return {row["slug"] for row in rows if row["state"] in ("running", "starting")}


def _offer_terminal(s: Setup, rows: list[dict]) -> bool:
    """Whether it was turned on."""
    if not s.person.yes("Turn on the terminal in your projects? It is how you talk to Claude from "
                        "the phone, and it runs commands on this computer."):
        s.skipped.append(TERMINAL_OFF)
        return False
    try:
        save(s, {"terminal": True})
    except ApiError as why:
        s.person.say(f"The terminal could not be turned on: {why.detail}")
        s.skipped.append(TERMINAL_OFF)
        return False
    s.restart_repos |= running(rows)
    return True
