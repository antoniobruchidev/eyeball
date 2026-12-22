"""The repo manager's process, and the commands that install and rescue it.

It always answers on 127.0.0.1, whatever its address settings say: that is
where its owner puts right what locked every other device out.
"""

from __future__ import annotations

import asyncio
import errno
import logging
import os
import socket
import subprocess
import sys
import time
from dataclasses import replace

import uvicorn

from . import cli, hostservers, network, repobook, runner as runner_mod, serving, termlock
from .api import _is_loopback_name
from .cli import Listener
from .errors import ValidationError
from .machine import Machine
from .machinegate import MachineGate
from .manager_app import create_manager_app
from .remoteauth import OWNER, Keyring
from .repobook import Book, MachineSettings, Network, RepoBook
from .runner import MANAGER_UNIT, DetachedManager, RunnerError, SystemdManager, SystemdRunner

logger = logging.getLogger("eyeball")

LOOPBACK = Network()
_HERE = LOOPBACK.host
# Private, for the tests: another port than the fixed one, which may be in
# use by the manager of whoever runs them.
_PORT_VARIABLE = "EYEBALL_TEST_MANAGER_PORT"
_START_WAIT = 10.0  # seconds `install` gives the manager to answer
_POLL = 0.1


def _port() -> int:
    return int(os.environ.get(_PORT_VARIABLE) or repobook.MANAGER_PORT)


def _fail(why: object) -> int:
    print(" ".join(str(why).splitlines()), file=sys.stderr)
    return 1


def _taken(port: int) -> int:
    return _fail(
        f"port {port} is in use by another program; the repo manager needs that port, "
        "so stop the other program first"
    )


# -- where to listen -------------------------------------------------------


def choose_network(settings: MachineSettings) -> tuple[Network, str | None]:
    """The address settings to use now, and why they are not the saved ones.

    The saved ones if they work, else the last that did, else this computer
    only. Never the last ones where they let more of the network in than the
    saved ones do. Waits for Tailscale where the settings need its address.
    """
    saved, last = settings.network, settings.last_good
    problem = _problem(saved)
    if problem is None:
        return saved, None
    if last in (None, saved) or _reaches_further(last, saved) or _problem(last) is not None:
        last = LOOPBACK
    return last, _fallback(problem, last)


def _problem(n: Network) -> str | None:
    """Why a server cannot listen with `n`, or None."""
    problem = cli.await_tailnet_address(n.host, bool(n.tls_cert))
    if problem is None:
        try:
            network.check(n)
        except ValidationError as exc:
            problem = str(exc)
    return problem


def _fallback(problem: str, used: Network) -> str:
    now = (
        "Until this is fixed, the manager answers only on this computer."
        if cli._is_loopback(used.host)
        else f"The last settings that worked are used instead, on {used.host}."
    )
    return f"The saved address settings cannot be used: {problem}. {now}"


def _reaches_further(a: Network, b: Network) -> bool:
    """Whether `a` is open to more than `b`."""

    def everywhere(n: Network) -> bool:
        # With https a wildcard means the Tailscale address (cli._tls_address).
        return cli._is_wildcard(n.host) and not n.tls_cert

    if cli._is_loopback(a.host):
        return False
    return _is_loopback_name(b.host.strip()) or (everywhere(a) and not everywhere(b))


def _open(n: Network, port: int) -> list[tuple[Listener, socket.socket]]:
    """Every socket the manager serves on, listening already. OSError or
    ValueError if one cannot be had; then none stays open."""
    address = cli._tls_address(n.host) if network.tls_files(n) else None
    listeners = [
        one for one in cli._listeners(n.host, port, port, address) if one.app == "dashboard"
    ]
    if not any(one.host in (_HERE, "localhost", "0.0.0.0") for one in listeners):
        listeners.append(Listener("dashboard", _HERE, port, False))
    opened: list[tuple[Listener, socket.socket]] = []
    try:
        for one in listeners:
            opened.append((one, network.listening_socket(one.host, port)))
    except OSError:
        _close(opened)
        raise
    return opened


