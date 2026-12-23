"""The repo manager's process, and the commands that install and rescue it.

It always answers on 127.0.0.1, whatever its address settings say: that is
where its owner puts right what locked every other device out.
"""

from __future__ import annotations

import asyncio
import errno
import logging
import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace

import uvicorn

from . import (
    adoption, cli, hostservers, network, pairall, repobook, runner as runner_mod, serving, termlock,
)
from .api import _local_ipv4_addresses
from .cli import Listener
from .errors import ValidationError
from .machine import Machine
from .machinegate import MachineGate
from .manager_app import create_manager_app
from .remoteauth import OWNER, Keyring
from .repobook import Book, MachineSettings, Network, RepoBook
from .runner import MANAGER_UNIT, CutShort, DetachedManager, RunnerError, SystemdManager, SystemdRunner

logger = logging.getLogger("eyeball")

LOOPBACK = Network()
_HERE = LOOPBACK.host
# Private, for the tests: another port than the fixed one, which may be in
# use by the manager of whoever runs them.
_PORT_VARIABLE = "EYEBALL_TEST_MANAGER_PORT"
_START_WAIT = 10.0  # seconds `install` gives the manager to answer
_RACE_WAIT = 1.0  # for one that has taken the port to put itself on record
_POLL = 0.1


def _port() -> int:
    return int(os.environ.get(_PORT_VARIABLE) or repobook.MANAGER_PORT)


def _fail(why: object) -> int:
    print(" ".join(str(why).splitlines()), file=sys.stderr)
    return 1


def _taken(port: int) -> str:
    return (
        f"port {port} is in use by another program; the repo manager needs that port, "
        "so stop the other program first"
    )


def _already_running() -> int:
    """Say so if a manager runs; the exit code, 0 if none does."""
    running = hostservers.manager()
    if running is None:
        return 0
    return _fail(f"the repo manager is already running on port {running.port}")


# -- where to listen -------------------------------------------------------


def choose_network(
    settings: MachineSettings, wait: float = cli.TAILNET_WAIT
) -> tuple[Network, str | None]:
    """The address settings to use now, and what is wrong with the saved ones.

    The saved ones if they work, also with a certificate that is only out of
    date: that is a warning in a browser, the alternative is no page at all.
    Else the last that did work, if nobody new could reach or overhear the
    manager with them, else this computer only. Waits up to `wait` seconds
    for Tailscale where the saved ones need its address.
    """
    saved, last = settings.network, settings.last_good
    problem = cli.await_tailnet_address(saved.host, bool(saved.tls_cert), wait)
    if problem is None:
        try:
            network.check(saved)
            return saved, None
        except network.OutOfDate as exc:
            return saved, (
                f"Browsers and phones will warn about this address or refuse it: {exc}. "
                "Put a current certificate in its place, then restart the manager."
            )
        except ValidationError as exc:
            problem = str(exc)
    if last is None or not _no_wider(last, saved) or not _works(last):
        last = LOOPBACK
    return last, _fallback(problem, last)


def _works(n: Network) -> bool:
    try:
        network.check(n)
        return True
    except ValidationError:
        return False


def _fallback(problem: str, used: Network) -> str:
    now = (
        "Until this is fixed, the manager answers only on this computer."
        if cli.is_loopback(used.host)
        else "The last settings that worked are used instead, on "
             f"{'Tailscale' if used.host == cli.TAILSCALE else used.host}."
    )
    return f"The saved address settings cannot be used: {problem}. {now}"


def _no_wider(last: Network, saved: Network) -> bool:
    """Whether `last` may stand in for `saved`: this computer only, or the
    same address without giving up https."""
    if cli.is_loopback(last.host):
        return True
    if saved.tls_cert and not last.tls_cert:
        return False
    if (last.host, bool(last.tls_cert)) == (saved.host, bool(saved.tls_cert)):
        return True
    address = _listens_on(last)
    return address is not None and address == _listens_on(saved)


def _listens_on(n: Network) -> str | None:
    """The address really listened on, None if it is not known now. The choice
    "tailscale" is none: its address changes, so it is the same only as itself."""
    if n.tls_cert and cli._is_wildcard(n.host):
        return cli._tailnet_address()  # see cli._tls_address
    return n.host


