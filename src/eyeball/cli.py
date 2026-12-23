from __future__ import annotations

import argparse
import ipaddress
import json
import os
import socket
import struct
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from . import config, digest as digest_mod, hostservers, store
from .errors import ValidationError

if TYPE_CHECKING:
    from .machine import Machine
    from .repobook import Book, Repo, RepoBook


_RAW = argparse.RawDescriptionHelpFormatter

_TOP_DESCRIPTION = """\
Eyeball is a review queue for the things an AI agent changed but cannot
see. Agents file checks through the MCP server; you clear them in the
dashboard, a browser page served by `eyeball serve`.

Every command and its options are listed below. `eyeball <command>
--help` adds that command's full description and examples."""

_TOP_EPILOG = """\
typical use:
  eyeball init                                 once per repository
  eyeball serve                                local dashboard on http://127.0.0.1:7317
  eyeball serve --host tailscale --tester      share with a tester over Tailscale"""

_SERVE_DESCRIPTION = """\
Run the dashboard (default port 7317) and the preview server (the port
after it) for the repository containing the current directory.

Ports come from "port" and "preview_port" in .eyeball/config.json. Give
each repository its own pair so dashboards never collide. If the
configured pair is busy, serve moves to a spare pair (57317/57318,
57327/57328, ...) and says so; it never moves when the ports were given
with --port / --preview-port, or when --tester or --probe is on, because
then someone else depends on that exact port.

On loopback (the default --host) no login is needed. Any other --host
turns on a token: serve prints a "remote login" URL when it runs in a
terminal, and only requests carrying it are let in. Requests from this
machine are always the owner.

The dashboard answers only to localhost, the --host name and IP
addresses (a guard against DNS rebinding). Reaching it by any other name,
such as a tunnel or MagicDNS name, needs --allowed-host <name>."""

_SERVE_EPILOG = """\
examples:
  eyeball serve
      local only, opens the dashboard window
  eyeball serve --host tailscale
      reachable over Tailscale and on this computer, and nowhere else;
      prints the owner login URL
  eyeball serve --host tailscale --tester --probe
      also prints tester and probe login URLs to hand out
  eyeball serve --host tailscale --allowed-host my-box.example.ts.net
      also reachable by that name (such as its MagicDNS name)
  eyeball serve --host tailscale --terminal
      adds a shell window; restrict the port with a tailnet ACL
  eyeball serve --host 0.0.0.0
      reachable from every network this computer is on, for example over
      WireGuard, but also from the same Wi-Fi

the owner token lives in ~/.config/eyeball/remote_token (or under
$XDG_CONFIG_HOME) and is shared by every repository; rotate it from the
Devices panel. tester_token and probe_token stay in this repository's
.eyeball/ (all mode 0600)."""

_MCP_DESCRIPTION = """\
Run the MCP server on stdin/stdout. You do not normally start this by
hand: `eyeball init` registers it in .mcp.json, and Claude Code launches
it so agents can file, list, reopen and archive checks."""

_HANDOFF_RUN_DESCRIPTION = """\
Internal. Started in a dashboard terminal tab for a command Claude handed
over: shows the command, waits for Enter, then replaces itself with it."""

# Commands left out of the help overview (see build_parser).
_INTERNAL_COMMANDS = frozenset({"handoff-run"})

_DIGEST_DESCRIPTION = """\
Print the failed checks, then the pending ones, for this repository.
Prints nothing outside an eyeball repository, and always exits 0, so a
broken tracker never breaks a session start. `eyeball init` installs it
as a Claude Code SessionStart hook."""

_INIT_DESCRIPTION = """\
Set up eyeball in the current directory, which should be the repository
root. Creates .eyeball/ (config and database), installs the agent skill,
registers the MCP server in .mcp.json, adds the SessionStart digest hook
and updates .gitignore. Safe to run again: existing files are merged,
not replaced."""

_MANAGER_DESCRIPTION = """\
Run the repo manager on http://127.0.0.1:7307: one page for this machine
that adds repositories, sets them up, starts and stops them, and opens
their dashboards. The port is fixed; it fails if the port is taken.

It listens on this computer only until its Settings say otherwise. If the
saved address settings cannot be used, it goes back to the last ones that
worked, or to this computer only, and says so on the page."""

_SETUP_DESCRIPTION = """\
Set up Eyeball on this computer, one question at a time: Claude Code, the
repo manager, a first project, your phone, then talking to Claude by voice.
At the end it opens the manager's page and says what works.
Pressing Enter is always the safe answer. Safe to run again: it leaves what is
set up and asks about what is not."""

_UNINSTALL_DESCRIPTION = """\
Remove Eyeball from this computer and from the projects in the repo manager.
It lists what it will do and asks before it changes anything. Your checks,
their history and your settings stay, unless you type delete when it asks.
Safe to run again: it finishes one that was interrupted."""