def _close(opened: list[tuple[Listener, socket.socket]]) -> None:
    for _, sock in opened:
        sock.close()


def _url(n: Network, port: int) -> str:
    """The address to open from anywhere the manager can be reached."""
    names = list(n.allowed_hosts)
    host = names[0] if n.tls_cert else cli._shown_host(n.host, names)
    if ":" in host:
        host = f"[{host}]"
    return f"{'https' if n.tls_cert else 'http'}://{host}:{port}"


# -- serving ---------------------------------------------------------------


def run() -> int:
    """`eyeball manager`: serve until told to stop."""
    port = _port()
    running = hostservers.manager()
    if running is not None:
        return _fail(f"the repo manager is already running on port {running.port}")
    book = RepoBook()
    try:
        saved = book.read()
        runner = runner_mod.detect()
    except (repobook.Corrupt, RunnerError, OSError) as exc:
        return _fail(exc)

    try:
        chosen, problem = choose_network(saved.settings)
    except KeyboardInterrupt:  # it can wait for minutes
        return 0
    while True:
        try:
            opened = _open(chosen, port)
            break
        except (OSError, ValueError) as exc:
            if getattr(exc, "errno", None) == errno.EADDRINUSE:
                return _taken(port)
            why = getattr(exc, "strerror", None) or exc
            if cli._is_loopback(chosen.host):
                return _fail(f"cannot listen on port {port} of this computer: {why}")
            problem = _fallback(f"cannot listen on {chosen.host}: {why}", LOOPBACK)
            chosen = LOOPBACK
    if problem is not None:
        print(problem, file=sys.stderr)
    elif saved.settings.last_good != chosen:
        _remember(book, chosen)
    try:
        code, again = _serve(book, saved, runner, chosen, problem, opened, port)
    finally:
        _close(opened)
    if again:
        # The same process with the same command, so its pid and start time
        # still match what `install` recorded; the program may be a newer one.
        sys.stdout.flush()
        try:
            os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])
        except OSError as exc:
            return _fail(f"the repo manager stopped and could not start again: {exc.strerror}")
    return code


def _remember(book: RepoBook, worked: Network) -> None:
    try:
        book.update(
            lambda old: replace(old, settings=replace(old.settings, last_good=worked))
        )
    except (repobook.Corrupt, OSError) as exc:
        print(f"could not save which address settings worked: {exc}", file=sys.stderr)


def _serve(
    book: RepoBook, saved: Book, runner: runner_mod.Runner, chosen: Network,
    problem: str | None, opened: list[tuple[Listener, socket.socket]], port: int,
) -> tuple[int, bool]:
    """Serve on the opened sockets; the exit code, and whether to start again."""
    machine = Machine()
    remote = not cli._is_loopback(chosen.host)
    keyring = gate = lock = None
    if remote:
        keyring = Keyring(None, machine=machine)
        gate = MachineGate(machine, None)
        lock = termlock.TerminalLock.default(machine.id)
    again = False

    def restart() -> None:
        nonlocal again
        if isinstance(runner, SystemdRunner) and _ask_systemd_to_restart():
            return
        again = True
        for server, _ in servers:
            server.should_exit = True

    app = create_manager_app(
        machine, book, runner, keyring=keyring, gate=gate, lock=lock,
        bind_host=chosen.host, allowed_hosts=list(chosen.allowed_hosts),
        on_restart=restart, network_error=problem,
    )
    tls = network.tls_files(chosen)
    servers = []
    for listener, sock in opened:
        options = cli._uvicorn_config_kwargs(listener, tls)
        if servers:  # they all serve the one app, whose lifespan must run once
            options["lifespan"] = "off"
        servers.append((serving.CascadeServer(uvicorn.Config(app, **options)), sock))

    _announce(chosen, port, keyring, lock)
    previous = serving.absorb_signals()
    try:
        try:
            hostservers.register_manager(
                port, cli.eyeball_version(), repobook.fingerprint(saved, None), remote)
        except hostservers.PortTaken:
            return _fail("the repo manager is already running"), False
        except OSError as exc:
            print(f"the repos' dashboards will not link to the manager: {exc}", file=sys.stderr)
        try:
            asyncio.run(_serve_all(servers))
        except KeyboardInterrupt:  # as in cmd_serve
            return 0, False
        except SystemExit as exc:
            if exc.code not in (0, None):
                return _fail("the repo manager could not start"), False
    finally:
        hostservers.unregister_manager()
        serving.restore_signals(previous)
    # Whoever told the process to stop meanwhile wins over a restart.
    return 0, again and not any(server.signalled for server, _ in servers)