def _open(n: Network, port: int) -> list[tuple[Listener, socket.socket]]:
    """Every socket the manager serves on from the start, listening already.
    OSError or ValueError if one cannot be had; then none stays open."""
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


def _link_address(n: Network, port: int) -> str | None:
    """`_url` for a link to follow, where "every address" is none to go to."""
    if n.host == cli.TAILSCALE:
        return _tailscale_url(n, port, None if n.allowed_hosts else cli.tailscale_address())
    if n.tls_cert or not cli._is_wildcard(cli._shown_host(n.host, list(n.allowed_hosts))):
        return _url(n, port)
    if n.host == "0.0.0.0":  # these are IPv4 addresses, which `::` does not serve
        for own in _local_ipv4_addresses():
            return _url(replace(n, host=own), port)
    return None


def _tailscale_url(n: Network, port: int, address: str | None) -> str | None:
    """`_link_address` for "tailscale", whose address is `address` now. A name
    goes before it, and is right also while there is no address."""
    if n.allowed_hosts:
        return _url(n, port)
    return None if address is None else _url(replace(n, host=address), port)


# -- serving ---------------------------------------------------------------


def run() -> int:
    """`eyeball manager`: serve until told to stop."""
    port = _port()
    refused = _already_running()
    if refused:
        return refused
    book = RepoBook()
    try:
        saved = book.read()
        runner = runner_mod.detect()
        deadline = time.monotonic() + cli.TAILNET_WAIT
        while True:
            left = max(0.0, deadline - time.monotonic())
            chosen, problem = choose_network(saved.settings, left)
            before, saved = saved, book.read()
            if saved.settings == before.settings:
                break  # else changed during the wait, by reset-network perhaps
    except (repobook.Corrupt, RunnerError, OSError) as exc:
        return _fail(exc)
    except KeyboardInterrupt:  # it can wait for minutes
        return 0
    while True:
        try:
            opened = _open(chosen, port)
            break
        except (OSError, ValueError) as exc:
            if getattr(exc, "errno", None) == errno.EADDRINUSE:
                # Perhaps by a manager started just before, not on record yet.
                _wait_for_manager(_RACE_WAIT)
                return _already_running() or _fail(_taken(port))
            why = getattr(exc, "strerror", None) or exc
            if chosen == LOOPBACK:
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
    def note(old: Book) -> Book:
        if old.settings.network != worked:  # changed or reset meanwhile
            return old
        return replace(old, settings=replace(old.settings, last_good=worked))

    try:
        book.update(note)
    except (repobook.Corrupt, OSError) as exc:
        print(f"could not save which address settings worked: {exc}", file=sys.stderr)