# What a remote device needs the terminal password for (see access.py).
_PASSWORD_COVERS = (
    "use the terminal, approve devices, connect a phone, rotate tokens, "
    "control services or open environment files"
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eyeball",
        description=_TOP_DESCRIPTION,
        formatter_class=_RAW,
    )
    sub = parser.add_subparsers(
        dest="command", required=True, metavar="<command>",
        title="commands",
    )

    serve = sub.add_parser(
        "serve",
        help="run the dashboard and preview servers for this repository",
        description=_SERVE_DESCRIPTION,
        epilog=_SERVE_EPILOG,
        formatter_class=_RAW,
    )
    serve.add_argument(
        "--port", type=int, default=None,
        help=(
            "dashboard port (default: \"port\" in .eyeball/config.json, "
            "7317); fails rather than moving if busy"
        ),
    )
    serve.add_argument(
        "--preview-port", type=int, default=None, metavar="PORT",
        help=(
            "preview server port (default: \"preview_port\" in "
            ".eyeball/config.json, 7318); fails rather than moving if busy"
        ),
    )
    serve.add_argument(
        "--host", default="127.0.0.1",
        help=(
            "address to bind (default: 127.0.0.1, this machine only). "
            "Use `tailscale` to reach it over Tailscale and on this machine "
            "only, also when Tailscale connects later, or 0.0.0.0 for every "
            "network; both turn on the login token. With `tailscale`, a "
            "Tailscale network interface that was renamed is not served"
        ),
    )
    serve.add_argument(
        "--no-window", action="store_true",
        help="do not open the owned browser window",
    )
    serve.add_argument(
        "--terminal",
        action="store_true",
        help=(
            "expose a shell in a dashboard terminal window (off by "
            "default; owner only)"
        ),
    )
    serve.add_argument(
        "--voice",
        action="store_true",
        help=(
            "add a record button to the terminal window: speech is "
            "transcribed by the local transcribe service (set up with "
            "`eyeball voice-setup`) and typed into the session (needs "
            "--terminal; owner only)"
        ),
    )
    serve.add_argument(
        "--allowed-host",
        action="append",
        default=None,
        metavar="NAME",
        help=(
            "extra Host name the dashboard accepts, alongside "
            "loopback, the --host bind, and IP literals (repeatable, "
            "no wildcards). The first one is also the name in the printed "
            "URLs, with --host tailscale or 0.0.0.0"
        ),
    )
    serve.add_argument(
        "--tester",
        action="store_true",
        help=(
            "also accept the restricted tester token (.eyeball/tester_token): "
            "tasks, previews, logs and verdicts only — no terminal, services "
            "control or env (needs a non-loopback --host)"
        ),
    )
    serve.add_argument(
        "--probe",
        action="store_true",
        help=(
            "also accept the restricted probe token (.eyeball/probe_token): "
            "everything the tester token allows, plus probe tasks "
            "(needs a non-loopback --host)"
        ),
    )
    serve.add_argument(
        "--tls-cert", default=None, metavar="PATH",
        help=(
            "serve https with this certificate (e.g. from `tailscale cert`) on "
            "the tailnet address, keeping plain http on 127.0.0.1 only; needs "
            "--tls-key and --allowed-host <the certificate's name> "
            "(default: \"tls_cert\" in .eyeball/config.json)"
        ),
    )
    serve.add_argument(
        "--tls-key", default=None, metavar="PATH",
        help="the certificate's private key (default: \"tls_key\" in .eyeball/config.json)",
    )
    # Internal: how the repo manager starts a repo from its list. Alone, it
    # stands for every flag above (see managed_args).
    serve.add_argument("--managed", default=None, metavar="SLUG", help=argparse.SUPPRESS)
    serve.set_defaults(managed_settings="")

    mcp_parser = sub.add_parser(
        "mcp",
        help="run the MCP stdio server agents file checks through",
        description=_MCP_DESCRIPTION,
        formatter_class=_RAW,
    )
    mcp_parser.add_argument(
        "--screener", type=int, default=None, metavar="BATCH_ID",
        help=(
            "run the screener's report server for one batch instead "
            "(started by the dashboard, not by hand)"
        ),
    )
    mcp_parser.add_argument(
        "--dashboard-port", type=int, default=None, metavar="PORT",
        help="dashboard port the screener's ensure_service tool talks to",
    )
    sub.add_parser(
        "digest",
        help="print the failed, pending and screened checks (for a session-start hook)",
        description=_DIGEST_DESCRIPTION,
        formatter_class=_RAW,
    )
    sub.add_parser(
        "notify",
        help="send Claude's permission prompts to eyeball (run by the Claude Code Notification hook)",
        description=(
            "Reads a Claude Code Notification hook's JSON on stdin and, for a "
            "permission prompt, posts its message to the eyeball terminal "
            "session it ran in, so the phone inbox can show it. Does nothing "
            "outside an eyeball terminal. Always exits 0."
        ),
        formatter_class=_RAW,
    )
    sub.add_parser(
        "reply",
        help="send Claude's finished reply to eyeball (run by the Claude Code Stop hook)",
        description=(
            "Reads a Claude Code Stop hook's JSON on stdin and posts its "
            "last_assistant_message to the eyeball terminal session it ran in, "
            "so the phone app can read it aloud. Does nothing outside an "
            "eyeball terminal. Always exits 0."
        ),
        formatter_class=_RAW,
    )
    sub.add_parser(
        "handoffs",
        help="deliver finished handed-off command results to Claude (run by Claude Code hooks)",
        description=(
            "Reads a Claude Code hook's JSON on stdin (UserPromptSubmit, "
            "PostToolUse, PostToolUseFailure or Stop), tells the eyeball "
            "terminal session it ran in whether Claude is busy or idle, and "
            "for the busy events prints any finished interactive-command "
            "results as additionalContext. Does nothing outside an eyeball "
            "terminal. Always exits 0."
        ),
        formatter_class=_RAW,
    )
    sub.add_parser(
        "ask",
        help="bring Claude's permission questions to your phone (run by Claude Code hooks)",
        description=(
            "Reads a Claude Code hook's JSON on stdin (PermissionRequest, "
            "SessionStart or SubagentStop) and posts it to the eyeball terminal "
            "session it ran in. For a PermissionRequest it then waits up to ten "
            "minutes and prints the answer you gave on your phone. If anything "
            "fails it prints nothing, and the question stays in the terminal. "
            "Does nothing outside an eyeball terminal. Always exits 0."
        ),
        formatter_class=_RAW,
    )
    sub.add_parser(
        "chat",
        help="report what is said in Claude's session to eyeball (run by Claude Code hooks)",
        description=(
            "Reads a Claude Code hook's JSON on stdin (SessionStart, "
            "UserPromptSubmit, MessageDisplay, Stop, StopFailure or SessionEnd) "
            "and posts it to the eyeball terminal session it ran in, so the "
            "phone app can show the chat. Does nothing outside an eyeball "
            "terminal. Always exits 0."
        ),
        formatter_class=_RAW,
    )
    sub.add_parser(
        "command-done",
        help="does nothing (old PostToolUse hooks still call it)",
        description=(
            "Retired. An earlier eyeball installed PostToolUse hooks that run "
            "this; it now reads stdin, prints nothing and exits 0."
        ),
        formatter_class=_RAW,
    )
    # Internal: the terminal tab runs this, nobody types it. having no help= keeps it
    # out of the command list, and the reference below skips it by name.
    sub.add_parser(
        "handoff-run",
        description=_HANDOFF_RUN_DESCRIPTION,
        formatter_class=_RAW,
    )
    sub.add_parser(
        "init",
        help="set up eyeball in this repository (run once, in the repo root)",
        description=_INIT_DESCRIPTION,
        formatter_class=_RAW,
    )
    termpw = sub.add_parser(
        "terminal-password",
        help="set the password remote devices need for the terminal and other owner actions",
        description=(
            "Prompts twice for a password (at least 8 characters) that remote "
            f"devices must enter before they can {_PASSWORD_COVERS}, even "
            "on a server without --terminal. It is stored "
            "hashed in ~/.config/eyeball/terminal_password (or under "
            "$XDG_CONFIG_HOME), shared by every repo's server. Devices on this "
            "machine are never asked. Changing or clearing it locks every "
            "remote device again."
        ),
        formatter_class=_RAW,
    )
    termpw.add_argument(
        "--clear", action="store_true",
        help=(
            "remove the password; until a new one is set, remote devices "
            f"cannot {_PASSWORD_COVERS}"
        ),
    )
    pairall = sub.add_parser(
        "pair-all",
        help="print one link that pairs every eyeball server on this machine",
        description=(
            "Asks every eyeball server running on this machine for its phone "
            "link and prints one eyeball:// link that adds them all to the "
            "phone in one go. Servers that listen on this machine only, or "
            "that have device approval off, are listed as skipped. Run it on "
            "the machine itself; the link carries every server's owner token. "
            "The desktop dashboard shows the same link as a QR code."
        ),
        formatter_class=_RAW,
    )
    pairall.add_argument(
        "--host", metavar="NAME",
        help="the name the phone uses to reach this machine (default: the "
        "first name every server offers)",
    )
    sub.add_parser(
        "voice-setup",
        help="connect eyeball to the transcribe speech service",
        description=(
            "Connects eyeball to the local transcribe service: the first time, "
            "transcribe asks your preferred language (English is the fallback); "
            "then eyeball gets its own token, saved for your user only in "
            "~/.config/eyeball/transcribe.json (or under $XDG_CONFIG_HOME). "
            "The token is never printed. Restart eyeball servers afterwards."
        ),
        formatter_class=_RAW,
    )
    manager = sub.add_parser(
        "manager",
        help="run the repo manager: one page to add, start and open your repos",
        description=_MANAGER_DESCRIPTION,
        formatter_class=_RAW,
    )
    manager.add_argument(
        "action", nargs="?", choices=["install", "uninstall", "reset-network"],
        help=(
            "install: run it as a service that starts with the machine; "
            "uninstall: stop and remove that service, and nothing else; "
            "reset-network: go back to listening on this computer only "
            "(default: run it here until Ctrl+C)"
        ),
    )
    setup = sub.add_parser(
        "setup",
        help="set up Eyeball step by step; run it again to add what you skipped",
        description=_SETUP_DESCRIPTION,
        formatter_class=_RAW,
    )
    # For the install script: it has just replaced an earlier version, and this
    # command would bring that one back.
    setup.add_argument("--upgraded", action="store_true", help=argparse.SUPPRESS)
    setup.add_argument("--previous", metavar="COMMAND", help=argparse.SUPPRESS)
    sub.add_parser(
        "uninstall",
        help="remove Eyeball from this computer; your checks stay unless you say otherwise",
        description=_UNINSTALL_DESCRIPTION,
        formatter_class=_RAW,
    )
    # The top-level help lists every command's options too, built from the
    # subparsers themselves so the overview can never drift from them.
    summaries = {a.dest: a.help for a in sub._choices_actions}
    reference = [
        _command_reference(name, command, summaries[name])
        for name, command in sub.choices.items()
        if name not in _INTERNAL_COMMANDS
    ]
    parser.epilog = "\n\n".join(["all commands and options:", *reference, _TOP_EPILOG])
    return parser


def _command_reference(
    name: str, command: argparse.ArgumentParser, summary: str
) -> str:
    """One command's summary, usage line and options, under its name."""
    formatter = command._get_formatter()
    formatter.add_usage(command.usage, command._actions, command._mutually_exclusive_groups)
    for group in command._action_groups:
        actions = [a for a in group._group_actions if a.dest != "help"]
        if not actions:
            continue
        formatter.start_section(None)
        formatter.add_arguments(actions)
        formatter.end_section()
    body = formatter.format_help().strip("\n")
    return f"eyeball {name} — {summary}\n" + "\n".join(
        ("  " + line) if line else line for line in body.splitlines()
    )


# The --host value for "this computer and Tailscale, nothing else": a choice,
# not an address, so a changed address needs no new setting.
TAILSCALE = "tailscale"

# Tailscale's CGNAT range, and the MagicDNS resolver every tailnet node has.
_TAILNET = ipaddress.ip_network("100.64.0.0/10")
_NO_PASSWORD_LINE = (
    f"terminal password:   not set — remote devices cannot {_PASSWORD_COVERS}; "
    "set one with `eyeball terminal-password`"
)

_NOT_CONNECTED_LINE = (
    "note:                Tailscale is not connected; other devices can reach this once it is"
)
_NO_LINKS_LINE = (
    "note:                login links are left out: they need this computer's Tailscale "
    "address, and it has none now; connect Tailscale, then restart to see them"
)