def _ask_systemd_to_restart() -> bool:
    """Have systemd restart this process, if it is the one it runs. False
    means that the process must do it itself, which works either way."""
    unit = SystemdManager()
    try:
        if unit.pid() != os.getpid():
            return False
        unit.request_restart()
        return True
    except RunnerError as exc:
        logger.warning("systemd did not restart the repo manager, so it does it itself: %s", exc)
        return False


async def _serve_all(servers: list[tuple[serving.CascadeServer, socket.socket]]) -> None:
    """Until one ends, which ends the others."""
    tasks = {
        asyncio.create_task(serving.serve_catching_exit(server, [sock])): server
        for server, sock in servers
    }
    _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        tasks[task].should_exit = True
    if pending:
        await asyncio.wait(pending)
    for result in [task.result() for task in tasks]:
        if result is not None:
            raise result


def _announce(
    n: Network, port: int, keyring: Keyring | None, lock: termlock.TerminalLock | None
) -> None:
    """What `serve` prints as it starts, for the manager."""
    url = _url(n, port)
    print(f"Eyeball repo manager on {url}")
    if keyring is not None:
        scheme, _, address = url.partition("://")
        shown = address.rpartition(":")[0]
        for line in cli._login_lines(shown, port, keyring.token(OWNER), None, None, scheme):
            print(line)
        print(f"note:                on this computer, http://{_HERE}:{port} needs no login")
        if not lock.password.is_set():
            print(cli._NO_PASSWORD_LINE)
        if not n.allowed_hosts:
            print("note:                DNS names for this machine need adding to the allowed "
                  "names in its Settings (IP addresses always work)")
    sys.stdout.flush()


# -- install, uninstall, reset-network -------------------------------------


def install(run=subprocess.run) -> int:
    """`eyeball manager install`: run it as a service, or detached where there
    is no user systemd. Safe to repeat."""
    port = _port()
    try:
        settings = RepoBook().read().settings
        if isinstance(runner_mod.detect(run), SystemdRunner):
            return _install_unit(SystemdManager(run=run), settings, port)
        return _install_detached(DetachedManager(), settings, port)
    except (repobook.Corrupt, RunnerError, OSError) as exc:
        return _fail(exc)


def _install_unit(unit: SystemdManager, settings: MachineSettings, port: int) -> int:
    repeated, pid = unit.installed(), unit.pid()
    refused = _in_the_way(pid, port)
    if refused:
        return refused
    _save_path(repeated)
    changed = unit.install()
    command = unit.start(again=changed and pid is not None)
    print("The repo manager is installed and starts with this machine.")
    if command is not None:
        print("To have it start before anybody logs in, run this once:")
        print(f"  {command}")
    _wait_for_manager(lambda: True)
    _say_where(settings, port, f"journalctl --user -u {MANAGER_UNIT}")
    return 0


def _install_detached(process: DetachedManager, settings: MachineSettings, port: int) -> int:
    pid = process.pid(process.NAME)
    refused = _in_the_way(pid, port)
    if refused:
        return refused
    _save_path(repeated=pid is not None)
    process.start(process.NAME)
    _wait_for_manager(lambda: process.pid(process.NAME) is not None)
    if process.pid(process.NAME) is None:
        return _fail(f"the repo manager did not start; see {process.log_path()}")
    print("The repo manager is running. This system has no user systemd, so it will not "
          "start at boot:")
    print("run `eyeball manager install` again after a restart of the machine.")
    _say_where(settings, port, f"less {process.log_path()}")
    return 0