def _serve(
    book: RepoBook, saved: Book, runner: runner_mod.Runner, chosen: Network,
    problem: str | None, opened: list[tuple[Listener, socket.socket]], port: int,
) -> tuple[int, bool]:
    """Serve on the opened sockets; the exit code, and whether to start again."""
    machine = Machine()
    remote = not cli.is_loopback(chosen.host)
    keyring = gate = lock = None
    if remote:
        keyring = Keyring(None, machine=machine)
        gate = MachineGate(machine, None)
        lock = termlock.TerminalLock.default(machine.id)
    again = False
    in_doubt = None  # why systemd may not have done the restart

    def restart() -> None:
        nonlocal again, in_doubt
        if isinstance(runner, SystemdRunner):
            asked, refused = _ask_systemd_to_restart()
            if asked:
                return
            if isinstance(refused, CutShort):
                in_doubt = refused
            elif refused is not None:  # now, as the end of this process may hang
                _say_that_systemd_did_not(refused)
        again = True
        for server, _ in servers:
            server.should_exit = True

    app = create_manager_app(
        machine, book, runner, keyring=keyring, gate=gate, lock=lock,
        bind_host=chosen.host, allowed_hosts=list(chosen.allowed_hosts),
        on_restart=restart, address=lambda: _link_address(chosen, port),
        network_error=problem,
    )
    tls = network.tls_files(chosen)
    on_tailscale = chosen.host == cli.TAILSCALE
    servers = []
    for listener, sock in opened:
        # On "tailscale" no https server is there yet to run the lifespan.
        options = cli._uvicorn_config_kwargs(listener, None if on_tailscale else tls)
        if servers:  # they all serve the one app, whose lifespan must run once
            options["lifespan"] = "off"
        servers.append((serving.CascadeServer(uvicorn.Config(app, **options)), sock))

    previous = serving.absorb_signals()
    try:
        try:
            hostservers.register_manager(
                port, cli.eyeball_version(), repobook.fingerprint(saved, None), remote,
                scheme="https" if tls else "http")
        except hostservers.PortTaken as exc:
            return _already_running() or _fail(exc), False
        except OSError as exc:
            print(f"the repos' dashboards will not link to the manager: {exc}", file=sys.stderr)
        app.state.adoptions.recover()  # this is the only manager now
        _announce(chosen, port, keyring, lock)
        try:
            asyncio.run(_serve_all(
                servers,
                serving.tailnet_opener({"dashboard": app}, port, port, tls)
                if on_tailscale else None))
        except KeyboardInterrupt:  # as in cmd_serve
            return 0, False
        except SystemExit as exc:
            if exc.code not in (0, None):
                return _fail("the repo manager could not start"), False
    finally:
        hostservers.unregister_manager()
        serving.restore_signals(previous)
    # Whoever told the process to stop meanwhile wins over a restart. That can be the restart by
    # systemd: it ends the `systemctl` that asked for it too, which then looks as if it had failed.
    again = again and not (
        serving.stop_signalled() or any(server.signalled for server, _ in servers))
    if again and in_doubt is not None:
        _say_that_systemd_did_not(in_doubt)
    return 0, again


def _say_that_systemd_did_not(why: RunnerError) -> None:
    logger.warning("systemd did not restart the repo manager, so it does it itself: %s", why)


def _ask_systemd_to_restart() -> tuple[bool, RunnerError | None]:
    """Have systemd restart this process, if it is the one it runs. False
    means that the process must do it itself, which works either way; with
    what went wrong, if something did."""
    unit = SystemdManager()
    try:
        if unit.pid() != os.getpid():
            return False, None
        unit.request_restart()
        return True, None
    except RunnerError as exc:
        return False, exc


async def _serve_all(
    servers: list[tuple[serving.CascadeServer, socket.socket]],
    open_on_tailnet: Callable[[str], list[tuple[serving.LateServer, socket.socket]]] | None = None,
) -> None:
    """Until one ends, which ends the others. With `open_on_tailnet`, also on
    Tailscale whenever it has an address; what happens there ends nothing."""
    tasks = {
        asyncio.create_task(serving.serve_catching_exit(server, [sock])): server
        for server, sock in servers
    }
    stopping = asyncio.Event()
    follower = None
    if open_on_tailnet is not None:
        follower = asyncio.create_task(
            serving.follow_tailnet(open_on_tailnet, cli.tailscale_address, stopping))
    _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        tasks[task].should_exit = True
    stopping.set()
    if pending:
        await asyncio.wait(pending)
    if follower is not None:
        await follower  # a restarted manager needs that port too
    for result in [task.result() for task in tasks]:
        if result is not None:
            raise result


def _announce(
    n: Network, port: int, keyring: Keyring | None, lock: termlock.TerminalLock | None
) -> None:
    """What `serve` prints as it starts, for the manager."""
    here_only = False
    if n.host == cli.TAILSCALE:
        tailscale = cli.tailscale_address()  # once: the lines below must agree
        here_only = tailscale is None
        url = _tailscale_url(n, port, tailscale)
    else:
        url = _url(n, port)
    print(f"Eyeball repo manager on {f'http://{_HERE}:{port}' if here_only else url}")
    if here_only:
        print(cli._NOT_CONNECTED_LINE)
    if keyring is not None:
        if sys.stdout.isatty() and url is None:
            print(cli._NO_LINKS_LINE)
        elif sys.stdout.isatty():
            scheme, _, address = url.partition("://")
            shown = address.rpartition(":")[0]
            for line in cli._login_lines(shown, port, keyring.token(OWNER), None, None, scheme):
                print(line)
        else:  # the output of a service is a log, which keeps what it is given
            print("note:                the login link is not written to this log; "
                  "to connect a device, open the manager on this computer")
        print(f"note:                on this computer, http://{_HERE}:{port} needs no login")
        if not lock.password.is_set():
            print(cli._NO_PASSWORD_LINE)
        if not n.allowed_hosts:
            print("note:                DNS names for this machine need adding to the allowed "
                  "names in its Settings (IP addresses always work)")
    sys.stdout.flush()