_TAILSCALE_DNS = "100.100.100.100"
_SIOCGIFADDR = 0x8915  # linux/sockios.h


TAILNET_WAIT = 180.0  # seconds a start waits for Tailscale


def _shown_host(host: str, allowed_hosts: list[str], tailscale: str | None = None) -> str:
    """The host to print in serve's URLs: see the comment at its call. For
    "tailscale", `tailscale` is its address as the caller found it."""
    if host != TAILSCALE and not _is_wildcard(host):
        return host
    if allowed_hosts:
        return allowed_hosts[0]
    if host == TAILSCALE:
        return tailscale or "127.0.0.1"
    return _tailnet_address() or host


def _tailnet_address() -> str | None:
    """This machine's Tailscale IPv4 address, or None without Tailscale.

    Asks the routing table which local address would reach Tailscale's own
    resolver: a UDP connect picks a source address and sends nothing.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((_TAILSCALE_DNS, 53))
        address = sock.getsockname()[0]
    except OSError:
        return None
    finally:
        sock.close()
    return address if ipaddress.ip_address(address) in _TAILNET else None


def tailscale_address() -> str | None:
    """The address `--host tailscale` serves on, or None while there is none.

    Stricter than `_tailnet_address`: carriers hand out addresses of the same
    range, so it must also be on an interface named tailscale*. Linux only:
    macOS calls the interface utun*, like any other tunnel's, and needs a
    check of its own.
    """
    if sys.platform != "linux":
        return None
    try:
        names = [name for _, name in socket.if_nameindex()]
    except OSError:
        return None
    for name in names:
        if name.startswith("tailscale"):
            address = _interface_address(name)
            if address is not None and _in_tailnet(address):
                return address
    return None


def _interface_address(name: str) -> str | None:
    """The IPv4 address of a network interface on Linux; None if it has none,
    is gone or cannot be read."""
    import fcntl

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            # A struct ifreq: the name, then a sockaddr_in for the answer.
            answer = fcntl.ioctl(sock, _SIOCGIFADDR, struct.pack("16s24x", name.encode()))
    except OSError:
        return None
    return socket.inet_ntoa(answer[20:24])


def wait_for_tailnet(
    timeout: float = TAILNET_WAIT,
    interval: float = 2.0,
    sleep: Callable[[float], None] = time.sleep,
    host: str | None = None,
) -> bool:
    """Wait until this machine has the tailnet address `host`, or any if None.

    A server started at boot comes up before Tailscale does. False when the
    address did not appear in time.
    """
    waited = 0.0
    while not (_ports_free(host, 0) if host else _tailnet_address()):
        if waited >= timeout:
            return False
        if not waited:
            print(f"waiting up to {timeout:.0f} seconds for this machine's Tailscale address",
                  flush=True)
        sleep(interval)
        waited += interval
    return True


def _in_tailnet(host: str) -> bool:
    try:
        return ipaddress.ip_address(host) in _TAILNET
    except ValueError:  # a name
        return False


def _is_wildcard(host: str) -> bool:
    return host in ("0.0.0.0", "::", "[::]")


def is_loopback(host: str) -> bool:
    return host in ("127.0.0.1", "localhost", "::1")


def _bad_allowed_host(values: list[str]) -> str | None:
    """The message for the first `--allowed-host` value that cannot mean
    what the flag promises, or None if all of them can.

    An empty string matches nothing a browser ever sends, and a wildcard
    reads to a human as "trust a whole domain" when the guard it feeds
    only ever does exact-name matching (see `api._host_is_allowed`) — so
    `*.ts.net` would silently narrow to matching literally the string
    `*.ts.net`, not the wildcard behaviour the syntax suggests. Both are
    refused here rather than admitted as something weaker than what was
    asked for. Factored out, like `_machine_for`, so the rule is
    unit-testable without going through the whole of `cmd_serve`.
    """
    for value in values:
        if not value.strip():
            return "--allowed-host requires a host name, not an empty string"
        if "*" in value:
            return f"--allowed-host does not support wildcards: {value!r}"
    return None


def _machine_for(host: str, eyeball_dir: Path) -> Machine | None:
    """The machine-wide sign-in that arms the lock, or None when there is
    nothing to arm.

    A loopback bind stays token-free: `None` means "construct the apps with
    no `RemoteAuthMiddleware` at all", and nothing is created on disk. Any
    other host gets the machine's state, with this repo's owner devices
    moved into it, unconditionally: this is the one line that decides
    whether a whole serve invocation ships open or locked, so it is factored
    out to be unit-tested directly rather than only exercised end-to-end
    through `cmd_serve`.
    """
    if is_loopback(host):
        return None
    from .machine import Machine
    machine = Machine()
    # Before the gate is built: it drops the push tokens of devices that
    # exist nowhere.
    machine.import_repo(eyeball_dir)
    return machine


def _tester_token_for(
    host: str, eyeball_dir: Path, enabled: bool, owner_token: str | None
) -> str | None:
    """The tester token, or None when the flag is off.

    Off means the file is never read: a leftover tester_token from an
    earlier run must grant nothing. On with a loopback bind is refused
    rather than ignored — there is no lock to hand a second key to, and
    a silent no-op would let someone believe they had shared access.
    """
    if not enabled:
        return None
    if is_loopback(host):
        raise ValueError("--tester needs a non-loopback --host; loopback has no remote login")
    from . import remoteauth
    token = remoteauth.load_or_create_token(eyeball_dir, remoteauth.TESTER_TOKEN_FILE)
    if token == owner_token:
        raise ValueError(
            "the tester token must differ from the owner token; "
            "delete .eyeball/tester_token and restart"
        )
    return token


def _probe_token_for(
    host: str, eyeball_dir: Path, enabled: bool, owner_token: str | None,
    tester_token: str | None = None,
) -> str | None:
    """The probe token, or None when the flag is off.

    Same discipline as the tester token: off never reads the file, loopback
    is refused, and it may not equal the owner or tester token.
    """
    if not enabled:
        return None
    if is_loopback(host):
        raise ValueError("--probe needs a non-loopback --host; loopback has no remote login")
    from . import remoteauth
    token = remoteauth.load_or_create_token(eyeball_dir, remoteauth.PROBE_TOKEN_FILE)
    if token in (owner_token, tester_token):
        raise ValueError(
            "the probe token must differ from the owner and tester tokens; "
            "delete .eyeball/probe_token and restart"
        )
    return token


def _voice_settings_for(eyeball_dir: Path):
    """(settings, None), or (None, why) when voice is off.

    Never fails serve's start: transcribe not set up gives (None, None) (the
    dashboard says how to set it up), and unreadable settings give their
    message, which the startup line prints. Old in-process Whisper keys get
    one note.
    """
    legacy = config.legacy_voice_keys(eyeball_dir)
    if legacy:
        print(
            f"note:                config.json voice keys {', '.join(legacy)} "
            "are ignored now; voice uses the transcribe service"
        )
    try:
        return config.load_voice(eyeball_dir), None
    except ValidationError as exc:
        return None, str(exc)


def _voice_startup_line(settings, invalid: str | None = None) -> str:
    """What serve prints about voice, after one health probe.

    The probe runs on its own client: the server's client is used from the
    server's event loop, and its connections must not belong to this one.
    """
    if invalid is not None:
        return f"voice:               off — transcribe settings are invalid: {invalid}"
    if settings is None:
        return "voice:               off — transcribe is not set up; run eyeball voice-setup"
    import asyncio

    from .transcribe_client import TranscribeClient

    async def probe_once() -> str:
        client = TranscribeClient(settings.url, settings.token)
        try:
            return await client.probe()
        finally:
            await client.aclose()

    return f"voice:               on — transcribe at {settings.url} ({asyncio.run(probe_once())})"


def _serve_url_lines(tls: bool, shown_host: str, port: int, preview_port: int) -> list[str]:
    scheme = "https" if tls else "http"
    return [
        f"Eyeball dashboard on {scheme}://{shown_host}:{port}",
        f"Previews served on   {scheme}://{shown_host}:{preview_port}",
    ]


def _window_url(host: str, port: int, tls: bool) -> str:
    # In TLS mode, and with "tailscale", nothing binds args.host itself; the
    # loopback listener is the window's way in, as the owner.
    return f"http://{'127.0.0.1' if tls or host == TAILSCALE else host}:{port}"


def _login_lines(
    shown_host: str,
    port: int,
    remote_token: str | None,
    tester_token: str | None,
    probe_token: str | None = None,
    scheme: str = "http",
) -> list[str]:
    lines = []
    if remote_token is not None:
        lines.append(
            f"remote login:        {scheme}://{shown_host}:{port}/login?token={remote_token}"
        )
    if tester_token is not None:
        lines.append(
            f"tester login:        {scheme}://{shown_host}:{port}/login?token={tester_token}"
        )
    if probe_token is not None:
        lines.append(
            f"probe login:         {scheme}://{shown_host}:{port}/login?token={probe_token}"
        )
    return lines


@dataclass(frozen=True)
class Listener:
    app: str  # "dashboard" or "previews"
    host: str
    port: int
    tls: bool


def _tls_files(args: argparse.Namespace, eyeball_dir: Path) -> tuple[str, str] | None:
    """The certificate and key to serve https with, or None for plain http.

    Every refusal happens here, before serve touches a socket or a file.
    """
    try:
        server = config.load_server(eyeball_dir)
    except ValidationError as exc:
        raise ValueError(f"{exc} ({eyeball_dir}/config.json)") from None
    cert = args.tls_cert or server["tls_cert"]
    key = args.tls_key or server["tls_key"]
    if not cert and not key:
        return None
    if args.managed is not None and is_loopback(args.host):
        # Loopback is plain http anyway, and a listed repo must start whatever
        # combination of settings was saved.
        print("note:                https is off: this repo listens only on this computer")
        return None
    if not (cert and key):
        raise ValueError(
            "TLS needs both --tls-cert and --tls-key "
            '(or "tls_cert" and "tls_key" in config.json)'
        )
    cert, key = os.path.expanduser(cert), os.path.expanduser(key)
    for label, path in (("certificate", cert), ("key", key)):
        if not (os.path.isfile(path) and os.access(path, os.R_OK)):
            raise ValueError(f"cannot read the TLS {label} {path}")
    if is_loopback(args.host):
        raise ValueError(
            "TLS needs a non-loopback --host: loopback stays plain http, "
            "and a phone cannot reach it"
        )
    if not args.allowed_host:
        raise ValueError(
            "TLS needs --allowed-host <the name on the certificate>, "
            "e.g. --allowed-host my-box.example.ts.net"
        )
    return cert, key


def _tls_address(host: str) -> str | None:
    """Where https listens from the start. A wildcard becomes the tailnet
    address: in TLS mode nothing binds 0.0.0.0, because 127.0.0.1 keeps a
    plain http listener of its own on the same port. None for "tailscale",
    whose https side is added when the address is there."""
    if host == TAILSCALE:
        return None
    if _is_wildcard(host):
        address = _tailnet_address()
        if address is None:
            raise ValueError(
                "TLS needs a specific address: pass --host <ip> "
                "(this machine does not appear to be on Tailscale)"
            )
        return address
    return host


def _listeners(
    host: str, port: int, preview_port: int, tls_address: str | None
) -> list[Listener]:
    """Every socket serve binds at the start. With "tailscale" that is
    loopback alone; `_tailnet_listeners` are added when there is an address.

    With TLS, each port is served twice: https on the TLS address for the
    phone, and plain http on 127.0.0.1 for the three local flows that dial
    loopback (the screener's browser, ensure_service, the owned window).
    The certificate does not cover 127.0.0.1, and a loopback client is the
    owner without a token, so those flows must keep exactly what they have.
    """
    if host == TAILSCALE:
        host = "127.0.0.1"
    if tls_address is None:
        return [Listener("dashboard", host, port, False),
                Listener("previews", host, preview_port, False)]
    return [
        Listener("dashboard", tls_address, port, True),
        Listener("dashboard", "127.0.0.1", port, False),
        Listener("previews", tls_address, preview_port, True),
        Listener("previews", "127.0.0.1", preview_port, False),
    ]


def _tailnet_listeners(address: str, port: int, preview_port: int, tls: bool) -> list[Listener]:
    """What "tailscale" adds to `_listeners` for this machine's address there."""
    return [Listener("dashboard", address, port, tls),
            Listener("previews", address, preview_port, tls)]


def _uvicorn_config_kwargs(listener: Listener, tls: tuple[str, str] | None) -> dict:
    kwargs = {"host": listener.host, "port": listener.port, "log_level": "warning"}
    if listener.tls:
        kwargs["ssl_certfile"], kwargs["ssl_keyfile"] = tls
    elif tls is not None:
        # The https listener serves the same app object and runs its
        # lifespan. A second run would close terminals and the voice
        # client twice, concurrently.
        kwargs["lifespan"] = "off"
    return kwargs


def _reply_opener() -> urllib.request.OpenerDirector:
    """Loopback only: never an environment proxy, never a redirect (a 3xx
    becomes an HTTPError, so the token never leaves the reply URL)."""
    from .pairall import _NoRedirect

    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _send_reply(stdin_text: str, env) -> None:
    """Post a Stop hook's reply to its eyeball session; quiet when there is nothing to do."""
    url = env.get("EYEBALL_REPLY_URL")
    token = env.get("EYEBALL_REPLY_TOKEN")
    if not (env.get("EYEBALL_TERMINAL_SESSION") and url and token):
        return  # Claude is not running inside an eyeball terminal
    try:
        payload = json.loads(stdin_text)
    except ValueError:
        return
    text = payload.get("last_assistant_message") if isinstance(payload, dict) else None
    if not isinstance(text, str) or not text.strip():
        return
    request = urllib.request.Request(
        url,
        data=json.dumps({"text": text}).encode(),
        method="POST",
        headers={"content-type": "application/json", "x-eyeball-reply-token": token},
    )
    try:
        with _reply_opener().open(request, timeout=5) as response:
            response.read()
    except urllib.error.HTTPError as exc:
        exc.close()  # release the error body's file before it propagates
        raise


def cmd_reply(_: argparse.Namespace) -> int:
    """Run by the Stop hook. Never fails: on a Stop hook, exit 2 would send
    Claude back to work, and any other failure would only print a notice
    into the transcript. A reply that cannot be delivered is simply not
    spoken."""
    try:
        _send_reply(sys.stdin.read(), os.environ)
    except Exception:
        pass
    return 0


def _hook_facts(payload: dict, env) -> dict:
    """What `questions.Book` needs of any hook: when it was, and of which Claude."""
    from .ask_hook import claude_pid

    facts = {key: payload[key] for key in ("session_id", "agent_id") if key in payload}
    return {"at": time.monotonic(), "pid": claude_pid(env), **facts}


def _send_notice(stdin_text: str, env) -> None:
    """Post a Notification hook's permission prompt to its eyeball session;
    quiet when there is nothing to do."""
    url = env.get("EYEBALL_REPLY_URL")
    token = env.get("EYEBALL_REPLY_TOKEN")
    if not (env.get("EYEBALL_TERMINAL_SESSION") and url and token):
        return  # Claude is not running inside an eyeball terminal
    try:
        payload = json.loads(stdin_text)
    except ValueError:
        return
    if not isinstance(payload, dict) or payload.get("notification_type") != "permission_prompt":
        return
    message = payload.get("message")
    if not isinstance(message, str) or not message.strip():
        return
    if not url.endswith("/replies"):
        return
    request = urllib.request.Request(
        url[: -len("/replies")] + "/notices",
        data=json.dumps({"message": message, **_hook_facts(payload, env)}).encode(),
        method="POST",
        headers={"content-type": "application/json", "x-eyeball-reply-token": token},
    )
    try:
        with _reply_opener().open(request, timeout=5) as response:
            response.read()
    except urllib.error.HTTPError as exc:
        exc.close()
        raise


def cmd_notify(_: argparse.Namespace) -> int:
    """Run by the Notification hook. Never fails: a notice that cannot be
    delivered is simply not shown."""
    try:
        _send_notice(sys.stdin.read(), os.environ)
    except Exception:
        pass
    return 0


# Events that mean Claude is working and can take context; Stop only reports idle.
_HANDOFF_BUSY_EVENTS = frozenset({"UserPromptSubmit", "PostToolUse", "PostToolUseFailure"})


def _handoff_hook(stdin_text: str | bytes, env) -> str | None:
    """Tell the server which hook event fired (busy or idle) and return the
    hook output line carrying any finished handoff results, or None."""
    url = env.get("EYEBALL_REPLY_URL")
    token = env.get("EYEBALL_REPLY_TOKEN")
    if not (env.get("EYEBALL_TERMINAL_SESSION") and url and token):
        return None  # Claude is not running inside an eyeball terminal
    try:
        payload = json.loads(stdin_text)
    except ValueError:
        return None
    event = payload.get("hook_event_name") if isinstance(payload, dict) else None
    if not isinstance(event, str) or not url.endswith("/replies"):
        return None
    sent = {"event": event, **_hook_facts(payload, env)}
    if isinstance(payload.get("tool_name"), str):
        from .ask_hook import fingerprint

        # The tool ran, so if it was a question, that is answered. Only the
        # fingerprint, as the input can be a whole file.
        sent["call"] = fingerprint(payload["tool_name"], payload.get("tool_input"))
    request = urllib.request.Request(
        url[: -len("/replies")] + "/handoffs/events",
        data=json.dumps(sent).encode(),
        method="POST",
        headers={"content-type": "application/json", "x-eyeball-reply-token": token},
    )
    try:
        # 3 s, not 5: this runs synchronously before every tool call.
        with _reply_opener().open(request, timeout=3) as response:
            body = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        exc.close()
        raise
    context = body.get("context") if isinstance(body, dict) else None
    if event not in _HANDOFF_BUSY_EVENTS or not isinstance(context, str) or not context:
        return None
    return json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}})


