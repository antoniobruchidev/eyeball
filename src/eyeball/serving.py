"""Running several uvicorn servers in one process, and stopping them together.

For the processes that serve: a repo's (`cli.cmd_serve`) and the repo
manager's (`manager.run`). Apart from `cli`, which the hooks import on every
tool call and which must therefore not load uvicorn.
"""

from __future__ import annotations

import asyncio
import signal
import socket
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import uvicorn

from . import cli, network

# Seconds a late server gives its open connections once it is told to stop.
LATE_GRACE = 5


class _StoppedBefore(Exception):
    """The process was told to stop before this server began."""


class CascadeServer(uvicorn.Server):
    # uvicorn's handle_exit reads a SIGINT that arrives while
    # should_exit is already set as a second Ctrl+C, and sets
    # force_exit — which skips the lifespan shutdown (the dashboard
    # app's closes terminals and the voice client) and logs a
    # CancelledError traceback from it. That reading is right for a
    # human pressing Ctrl+C twice, but should_exit can also have been
    # set by the caller's run_all, which asks every survivor to exit as soon
    # as one server finishes. The one real Ctrl+C then still reaches
    # the survivors, one at a time, through the capture_signals
    # cascade described at _absorb_signal — and with several servers
    # (TLS mode has four) run_all's request routinely gets there
    # first, so the cascaded copy of that single Ctrl+C was being
    # escalated to a force exit. Verified against a real subprocess;
    # with two servers the cascade happened to win the race.
    #
    # So escalation is earned per server: only a SIGINT to a server
    # that has already had a signal of its own may force it. A
    # second Ctrl+C from the human still forces, because the handler
    # it lands on always belongs to a server the cascade has
    # already reached. Only public Server attributes are touched.
    signalled = False

    async def serve(self, sockets: list[socket.socket] | None = None) -> None:
        try:
            await super().serve(sockets)
        except _StoppedBefore:
            pass

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        with super().capture_signals():
            # Only now does a signal reach this server: one that came before
            # went to _absorb_signal, and nobody else would act on it.
            if stop_signalled():
                raise _StoppedBefore
            yield

    def handle_exit(self, sig, frame) -> None:
        first_signal = not self.signalled
        self.signalled = True
        was_forced = self.force_exit
        super().handle_exit(sig, frame)
        if first_signal:
            self.force_exit = was_forced


class LateServer(CascadeServer):
    """A server that starts while others already run, and may end before them.

    It leaves the signal handlers alone. uvicorn's servers restore them in
    nesting order (see `_absorb_signal`), which one started later would break.
    So no Ctrl+C reaches it, not even a second one: whoever started it stops
    it, and a connection that does not end is given up after `LATE_GRACE`.
    """

    def __init__(self, config: uvicorn.Config) -> None:
        super().__init__(config)
        config.timeout_graceful_shutdown = LATE_GRACE

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


async def serve_catching_exit(
    server: uvicorn.Server, sockets: list[socket.socket] | None = None
) -> SystemExit | None:
    # uvicorn.Server.startup() calls sys.exit() on a bind failure, i.e.
    # raises SystemExit from inside this coroutine. asyncio.Task treats
    # SystemExit/KeyboardInterrupt specially: if one escapes a task's
    # coroutine uncaught, Task.__step re-raises it into the running
    # event loop instead of just recording it as the task's result —
    # verified empirically, this crashes asyncio.run() immediately,
    # *before* asyncio.gather/wait ever gets a chance to run and tell
    # the sibling server to shut down. The other server's listening
    # socket is then torn down by asyncio.run()'s implicit task
    # cancellation, which skips uvicorn's Server.shutdown() (no
    # try/finally around it in uvicorn's main_loop) and leaks the
    # socket — a real "unclosed socket" ResourceWarning was observed
    # this way. Catching SystemExit here, inside the coroutine, keeps
    # it from ever reaching Task.__step as an uncaught exception, so it
    # becomes ordinary task *data* we can act on below instead.
    try:
        await server.serve(sockets)
    except SystemExit as exc:
        return exc
    return None


