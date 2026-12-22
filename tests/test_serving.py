import asyncio
import signal
import socket
from contextlib import asynccontextmanager

import pytest
import uvicorn

from eyeball import network, serving

HERE, TAILNET, MOVED = "127.0.0.1", "127.0.0.2", "127.0.0.3"  # the last two stand in for Tailscale
SOON = 0.02


async def _hello(scope, receive, send):
    if scope["path"] == "/endless":
        await send({"type": "http.response.start", "status": 200, "headers": []})
        while True:  # a client that never lets go
            await send({"type": "http.response.body", "body": b".", "more_body": True})
            await asyncio.sleep(0.05)
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-length", b"2"), (b"connection", b"close")]})
    await send({"type": "http.response.body", "body": b"ok"})


async def _get(host, port):
    """The status of a GET, or None if nothing listens there."""
    try:
        reader, writer = await asyncio.open_connection(host, port)
    except ConnectionRefusedError:
        return None
    try:
        writer.write(f"GET / HTTP/1.1\r\nHost: {host}\r\n\r\n".encode())
        return int((await reader.readline()).split()[1])
    finally:
        writer.close()
        await writer.wait_closed()


async def _until(check, timeout=5.0):
    async with asyncio.timeout(timeout):
        while not await check():
            await asyncio.sleep(SOON)


async def _until_answers(host, port):
    async def answers():
        return await _get(host, port) == 200

    await _until(answers)


def _config():
    return uvicorn.Config(_hello, log_level="critical", lifespan="off")


class Served:
    """One server on 127.0.0.1 and `follow_tailnet` beside it, on one port."""

    def __init__(self):
        with socket.socket() as probe:
            probe.bind((HERE, 0))
            self.port = probe.getsockname()[1]
        self.addresses = []  # what the next lookups find; the last one stays
        self.lookups = 0
        self.late = {}  # address -> its servers, in the order they were opened

    def address(self):
        self.lookups += 1
        return self.addresses.pop(0) if len(self.addresses) > 1 else self.addresses[0]

    def open_on(self, address):
        sock = network.listening_socket(address, self.port)
        server = serving.LateServer(_config())
        self.late.setdefault(address, []).append(server)
        return [(server, sock)]

    async def looked(self, times):
        """Wait for that many more lookups."""
        wanted = self.lookups + times

        async def enough():
            return self.lookups >= wanted

        await _until(enough)

    @asynccontextmanager
    async def running(self, *addresses):
        self.addresses = list(addresses)
        self.stopping = asyncio.Event()
        here = serving.CascadeServer(_config())
        main = asyncio.create_task(
            here.serve([network.listening_socket(HERE, self.port)]))
        self.follower = asyncio.create_task(serving.follow_tailnet(
            self.open_on, self.address, self.stopping, interval=SOON))
        try:
            await _until_answers(HERE, self.port)
            yield
        finally:
            here.should_exit = True
            self.stopping.set()
            await asyncio.wait_for(asyncio.gather(main, self.follower), 10)


@pytest.fixture
def served():
    return Served()


def test_loopback_answers_before_tailscale_is_there(served):
    async def run():
        async with served.running(None):
            await served.looked(3)
            assert await _get(HERE, served.port) == 200
            assert await _get(TAILNET, served.port) is None

    asyncio.run(run())


def test_the_address_is_served_when_it_appears_late(served):
    async def run():
        async with served.running(None, None, TAILNET):
            await _until_answers(TAILNET, served.port)
            await served.looked(3)
            assert len(served.late[TAILNET]) == 1  # opened once, not at every look
            assert await _get(HERE, served.port) == 200

    asyncio.run(run())


def test_a_changed_address_is_added_without_a_restart(served):
    async def run():
        async with served.running(TAILNET, None, MOVED, TAILNET):
            await _until_answers(MOVED, served.port)
            await served.looked(3)
            assert await _get(TAILNET, served.port) == 200
            assert len(served.late[TAILNET]) == 1

    asyncio.run(run())


def test_a_port_taken_there_is_told_once_and_tried_again(served, capsys):
    async def run():
        with network.listening_socket(TAILNET, served.port):
            async with served.running(TAILNET):
                await served.looked(4)
                told = capsys.readouterr().err
                assert told.count("\n") == 1 and TAILNET in told
                assert await _get(HERE, served.port) == 200
        with network.listening_socket(TAILNET, served.port) as blocker:
            async with served.running(TAILNET):
                await served.looked(2)
                blocker.close()
                await _until_answers(TAILNET, served.port)

    asyncio.run(run())