def cmd_handoffs(_: argparse.Namespace) -> int:
    """Run by the UserPromptSubmit, PostToolUse, PostToolUseFailure and Stop
    hooks. Never fails: a hook that errors would only print a notice into the
    transcript, and a result that is not delivered now stays on the server for
    the next busy event."""
    try:
        out = _handoff_hook(sys.stdin.buffer.read(), os.environ)
        if out:
            print(out)
    except Exception:
        pass
    return 0


def cmd_chat(_: argparse.Namespace) -> int:
    """Run by the chat hooks, though `__main__` answers them without this module."""
    from . import chat_hook

    return chat_hook.main()


def cmd_ask(_: argparse.Namespace) -> int:
    """Run by the question hooks, though `__main__` answers them without this module."""
    from . import ask_hook

    return ask_hook.main()


def cmd_command_done(_: argparse.Namespace) -> int:
    """Kept only so settings.json files that `eyeball init` wrote for the old
    commands companion keep working: their PostToolUse hooks still run this.
    It reads stdin, does nothing with it, prints nothing and exits 0, which
    a hook that returns no decision must."""
    try:
        sys.stdin.read()
    except Exception:
        pass
    return 0


def cmd_digest(_: argparse.Namespace) -> int:
    """Never fails. A broken tracker must not break session startup."""
    try:
        eyeball_dir = config.find_dir(Path.cwd())
        if eyeball_dir is None:
            return 0
        db = config.db_path(eyeball_dir)
        if not db.exists():
            return 0
        conn = store.connect(db)
        try:
            text = digest_mod.render(conn)
        finally:
            conn.close()
        if text:
            print(text)
    except Exception:
        return 0
    return 0