def _in_the_way(own_pid: int | None, port: int) -> int:
    """Refuse, with the exit code, when something other than the installed
    manager would keep it from starting; else 0."""
    running = hostservers.manager()
    if running is not None:
        if running.pid == own_pid:
            return 0
        return _fail(
            f"a repo manager started by hand is running on port {running.port}; "
            "stop it, then install"
        )
    if own_pid is None:  # else it is on its way up, and may hold the port
        try:
            network.listening_socket(_HERE, port).close()
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                return _taken(port)
            raise
    return 0


def _save_path(repeated: bool) -> None:
    """Give the servers this terminal's PATH. One saved already, which may
    have been edited in Settings, is replaced only by a repeated install."""
    path = os.environ.get("PATH")
    if path and (repeated or not runner_mod.read_service_env().get("PATH")):
        runner_mod.write_service_env(path)
        print("Saved this terminal's PATH, for your repos to find programs such as "
              "node, docker and claude.")


def _wait_for_manager(alive) -> None:
    deadline = time.monotonic() + _START_WAIT
    while hostservers.manager() is None and alive() and time.monotonic() < deadline:
        time.sleep(_POLL)


def _say_where(settings: MachineSettings, port: int, log: str) -> None:
    print(f"Open http://{_HERE}:{port} on this computer.")
    if not cli._is_loopback(settings.network.host):
        print(f"From other devices: {_url(settings.network, port)}")
    if hostservers.manager() is None:
        print(f"It does not answer yet. If that lasts more than a few minutes, see: {log}")


def uninstall(run=subprocess.run) -> int:
    """`eyeball manager uninstall`: the manager only, never a repo."""
    try:
        if isinstance(runner_mod.detect(run), SystemdRunner):
            found = SystemdManager(run=run).uninstall()
        else:
            process = DetachedManager()
            found = process.pid(process.NAME) is not None
            process.stop(process.NAME)
    except (RunnerError, OSError) as exc:
        return _fail(exc)
    print("The repo manager is stopped and uninstalled." if found
          else "The repo manager was not installed.")
    print("Your repos keep running, and their services, the list of repos, all settings "
          "and every .eyeball/ folder are left as they are.")
    running = hostservers.manager()
    if running is not None:
        print(f"A repo manager started by hand still runs on port {running.port} "
              f"(process {running.pid}).")
    return 0


def reset_network(run=subprocess.run) -> int:
    """`eyeball manager reset-network`: back to this computer only."""
    try:
        book = RepoBook().update(lambda old: replace(
            old, settings=replace(old.settings, network=LOOPBACK, last_good=None)))
    except (repobook.Corrupt, OSError) as exc:
        return _fail(exc)
    print("The machine's address settings are back to this computer only. They apply to "
          "the manager, and to each repo that uses them, after a restart.")
    custom = sum(repo.network is not None for repo in book.repos)
    if custom:
        print(f"{custom} {'repo has its' if custom == 1 else 'repos have their'} own address "
              "settings and will keep them.")
    before, command = _how_to_restart(run)
    print(before)
    print(f"  {command}")
    return 0


def _how_to_restart(run) -> tuple[str, str]:
    """What to do and the command for it, for the manager as it runs now."""
    running = hostservers.manager()
    try:
        if isinstance(runner_mod.detect(run), SystemdRunner):
            unit = SystemdManager(run=run)
            installed = unit.installed() and (running is None or running.pid == unit.pid())
            command = f"systemctl --user restart {MANAGER_UNIT}"
        else:
            process = DetachedManager()
            pid = process.pid(process.NAME)
            installed = pid is not None and (running is None or running.pid == pid)
            command = "eyeball manager uninstall && eyeball manager install"
        if installed:
            return "Restart the manager with:", command
    except RunnerError:
        pass  # the settings are reset all the same
    if running is not None:
        return "Stop the manager with Ctrl+C in its terminal, then start it again:", "eyeball manager"
    return "The manager is not running. Start it with:", "eyeball manager"