def test_a_failing_lookup_does_not_end_the_following(served, capsys):
    found = [OSError("no sockets left"), OSError("no sockets left"), TAILNET]

    def address():
        one = found.pop(0) if len(found) > 1 else found[0]
        if isinstance(one, OSError):
            raise one
        return one

    served.address = address

    async def run():
        async with served.running():
            await _until_answers(TAILNET, served.port)

    asyncio.run(run())
    assert capsys.readouterr().err.count("no sockets left") == 1


def test_another_kind_of_failure_does_not_end_the_following_either(served, capsys):
    opens = served.open_on
    problems = [RuntimeError("a bug"), RuntimeError("a bug"), ValueError()]

    def open_on(address):
        if problems:
            raise problems.pop(0)
        return opens(address)

    served.open_on = open_on

    async def run():
        async with served.running(TAILNET):
            await _until_answers(TAILNET, served.port)

    asyncio.run(run())
    told = capsys.readouterr().err
    assert told.count("a bug") == told.count("RuntimeError: a bug") == 1
    assert told.count("ValueError") == 1 and "ValueError:" not in told  # it has no text


def test_a_different_problem_with_the_same_address_is_told_too(served, capsys):
    problems = ["port taken", "port taken", "bad certificate", "port taken"]

    def open_on(address):
        raise OSError(problems.pop(0) if len(problems) > 1 else problems[0])

    served.open_on = open_on

    async def run():
        async with served.running(TAILNET):
            await served.looked(6)

    asyncio.run(run())
    told = capsys.readouterr().err
    assert (told.count("port taken"), told.count("bad certificate")) == (1, 1)


def test_stopping_ends_the_late_servers_and_frees_their_ports(served):
    async def run():
        async with served.running(TAILNET, MOVED):
            await _until_answers(TAILNET, served.port)
            await _until_answers(MOVED, served.port)
        assert served.follower.done()

    asyncio.run(run())
    for host in (TAILNET, MOVED):
        with socket.socket() as again:
            again.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            again.bind((host, served.port))
            again.listen()


def test_a_connection_that_never_ends_does_not_hold_up_stopping(served, monkeypatch):
    """No Ctrl+C reaches a late server, so nothing else could end it."""
    monkeypatch.setattr(serving, "LATE_GRACE", 1)

    async def run():
        async with served.running(TAILNET):
            await _until_answers(TAILNET, served.port)
            reader, writer = await asyncio.open_connection(TAILNET, served.port)
            writer.write(b"GET /endless HTTP/1.1\r\nHost: x\r\n\r\n")
            await reader.readline()
            served.stopping.set()
            await asyncio.wait_for(asyncio.shield(served.follower), 5)
            writer.close()

    asyncio.run(run())


def test_a_late_server_that_ends_leaves_the_others_running(served):
    async def run():
        async with served.running(TAILNET, MOVED):
            await _until_answers(TAILNET, served.port)
            await _until_answers(MOVED, served.port)
            served.late[TAILNET][0].should_exit = True

            async def gone():
                return await _get(TAILNET, served.port) is None

            await _until(gone)
            assert not served.follower.done()
            assert await _get(HERE, served.port) == 200
            assert await _get(MOVED, served.port) == 200

    asyncio.run(run())


def test_an_address_whose_server_ended_is_served_again(served):
    async def run():
        async with served.running(TAILNET):
            await _until_answers(TAILNET, served.port)
            served.late[TAILNET][0].should_exit = True

            async def reopened():
                return len(served.late[TAILNET]) == 2

            await _until(reopened)
            await _until_answers(TAILNET, served.port)

    asyncio.run(run())


def test_late_servers_leave_the_signal_handlers_alone():
    def handlers():
        return [signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)]

    async def run():
        # Compared inside the loop: asyncio.run has a SIGINT handler of its own.
        before = handlers()
        server = serving.LateServer(_config())
        serve = asyncio.create_task(server.serve([network.listening_socket(TAILNET, 0)]))
        async with asyncio.timeout(5):
            while not server.started:
                await asyncio.sleep(SOON)
        assert handlers() == before
        server.should_exit = True
        await serve
        assert handlers() == before

    asyncio.run(run())