# Where a second instance goes when the configured ports are taken. Well out
# of the way of anything a dev server would pick, and stepped by ten so each
# instance keeps its dashboard/preview pair adjacent: 57317/57318, then
# 57327/57328, and so on. Ten rungs, because nobody runs eleven dashboards.
FALLBACK_BASE = 57317
FALLBACK_STEP = 10
FALLBACK_RUNGS = 10


def _ports_free(host: str, *ports: int) -> bool:
    """Can we take all of these right now?

    Held together rather than one at a time, so a pair is only "free" if both
    halves are. There is a small window between this check and uvicorn's own
    bind in which someone else could take one — the friendly bind-failure
    message is still the backstop for that.
    """
    held = []
    try:
        for port in ports:
            sock = socket.socket()
            # Owned before it can fail: a bind that raises would otherwise
            # leave this socket unreferenced and unclosed, which this
            # project's warning filters turn straight into a test error.
            held.append(sock)
            sock.bind((host, port))
    except OSError:
        return False
    finally:
        for sock in held:
            sock.close()
    return True


def _choose_ports(
    host: str, dashboard: int, preview: int, explicit: bool
) -> tuple[int, int]:
    """The pair to actually bind.

    `explicit` means the human named a port on the command line, and then an
    occupied port is an error rather than an invitation to wander: landing
    somewhere they did not ask for is worse than failing where they can see
    it. Only the configured default falls back.

    A rung is taken whole. The dashboard builds preview URLs as
    dashboard-port-plus-one, so half a rung would break that relationship.
    """
    if explicit or _ports_free(host, dashboard, preview):
        return dashboard, preview
    for rung in range(FALLBACK_RUNGS):
        candidate = FALLBACK_BASE + rung * FALLBACK_STEP
        if _ports_free(host, candidate, candidate + 1):
            return candidate, candidate + 1
    # Nothing free: hand back what was asked for and let uvicorn produce the
    # error that names both ports and says where to change them.
    return dashboard, preview


def ports_are_fixed(args: argparse.Namespace, tls: bool) -> bool:
    """Whether a busy port ends serve instead of moving it to a spare pair:
    somebody chose the pair, or depends on it."""
    return (
        args.port is not None
        or args.preview_port is not None
        # A tester or prober reaches this server through an ACL that names
        # one port pair; wandering to a spare pair would lock them out with
        # nothing on their side to explain it. Fail where the owner sees it.
        or args.tester
        or args.probe
        # the phone and the tailnet ACL name exact ports
        or tls
        # the repo manager gave the repo its pair
        or args.managed is not None
    )


def _still_running_notice(names: list[str]) -> str | None:
    """What to say on the way out.

    Eyeball deliberately leaves services running when it exits — the human
    was mid-review and their dev server should outlive a Ctrl+C on the
    dashboard. Saying so is the difference between that and a leak.
    """
    if not names:
        return None
    return (
        "Still running: "
        + ", ".join(names)
        + " — eyeball does not stop services when it exits."
    )


def eyeball_version() -> str:
    from importlib import metadata

    try:
        return metadata.version("eyeball")
    except metadata.PackageNotFoundError:  # run from a source tree
        return ""


def _managed(book: Book, slug: str) -> tuple[Repo, argparse.Namespace]:
    """The listed repo and the arguments `cmd_serve` runs it with."""
    from . import repobook

    repo = repobook.effective(book, slug)
    # The parser's own defaults, so a flag added later is never missing.
    args = build_parser().parse_args(["serve"])
    args.managed = slug
    args.managed_settings = repobook.fingerprint(book, slug)
    args.no_window = True
    args.host = repo.network.host
    args.allowed_host = list(repo.network.allowed_hosts) or None
    args.tls_cert = repo.network.tls_cert
    args.tls_key = repo.network.tls_key
    args.terminal = repo.terminal
    # Voice types into the terminal, and serve refuses it without one. A repo
    # that only turned its terminal off must still start.
    args.voice = repo.voice and repo.terminal
    # Loopback has no login to share, and serve refuses these flags there.
    shared = not is_loopback(args.host)
    args.tester = repo.tester and shared
    args.probe = repo.probe and shared
    return repo, args


def managed_args(book: RepoBook, slug: str) -> argparse.Namespace:
    """The arguments a listed repo is served with; KeyError if it is not listed."""
    return _managed(book.read(), slug)[1]


def _managed_ports_problem(listeners: list[Listener], stored: Path) -> str:
    """Why a listed repo's server could not listen, for its log: it takes no
    port flags, so where its ports are is all there is to say."""
    from . import network

    taken = []
    for one in listeners:
        host = "127.0.0.1" if one.host == "localhost" else one.host
        try:
            network.listening_socket(host, one.port).close()
        except OSError:
            taken.append(one.port)
    ports = sorted(set(taken))
    if not ports:
        return f"could not start the servers. This repo's ports are in {stored}"
    which = f"port {ports[0]} is" if len(ports) == 1 else f"ports {ports[0]} and {ports[1]} are"
    return (f"could not start the servers: {which} in use by another program. "
            f"This repo's ports are in {stored}")