# -- install, uninstall, reset-network -------------------------------------


class Refused(Exception):
    """Why the manager was not installed, for its owner."""


class DidNotStart(Refused):
    """Nothing was in its way, but the installed manager could not be started."""


@contextmanager
def _starting() -> Iterator[None]:
    try:
        yield
    except (RunnerError, OSError) as exc:
        raise DidNotStart(" ".join(str(exc).splitlines())) from exc


@dataclass(frozen=True)
class Installed:
    """The installed manager. It was started, but may not answer yet."""

    port: int
    log: str  # the command that shows its log
    boot_command: str | None  # what its owner must run for it to start before a login
    as_service: bool  # else a detached process, which nothing starts again
    settings: MachineSettings


@contextmanager
def _no_move() -> Iterator[None]:
    """No service is moved during the block; a move must not be cut short, so
    Refused while there is one."""
    release = adoption.claim()
    if release is None:
        raise Refused(
            "a service is being moved to the repo manager; try again in a few minutes")
    try:
        yield
    finally:
        release()


def _not_while_moving(command: Callable[[], int]) -> int:
    try:
        with _no_move():
            return command()
    except Refused as exc:
        return _fail(exc)


def install(run=subprocess.run) -> int:
    """`eyeball manager install`: run it as a service, or detached where there
    is no user systemd. Safe to repeat."""
    return _not_while_moving(lambda: _install(run))


def bring_up(run=subprocess.run) -> Installed:
    """`install` for a caller that talks to the owner itself: prints nothing,
    raises Refused with the reason, never replaces a saved PATH, which may
    have been edited in Settings, and leaves it to the caller to have services
    start without a login."""
    try:
        with _no_move():
            return _bring_up(run, replace_path=False, linger=False, say=lambda _: None)
    except (repobook.Corrupt, RunnerError, OSError) as exc:
        raise Refused(" ".join(str(exc).splitlines())) from exc


def _install(run) -> int:
    try:
        done = _bring_up(run, replace_path=True, linger=True, say=print)
        if done.as_service:
            print("The repo manager is installed and starts with this machine.")
            if done.boot_command is not None:
                print("To have it start before anybody logs in, run this once:")
                print(f"  {done.boot_command}")
            _wait_for_manager(_START_WAIT)
        else:
            print("The repo manager is running. This system has no user systemd, so it will not "
                  "start at boot:")
            print("run `eyeball manager install` again after a restart of the machine.")
        _say_where(done.settings, done.port, done.log)
        return 0
    except (repobook.Corrupt, RunnerError, OSError) as exc:
        return _fail(exc)


def _bring_up(
    run, replace_path: bool, linger: bool, say: Callable[[str], None]
) -> Installed:
    port = _port()
    settings = RepoBook().read().settings
    if isinstance(runner_mod.detect(run), SystemdRunner):
        unit = SystemdManager(run=run)
        repeated, pid = unit.installed(), unit.pid()
        _check_nothing_in_the_way(pid, port)
        _save_path(repeated and replace_path, say)
        changed = unit.install()
        with _starting():
            command = unit.start(again=changed and pid is not None, linger=linger)
        return Installed(port, f"journalctl --user -u {MANAGER_UNIT}", command, True, settings)
    process = DetachedManager()
    pid = process.pid(process.NAME)
    _check_nothing_in_the_way(pid, port)
    _save_path(pid is not None and replace_path, say)
    with _starting():
        process.start(process.NAME)
    _wait_for_manager(_START_WAIT, lambda: process.pid(process.NAME) is not None)
    if process.pid(process.NAME) is None:
        raise DidNotStart(f"the repo manager did not start; see {process.log_path()}")
    return Installed(port, f"less {process.log_path()}", None, False, settings)