def _absorb_signal(signum, frame) -> None:
    # Each uvicorn Server wraps its own serve() in capture_signals(),
    # which does `signal.signal(sig, self.handle_exit)` and restores
    # whatever handler was previously registered when it's done. With
    # several servers, that nests the same way, one level per server:
    # the second server's "previous handler" is the first server's
    # handle_exit, and the first server's "previous handler" is
    # whatever was registered before either of them touched
    # signal.signal() — this function. On a real SIGINT
    # or SIGTERM, only ONE server's handle_exit is actually invoked by
    # the OS (whichever registered last); when it finishes shutting
    # down and its context manager exits, it calls
    # signal.raise_signal() to hand the signal to the handler it
    # restored, cascading the same signal synchronously through the
    # other server's handle_exit, and finally landing here once both
    # have shut down cleanly (confirmed by checking that both ports
    # are rebindable immediately afterward). Without this handler
    # installed first, that final re-raise would hit Python's true
    # default disposition instead: signal.default_int_handler for
    # SIGINT, which raises an uncaught KeyboardInterrupt out of
    # asyncio.run(), or SIG_DFL for SIGTERM, which kills the process
    # outright before any of our code — including the except blocks
    # below — gets a chance to run. Both were verified against a real
    # subprocess. This handler simply needs to exist and return
    # normally to stop that cascade here, once there's nothing left
    # to shut down.
    #
    # It also gets the signals that come while no server has its handler
    # in place: before the first one, and after the last one while late
    # servers still end. So it remembers that there was one. That is a yes
    # or no, never a count: the re-raise above is not a second Ctrl+C.
    global _stop_signalled
    _stop_signalled = True


_stop_signalled = False


def stop_signalled() -> bool:
    """Whether a signal to stop got to `_absorb_signal` since it was installed.
    One that a running server got is there only once that server has ended."""
    return _stop_signalled


def absorb_signals() -> dict:
    """Install `_absorb_signal`, before any server runs; what was there."""
    global _stop_signalled
    _stop_signalled = False
    return {
        sig: signal.signal(sig, _absorb_signal) for sig in (signal.SIGINT, signal.SIGTERM)
    }


def restore_signals(previous: dict) -> None:
    for sig, handler in previous.items():
        signal.signal(sig, handler)


async def follow_tailnet(
    open_on: Callable[[str], list[tuple[LateServer, socket.socket]]],
    address: Callable[[], str | None],
    stopping: asyncio.Event,
    interval: float = 2.0,
) -> None:
    """Serve on this machine's Tailscale address whenever it has one, until
    `stopping` is set; then stop those servers and wait for them.

    `address` gives the address now, or None. `open_on` gives the servers for
    one, with the sockets they are to use, already listening. When either
    fails, each different problem with an address is told once, and it is
    tried again. An address that is gone keeps
    its servers, as it may come back. Servers that end by themselves end
    nothing else, and are opened again once all of that address have ended.
    """
    running: dict[str, dict[asyncio.Task, LateServer]] = {}
    told: set[tuple[str | None, str]] = set()
    while not stopping.is_set():
        found = None
        try:
            found = address()
            if found and all(task.done() for task in running.get(found, ())):
                running[found] = {
                    asyncio.create_task(_serve_late(server, sock)): server
                    for server, sock in open_on(found)
                }
        except Exception as exc:  # any: nobody would notice that this has ended
            if isinstance(exc, OSError):
                why = exc.strerror or str(exc) or type(exc).__name__
            else:  # its text alone, such as a KeyError's, may say nothing
                why = ": ".join(filter(None, (type(exc).__name__, str(exc))))
            if (found, why) not in told:
                told.add((found, why))
                print(f"cannot listen on {found or 'Tailscale'} yet, will keep trying: {why}",
                      file=sys.stderr, flush=True)
        try:
            await asyncio.wait_for(stopping.wait(), interval)
        except TimeoutError:
            pass
    late = {task: server for servers in running.values() for task, server in servers.items()}
    for server in late.values():
        server.should_exit = True
    if late:
        await asyncio.wait(late)


def tailnet_opener(
    apps: dict, port: int, preview_port: int, tls: tuple[str, str] | None
) -> Callable[[str], list[tuple[LateServer, socket.socket]]]:
    """The `open_on` of `follow_tailnet` for `apps`, by their `Listener.app`.
    Their lifespans are left to the servers on loopback."""

    def open_on(address: str) -> list[tuple[LateServer, socket.socket]]:
        opened = []
        try:
            for listener in cli._tailnet_listeners(address, port, preview_port, tls is not None):
                if listener.app not in apps:
                    continue
                options = {**cli._uvicorn_config_kwargs(listener, tls), "lifespan": "off"}
                late = uvicorn.Config(apps[listener.app], **options)
                late.load()  # so that a bad certificate is an OSError here
                opened.append((LateServer(late),
                               network.listening_socket(address, listener.port)))
        except BaseException:
            for _, sock in opened:
                sock.close()
            raise
        return opened

    return open_on


async def _serve_late(server: LateServer, sock: socket.socket) -> None:
    try:
        await serve_catching_exit(server, [sock])
    except Exception as exc:  # it must not take the other servers with it
        print(f"a server for Tailscale ended: {exc}", file=sys.stderr, flush=True)
    finally:
        sock.close()  # uvicorn does so only if it got as far as serving