def serve_parser(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """The part of `build_parser()`'s parser that reads the serve flags."""
    return parser._subparsers._group_actions[0].choices["serve"]


def _flags_beside_managed(argv: list[str]) -> list[str]:
    """The other serve flags typed, even one given its default value."""
    parser = build_parser()
    serve = serve_parser(parser)
    for action in serve._actions:
        action.default = argparse.SUPPRESS  # so only what was typed is set
    typed = vars(parser.parse_args(argv))
    return [
        action.option_strings[0]
        for action in serve._actions
        if action.dest in typed and action.dest != "managed"
    ]


class _CannotStart(Exception):
    """Why a listed repo cannot be served, in words for its owner."""


def _enter_managed(slug: str, argv: list[str]) -> argparse.Namespace:
    """Take on the listed repo's folder and environment; its arguments."""
    from . import repobook

    flags = _flags_beside_managed(argv)
    if flags:
        raise _CannotStart(
            f"--managed takes every setting from the repo list; drop {', '.join(flags)}"
        )
    book = repobook.RepoBook()
    try:
        repo, args = _managed(book.read(), slug)
    except repobook.Corrupt as exc:
        raise _CannotStart(str(exc)) from None
    except OSError as exc:
        raise _CannotStart(f"cannot read {book.path}: {exc.strerror}") from None
    except KeyError:
        raise _CannotStart(f"no repo {slug!r} in the repo manager's list") from None

    # Before anything reads them: the terminal's shell, where to find claude,
    # node and docker, eyeball's own variables.
    for name, value in repo.env.items():
        if name in ("XDG_CONFIG_HOME", "HOME"):
            # They say where termlock.config_dir() is. The machine's sign-in
            # and the list of running servers live there: this repo would
            # have its own, unseen by the manager.
            print(f"note:                {name} from this repo's variables is ignored: "
                  "it would hide the repo from the repo manager")
            continue
        try:
            os.environ[name] = value
        except (ValueError, OSError):  # never the exception's text: it may quote the value
            raise _CannotStart(
                f"{slug}: the environment variable {name!r} cannot be set; "
                "fix its name or value"
            ) from None
    try:
        os.chdir(repo.path)
        root = Path.cwd()
        found = config.find_dir(root)
    except (OSError, ValueError) as exc:
        reason = getattr(exc, "strerror", None) or exc
        raise _CannotStart(f"cannot open the folder {repo.path}: {reason}") from None
    if found is None or found.parent != root:  # else a repo around this one
        raise _CannotStart(
            f"{repo.path} is not set up for eyeball: use Set up in the repo "
            "manager, or run `eyeball init` there"
        )
    if (repo.tester, repo.probe) != (args.tester, args.probe):
        print("note:                tester and probe access is off: "
              "this repo listens only on this computer")
    if repo.voice and not args.voice:
        print("note:                voice is off: it needs the terminal, which is off for this repo")
    _await_tailnet(args, found)
    return args


def _await_tailnet(args: argparse.Namespace, eyeball_dir: Path) -> None:
    """Wait for the Tailscale address when the arguments need one to bind."""
    if is_loopback(args.host):
        return
    try:
        tls = _tls_files(args, eyeball_dir)
    except ValueError as exc:
        raise _CannotStart(str(exc)) from None
    problem = await_tailnet_address(args.host, tls is not None)
    if problem is not None:
        raise _CannotStart(problem)


def needs_tailnet(host: str, tls: bool) -> bool:
    """Whether listening on `host` has to wait for the Tailscale address."""
    # Without TLS a wildcard binds whatever addresses there are.
    return tls if _is_wildcard(host) else _in_tailnet(host)


def await_tailnet_address(host: str, tls: bool, timeout: float = TAILNET_WAIT) -> str | None:
    """Wait for the Tailscale address if listening on `host` needs one; why
    not, if it did not come."""
    wildcard = _is_wildcard(host)
    if not needs_tailnet(host, tls) or wait_for_tailnet(timeout=timeout, host=None if wildcard else host):
        return None
    address = "a Tailscale address" if wildcard else f"the Tailscale address {host}"
    return f"this machine did not get {address} in time; is Tailscale running?"


def cmd_serve_managed(slug: str, argv: list[str]) -> int:
    """`serve --managed <slug>`: serve a listed repo with its saved settings."""
    try:
        args = _enter_managed(slug, argv)
    except _CannotStart as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return cmd_serve(args)


def cmd_serve(args: argparse.Namespace) -> int:
    import asyncio

    import uvicorn

    from . import api, browserwin, preview_app, serving
    from . import screener as screener_mod

    allowed_hosts = args.allowed_host or []
    problem = _bad_allowed_host(allowed_hosts)
    if problem is not None:
        print(problem, file=sys.stderr)
        return 1
    if args.tester and is_loopback(args.host):
        print(
            "--tester needs a non-loopback --host; loopback has no remote login",
            file=sys.stderr,
        )
        return 1
    if args.probe and is_loopback(args.host):
        print(
            "--probe needs a non-loopback --host; loopback has no remote login",
            file=sys.stderr,
        )
        return 1
    if args.voice and not args.terminal:
        print("--voice needs --terminal: it types into a terminal session", file=sys.stderr)
        return 1

    eyeball_dir = config.require_dir(Path.cwd())
    voice_settings, voice_invalid = _voice_settings_for(eyeball_dir) if args.voice else (None, None)
    try:
        tls = _tls_files(args, eyeball_dir)
        tls_address = _tls_address(args.host) if tls else None
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    store.init_db(config.db_path(eyeball_dir))
    settings = config.load(eyeball_dir)
    port = args.port if args.port is not None else settings["port"]
    preview_port = (
        args.preview_port
        if args.preview_port is not None
        else settings["preview_port"]
    )

    wanted_port, wanted_preview = port, preview_port
    port, preview_port = _choose_ports(
        "127.0.0.1" if args.host == TAILSCALE else args.host, port, preview_port,
        explicit=ports_are_fixed(args, tls is not None),
    )
    if (port, preview_port) != (wanted_port, wanted_preview):
        print(
            f"{wanted_port}/{wanted_preview} are in use, so this instance is on "
            f"{port}/{preview_port}. Nothing was written to config.json."
        )

    # The effective pair, not the configured one: the dashboard builds every
    # preview URL from what this reports, so a fallback that did not reach it
    # would point Open ↗ at whatever else holds the configured port.
    screener = screener_mod.Screener(
        eyeball_dir, live_ports=(port, preview_port)
    )
    # create_app only calls Screener.recover() on the instance it
    # self-constructs (mirrors supervisor.adopt()'s own gating); this path
    # hands create_app an already-built screener, so recovery from a
    # previous crash has to happen here instead.
    screener.recover()

    machine = _machine_for(args.host, eyeball_dir)
    remote_token = machine.token() if machine is not None else None
    # One keyring and one gate for both apps: a rotation or an approval
    # made through the dashboard holds on the preview origin too. Built
    # whenever there is a token, so a remote bind is always device-gated.
    keyring = devices = None
    try:
        tester_token = _tester_token_for(
            args.host, eyeball_dir, args.tester, owner_token=remote_token
        )
        probe_token = _probe_token_for(
            args.host, eyeball_dir, args.probe, owner_token=remote_token,
            tester_token=tester_token,
        )
        if machine is not None:
            from . import remoteauth

            keyring = remoteauth.Keyring(
                eyeball_dir, tester=tester_token, probe=probe_token, machine=machine
            )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if machine is not None:
        from .machinegate import MachineGate

        devices = MachineGate(machine, config.db_path(eyeball_dir))

    voice_client = None
    if voice_settings is not None:
        from .transcribe_client import TranscribeClient

        voice_client = TranscribeClient(voice_settings.url, voice_settings.token)
    dashboard_app = api.create_app(
        eyeball_dir,
        live_ports=(port, preview_port),
        screener=screener,
        terminal=args.terminal,
        voice=args.voice,
        voice_client=voice_client,
        voice_settings_invalid=voice_invalid is not None,
        # What the Host allowlist counts as ours; the guard is on for every
        # serve. See api._HostGuardMiddleware.
        bind_host=args.host,
        allowed_hosts=allowed_hosts,
        host_guard=True,
        # The phone link says https whenever serve does, even to a page
        # read over the plain loopback listener.
        tls_cert=tls[0] if tls else None,
        keyring=keyring,
        devices=devices,
        machine=machine,
        autostart=True,
    )
    preview_asgi = preview_app.create_preview_app(
        eyeball_dir,
        dashboard_port=port,
        keyring=keyring,
        devices=devices,
    )
    apps = {"dashboard": dashboard_app, "previews": preview_asgi}

    servers = [
        (listener, serving.CascadeServer(uvicorn.Config(
            apps[listener.app],
            # Without an https listener among these, loopback runs the lifespan.
            **_uvicorn_config_kwargs(listener, tls if tls_address else None))))
        for listener in _listeners(args.host, port, preview_port, tls_address)
    ]

    dashboards = [server for listener, server in servers if listener.app == "dashboard"]
    # What makes Ctrl+C work. `/api/events` is an infinite stream, so an open
    # dashboard holds a connection that never completes — and since Python
    # 3.12 `asyncio.Server.wait_closed()` waits for every active connection
    # and honours no force flag, uvicorn could never finish shutting down
    # while a tab was open. Not even a second Ctrl+C or a SIGTERM; only
    # SIGKILL. Handing the app a way to see `should_exit` lets the stream end
    # itself, which lets the connection close, which lets the server exit.
    # Set here rather than inside `create_app` because the Servers that own
    # the flag do not exist until now. Any dashboard server asking to exit
    # ends the stream: run_all brings the rest down with it. `stopping` is for
    # the streams on Tailscale when the dashboard server could not start.
    stopping = asyncio.Event()
    dashboard_app.state.should_stop = lambda: (
        stopping.is_set() or any(s.should_exit for s in dashboards))

    # What to print in the URLs, which is not always what we bound to.
    # `0.0.0.0` means "every interface this machine has", not an address
    # anything can dial — so a login URL containing it is one the human has
    # to mentally rewrite before it is any use, on a phone, from a
    # different room. When they have already told us a name this server
    # answers to, print that instead. Only the first: more than one is for
    # the allowlist to accept, not for this line to guess between.
    #
    # Only substituted for a wildcard bind. A specific `--host` is an
    # address the human chose and can dial, and replacing it with a name
    # would be us second-guessing them.
    #
    # Without a name, a Tailscale address is the next best thing: it is the
    # one address a phone on the tailnet can dial, and an IP works in every
    # client, including older iOS builds of the app that refuse names.
    #
    # With TLS, the first --allowed-host is the certificate's name, and the
    # only one an https client can dial without a certificate error.
    scheme = "https" if tls else "http"
    on_tailscale = args.host == TAILSCALE
    # Looked up once: it can change between two lines that must agree.
    tailscale = tailscale_address() if on_tailscale else None
    here_only = on_tailscale and tailscale is None
    shown_host = allowed_hosts[0] if tls else _shown_host(args.host, allowed_hosts, tailscale)

    for line in _serve_url_lines(
        tls is not None and not here_only, "127.0.0.1" if here_only else shown_host,
        port, preview_port,
    ):
        print(line)
    if here_only:
        print(_NOT_CONNECTED_LINE)
    elif on_tailscale:
        print(f"note:                listening on this computer and over Tailscale ({shown_host})")
    # What is not a terminal may be a service's log, which keeps what it is
    # given for months. The owner token opens every repo on the machine.
    kept = not sys.stdout.isatty()
    if args.managed is None or not kept:
        links = _login_lines(
            shown_host, port, None if kept else remote_token, tester_token, probe_token,
            scheme=scheme,
        )
        # A login link is for another device: none can open one to 127.0.0.1.
        if links and here_only and not allowed_hosts:
            links = [_NO_LINKS_LINE]
        for line in links:
            print(line)
    if kept and args.managed is not None and machine is not None:
        print("note:                login links are not written to this log; "
              "to connect a device, open the repo manager on this computer")
    elif kept and machine is not None:
        print("note:                your own login link is not written to this log; to connect a "
              "device, use Connect phone on the dashboard on this computer, or the token in "
              f"{machine.dir / 'remote_token'}")
    if tls_address:
        print(f"note:                https on {tls_address}, plain http on 127.0.0.1 only — "
              "nothing listens on other addresses")
    password_set = False
    if not is_loopback(args.host):
        from . import termlock

        password_set = termlock.PasswordFile(termlock.config_dir() / "terminal_password").is_set()
    if args.terminal:
        if password_set:
            print("warning:             anyone who can open the dashboard and knows the terminal "
                  "password can run commands on this machine")
        else:
            print("warning:             anyone who can open the dashboard can run commands on this machine")
        if not is_loopback(args.host):
            print("warning:             this includes every device that can reach this host; restrict via tailnet ACL")
            if password_set:
                print("terminal password:   set")
    if not is_loopback(args.host) and not password_set:
        # Whether or not the terminal is on: the password covers more.
        print(_NO_PASSWORD_LINE)
    if not is_loopback(args.host) and not allowed_hosts:
        print("note:                DNS names other than localhost and --host need --allowed-host "
              "(IP addresses always work)")
    if args.voice:
        print(
            _voice_startup_line(voice_settings, voice_invalid),
            file=sys.stderr if voice_invalid is not None else sys.stdout,
        )

    # Launch happens inside run_all, once the server tasks are created:
    # uvicorn's own bind is faster than Chromium's startup, so the app-mode
    # window has something to load a beat later. Constructed here (not
    # launched) so `finally` below always has a `window` to check.
    window = None
    if not args.no_window:
        window = browserwin.BrowserWindow(eyeball_dir / "browser-profile")

    async def run_all() -> None:
        server_tasks = {
            asyncio.create_task(serving.serve_catching_exit(server)): server
            for _, server in servers
        }
        tasks = set(server_tasks)
        follower = None
        if on_tailscale:
            # Not among `tasks`, whose first to end brings everything down.
            follower = asyncio.create_task(serving.follow_tailnet(
                serving.tailnet_opener(apps, port, preview_port, tls),
                tailscale_address, stopping))

        # Launched here, not earlier: uvicorn's bind is faster than
        # Chromium's own startup, so the server tasks above are already
        # created (and about to be scheduled) by the time the app-mode
        # window has a URL to load.
        window_task = None
        if window is not None and not serving.stop_signalled():
            reason = window.launch(_window_url(args.host, port, tls))
            if reason is None:
                screener.cdp_endpoint = window.cdp_endpoint
                window_task = asyncio.create_task(window.wait())
                tasks.add(window_task)
            else:
                print(f"({reason} — open the dashboard URL yourself)")

        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)

        if window_task is not None and window_task in done:
            # The human closed the owned window. Treat it exactly like
            # Ctrl+C on the terminal: only the servers this process owns
            # come down, services stay up, and the still-running notice
            # still prints on the way out.
            print("browser window closed — shutting down")
            for server in server_tasks.values():
                server.should_exit = True
        else:
            for task in pending:
                if task is window_task:
                    continue
                # Ask the survivor to shut down gracefully — this is what
                # makes it take uvicorn's normal Server.shutdown() path
                # (closing its listening socket) instead of being
                # cancelled out from under it once we're done here.
                server_tasks[task].should_exit = True
            if window_task is not None and window_task in pending:
                # A server exited on its own (a bind conflict at startup,
                # or a real SIGINT/SIGTERM — the far more common case,
                # since a human is much more likely to Ctrl+C the terminal
                # than to close the window first) while the window was
                # still open. window.wait() only resolves once the
                # process actually exits, and nothing else is about to ask
                # it to — cmd_serve's own window.close() runs only after
                # this whole coroutine returns — so waiting on it here
                # unmodified would make serve unkillable exactly the way
                # the SSE-stream fix above prevents. Close it now instead;
                # close() is idempotent, so cmd_serve's finally calling it
                # again on the way out is a harmless backstop, not a
                # double-close.
                window.close()

        # Before the wait, so that the late servers stop with the others.
        stopping.set()
        if pending:
            more_done, _ = await asyncio.wait(pending)
            done |= more_done

        try:
            if follower is not None:
                await follower
            for task in server_tasks:
                result = task.result()
                if isinstance(result, SystemExit):
                    raise result
        finally:
            # `window_task` is done by every path above (already in `done`
            # on the browser-close branch, or awaited into `more_done`
            # after `window.close()` on the others) but nothing has ever
            # called `.result()`/`.exception()` on it — the same
            # never-awaited-directly gap `supervisor._finish_start`'s
            # docstring argues at length would otherwise leave asyncio to
            # log "Task exception was never retrieved" at GC instead of
            # here, where a crash inside `window.wait()` is at least
            # visible bookkeeping. Not re-raised: a window failure isn't
            # fatal to serve, which is already tearing down.
            if window_task is not None and not window_task.cancelled():
                window_task.exception()
            # Still inside the loop that owns it — cmd_serve's own
            # `finally` is sync and runs after this coroutine (and the
            # loop `asyncio.run()` drives it on) is gone.
            await screener.aclose()

    previous_handlers = serving.absorb_signals()
    # The ports are final here; sibling servers on this host find us by this.
    try:
        hostservers.register(
            eyeball_dir.parent.name,
            port,
            path=str(eyeball_dir.parent),
            slug=args.managed or "",
            version=eyeball_version(),
            settings=args.managed_settings,
            remote=not is_loopback(args.host),
            secure=tls is not None,
            bind_host=args.host,
            name=api.name_for_others(allowed_hosts),
        )
    except OSError as exc:
        print(
            f"eyeball could not record this server for sibling lookup: {exc}",
            file=sys.stderr,
        )
    try:
        try:
            asyncio.run(run_all())
        except KeyboardInterrupt:
            # Defense in depth: _absorb_signal in serving should make this
            # unreachable for a single Ctrl+C, but asyncio.Runner raises
            # KeyboardInterrupt directly on a second SIGINT while a
            # cancellation from the first is still in flight, which is a
            # path _absorb_signal cannot intercept.
            return 0
        except SystemExit as exc:
            # uvicorn catches the bind OSError itself and calls sys.exit,
            # so this is the real failure path. Name both ports: the
            # caller cannot tell from uvicorn's own log which server gave
            # up.
            if exc.code in (0, None):
                return 0
            if args.managed is not None:
                print(_managed_ports_problem(
                    _listeners(args.host, port, preview_port, tls_address),
                    eyeball_dir / "config.json"), file=sys.stderr)
                return 1
            print(
                f"could not start the servers on ports {port} (dashboard) "
                f"and {preview_port} (previews); one may already be in "
                f'use. Change "port" or "preview_port" in '
                f"{eyeball_dir}/config.json, or pass --port / "
                f"--preview-port."
                + (
                    " With --tester or --probe on, serve never moves to a "
                    "spare pair: whoever you shared it with is let through "
                    "to this exact port."
                    if args.tester or args.probe
                    else ""
                ),
                file=sys.stderr,
            )
            return 1
    finally:
        hostservers.unregister(port)
        serving.restore_signals(previous_handlers)
        # The backstop for every path that never reaches the ASGI
        # lifespan: a second Ctrl+C (caught above, which returns before
        # uvicorn's shutdown finishes), a bind failure, a crash in
        # run_all. A terminal session is a shell on this machine, so
        # "usually closed" is not good enough — and close_all is a no-op
        # when the lifespan already ran, because it empties the registry.
        # A fresh loop, because the one run_all used is closed by now:
        # nothing in close() needs the old loop, and remove_reader on a
        # loop that never added the fd is a no-op, not an error.
        registry = getattr(dashboard_app.state, "terminals", None)
        if registry is not None:
            try:
                asyncio.run(registry.close_all())
            except Exception:
                # Best-effort by definition: this runs while the process
                # is already leaving, and a failure here must not replace
                # the exit code or the message already printed.
                print(
                    "eyeball could not confirm every terminal session was "
                    "closed; check for stray shells.",
                    file=sys.stderr,
                )
        if window is not None:
            window.close()
        # adopt() re-verifies every recorded pid, so this reports what is
        # genuinely still up rather than what we once started. This is
        # pure bookkeeping on the way out, though, and adopt() can hit a
        # real OSError (e.g. a failed _write_state when pruning a dead
        # service) — that must never replace the exit code or error
        # message this function is already returning/has already printed,
        # so it is caught here rather than left to propagate.
        try:
            notice = _still_running_notice(dashboard_app.state.supervisor.adopt())
        except Exception:
            notice = None
            print(
                "eyeball could not confirm which services are still "
                "running; it does not stop them on exit, so check "
                "manually.",
                file=sys.stderr,
            )
        if notice:
            print(notice)
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    eyeball_dir = config.require_dir(Path.cwd())
    store.init_db(config.db_path(eyeball_dir))
    if getattr(args, "screener", None) is not None:
        from . import screener_mcp

        screener_mcp.build_server(
            eyeball_dir.parent, args.screener,
            dashboard_port=getattr(args, "dashboard_port", None),
        ).run()
        return 0
    from . import mcp_server

    mcp_server.build_server(eyeball_dir.parent, cwd=Path.cwd()).run()
    return 0