def _check_nothing_in_the_way(own_pid: int | None, port: int) -> None:
    """Refused when something other than the installed manager would keep it
    from starting."""
    running = hostservers.manager()
    if running is not None:
        if running.pid == own_pid:
            return
        raise Refused(
            f"a repo manager started by hand is running on port {running.port}; "
            "stop it, then install"
        )
    if own_pid is None:  # else it is on its way up, and may hold the port
        try:
            network.listening_socket(_HERE, port).close()
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                raise Refused(_taken(port)) from None
            raise


def _save_path(replace_saved: bool, say: Callable[[str], None]) -> None:
    """Give the servers this terminal's PATH. One saved already may have been
    edited in Settings, so only a repeated install replaces it."""
    path = _with_own_command(os.environ.get("PATH"))
    before = runner_mod.read_service_env().get("PATH")
    if not path or path == before or (before and not replace_saved):
        return
    runner_mod.write_service_env(path)
    if before:
        say("Replaced the PATH your repos start with, and any change made to it in "
            "Settings, with this terminal's.")
    else:
        say("Saved this terminal's PATH, for your repos to find programs such as "
            "node, docker and claude.")


def _with_own_command(path: str | None) -> str | None:
    """`path`, on which the hooks of the repos find `eyeball` too when this one
    was run by its full path. Its folder goes last, so that no other program
    in it wins over the owner's."""
    own = os.path.abspath(sys.argv[0])
    if (not path or os.path.basename(own) != "eyeball" or not os.access(own, os.X_OK)
            or shutil.which("eyeball", path=path)):
        return path
    return f"{path}{os.pathsep}{os.path.dirname(own)}"


def _wait_for_manager(seconds: float, alive=lambda: True) -> None:
    deadline = time.monotonic() + seconds
    while hostservers.manager() is None and alive() and time.monotonic() < deadline:
        time.sleep(_POLL)


def _say_where(settings: MachineSettings, port: int, log: str) -> None:
    print(f"Open http://{_HERE}:{port} on this computer.")
    running = hostservers.manager()
    if running is not None and not cli.is_loopback(settings.network.host):
        n = settings.network
        url = _link_address(n, port) if n.host == cli.TAILSCALE else _url(n, port)
        if running.remote and url is None:
            print("Tailscale is not connected; other devices can reach the manager once it is.")
        elif running.remote:
            print(f"From other devices: {url}")
            _say_login_link(running.port)
        else:
            print("For now it answers only on this computer; its page says why.")
    if running is None:
        print(f"It does not answer yet. If that lasts more than a few minutes, see: {log}")


def _say_login_link(port: int) -> None:
    """The link the running manager gives out, if it gives one. Only to a
    terminal: anything else may be a log, which keeps the token in it."""
    if not sys.stdout.isatty():
        return
    try:
        status, body = pairall.loopback_fetch(port, path="/api/login-link")
    except Exception:  # refused, timed out, or an answer that is not json
        return
    if status == 200 and isinstance(body, dict) and "url" in body:
        print("To open it on another computer, use this link. Whoever has it can ask to be let in:")
        print(f"  {body['url']}")


def uninstall(run=subprocess.run) -> int:
    """`eyeball manager uninstall`: the manager only, never a repo."""
    return _not_while_moving(lambda: _uninstall(run))


def take_down(run=subprocess.run) -> bool:
    """Stop the installed manager and remove its service; whether there was
    one. For a caller that holds `adoption.claim` and knows that no move is
    unfinished."""
    if isinstance(runner_mod.detect(run), SystemdRunner):
        return SystemdManager(run=run).uninstall()
    process = DetachedManager()
    found = process.pid(process.NAME) is not None
    process.stop(process.NAME)
    return found


def _uninstall(run) -> int:
    if os.path.lexists(adoption.record_path()):  # only a manager puts this right
        return _fail(
            "a service was being moved to the repo manager and that was not brought to an end. "
            "Restart the manager, which puts the service back, or start it with `eyeball manager "
            "install` if it does not run; its page says if something is left to do. Then "
            "uninstall it"
        )
    try:
        found = take_down(run)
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