def _discard_typeahead() -> None:
    """Throw away input typed but not yet read, when stdin is a terminal."""
    import termios

    try:
        fd = sys.stdin.fileno()
        if os.isatty(fd):
            termios.tcflush(fd, termios.TCIFLUSH)
    except (OSError, ValueError, termios.error):
        pass


def cmd_handoff_run(_: argparse.Namespace) -> int:
    """The owner's gate between a handed-over command and running it.

    Nothing runs until Enter. The marker file is how the serve side tells
    "ran" from "cancelled" when the tab's session ends, and the command is
    exec'd rather than spawned so the session's exit status is its own."""
    command = os.environ.get("EYEBALL_HANDOFF_COMMAND", "")
    if not command:
        print("handoff-run: EYEBALL_HANDOFF_COMMAND is not set", file=sys.stderr)
        return 2
    reason = os.environ.get("EYEBALL_HANDOFF_REASON", "")
    mark = os.environ.get("EYEBALL_HANDOFF_MARK", "")
    from . import handoff

    # Shown, never obeyed: `Handoffs.open` refuses these characters, but
    # this wrapper can be started by other means, and an escape sequence
    # here could redraw the screen so the owner approves something else.
    print(handoff.visible(command))
    if reason:
        print(f"Why: {handoff.visible(reason, keep='')}")
    while True:
        # The panel focuses a new handoff tab by itself, so keystrokes the
        # owner meant for another tab (or a voice paste, which ends in
        # Enter) may already be waiting. Drop them before every prompt, and
        # take only an empty line as the go-ahead.
        sys.stdout.flush()
        _discard_typeahead()
        try:
            line = input("Enter to run, Ctrl-C to cancel")
        except (KeyboardInterrupt, EOFError):
            print("\nCancelled.")
            return 130
        if line == "":
            break
        print("Press Enter on its own to run, or Ctrl-C to cancel.")
    if mark:
        os.close(os.open(mark, os.O_WRONLY | os.O_CREAT, 0o600))
    # The command must not see how it was launched.
    for name in (
        "EYEBALL_HANDOFF_COMMAND", "EYEBALL_HANDOFF_REASON", "EYEBALL_HANDOFF_MARK",
    ):
        os.environ.pop(name, None)
    from . import terminal

    shell = terminal.default_argv()[0]
    sys.stdout.flush()
    os.execv(shell, [shell, "-c", command])


def cmd_terminal_password(args: argparse.Namespace) -> int:
    import getpass

    from . import termlock

    pw = termlock.PasswordFile(termlock.config_dir() / "terminal_password")
    if args.clear:
        if pw.clear():
            print(f"terminal password cleared; remote devices can no longer {_PASSWORD_COVERS}")
        else:
            print("no terminal password was set")
        return 0
    try:
        pw.set_typed(getpass.getpass("New terminal password: "),
                     lambda: getpass.getpass("Repeat it: "))
    except termlock.NotAccepted as why:
        print(f"error: {why}", file=sys.stderr)
        return 1
    print("terminal password set")
    return 0


def cmd_pair_all(args: argparse.Namespace) -> int:
    from . import hostservers, pairall

    result = pairall.collect(hostservers.live(), pairall.loopback_fetch, args.host)
    for server in result["servers"]:
        print(f"{server['repo']}  :{server['port']}")
    for skip in result["skipped"]:
        print(f"{skip['repo']}  :{skip['port']}  skipped — {skip['reason']}")
    if not result["servers"]:
        print("error: no eyeball server on this machine can be paired", file=sys.stderr)
        return 1
    if result["host"] is None:
        print(
            "error: the servers share no host name the phone could use; "
            "pass one with --host NAME",
            file=sys.stderr,
        )
        return 1
    print(pairall.link(result))
    return 0


def cmd_voice_setup(_: argparse.Namespace) -> int:
    import shutil
    import subprocess

    from . import voice_setup

    def capture(cmd: list[str]) -> tuple[int, str]:
        done = subprocess.run(cmd, capture_output=True, text=True)
        return done.returncode, done.stdout

    return voice_setup.run_voice_setup(
        which=shutil.which,
        run=lambda cmd: subprocess.run(cmd).returncode,
        capture=capture,
        probe=voice_setup.probe,
        say=print,
        ask=input,
        check_token=voice_setup.check_token,
    )


def cmd_manager(args: argparse.Namespace) -> int:
    from . import manager

    if args.action == "install":
        return manager.install()
    if args.action == "uninstall":
        return manager.uninstall()
    if args.action == "reset-network":
        return manager.reset_network()
    return manager.run()


def cmd_setup(args: argparse.Namespace) -> int:
    from .guide import flow

    return flow.main(args.upgraded, args.previous)


def cmd_uninstall(_: argparse.Namespace) -> int:
    from .guide import uninstall

    return uninstall.main()


def cmd_init(_: argparse.Namespace) -> int:
    from .install import setup

    for action in setup.run_init(Path.cwd()):
        print(f"  {action}")
    offer = setup.filetree_offer(Path.cwd())
    if offer:
        print(f"\n{offer}")
    print("\nNext: run `eyeball serve` and open http://localhost:7317")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)

    handlers = {
        "serve": cmd_serve,
        "mcp": cmd_mcp,
        "digest": cmd_digest,
        "reply": cmd_reply,
        "notify": cmd_notify,
        "handoffs": cmd_handoffs,
        "chat": cmd_chat,
        "ask": cmd_ask,
        "command-done": cmd_command_done,
        "handoff-run": cmd_handoff_run,
        "init": cmd_init,
        "terminal-password": cmd_terminal_password,
        "pair-all": cmd_pair_all,
        "voice-setup": cmd_voice_setup,
        "manager": cmd_manager,
        "setup": cmd_setup,
        "uninstall": cmd_uninstall,
    }
    handler = handlers.get(args.command)
    if handler is None:
        print(f"command not implemented: {args.command}", file=sys.stderr)
        return 1
    if handler is cmd_serve and args.managed is not None:
        return cmd_serve_managed(args.managed, sys.argv[1:] if argv is None else argv)
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
