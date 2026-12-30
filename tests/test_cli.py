import argparse
import errno
import fcntl
import gc
import http.client
import http.server
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import warnings
from contextlib import contextmanager
from pathlib import Path

import pytest

from eyeball import cli, config, remoteauth, store, termlock
from eyeball import supervisor as sup
from eyeball.machine import Machine
from eyeball.machinegate import MachineGate


def _serve_args(*extra: str) -> list[str]:
    """`cli.main()` args for `serve`, always window-less.

    `eyeball serve` opens a real, visible browser window by default — this
    suite must never pop one, regardless of whether the machine running it
    has a display and a browser (most dev boxes and some CI images do).
    Every test that drives serve, in-process via `cli.main()` or
    out-of-process as a subprocess (`_serve_argv` below), goes through
    this so a future serve-invoking test cannot silently regress it. See
    `test_serve_args_are_always_window_less`.
    """
    return ["serve", "--no-window", *extra]


def _serve_argv(*extra: str) -> list[str]:
    """`subprocess.Popen` argv for a real `eyeball serve`, always window-less
    — see `_serve_args` above."""
    return [sys.executable, "-m", "eyeball.cli", *_serve_args(*extra)]


def _wait_until_listening(port, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.05)
    return False


def _wait_until_serving(proc, folder, port, preview_port, timeout=20.0):
    """Until the server `proc` of `folder` answers on both ports itself.

    Another program may have taken a port meanwhile, so that something
    listens there says nothing.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        assert proc.poll() is None, "the server ended before it answered"
        if _is_dashboard_of(folder, port) and _is_preview_of(port, preview_port):
            return
        time.sleep(0.05)
    raise AssertionError(f"the server of {folder} never answered on {port} and {preview_port}")


def _is_dashboard_of(folder, port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/config", timeout=2) as answer:
            found = json.loads(answer.read())
    except (OSError, http.client.HTTPException, ValueError):
        return False
    ours = config.known_server_id(folder / ".eyeball")
    return ours is not None and isinstance(found, dict) and found.get("server_id") == ours


def _is_preview_of(port, preview_port):
    """Its answers name the dashboard that may show them."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{preview_port}/p/0", timeout=2) as answer:
            headers = answer.headers
    except urllib.error.HTTPError as error:
        headers = error.headers
    except (OSError, http.client.HTTPException):
        return False
    return f"http://127.0.0.1:{port}" in headers.get("Content-Security-Policy", "").replace(";", " ").split()


@contextmanager
def _another_server(status, body, **headers):
    class Answer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name.replace("_", "-"), value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


class _Running:
    def poll(self):
        return None


@pytest.mark.parametrize("status, body", [
    (404, b"{}"), (200, b"[]"), (200, b"hello"), (200, b'{"server_id": "another"}'), (200, b'{"server_id": null}')])
@pytest.mark.parametrize("known", [True, False])
def test_another_server_on_the_port_is_not_taken_for_ours(tmp_path, status, body, known):
    (tmp_path / ".eyeball").mkdir()
    if known:
        config.server_id(tmp_path / ".eyeball")
    with _another_server(status, body) as port, pytest.raises(AssertionError, match="never answered"):
        _wait_until_serving(_Running(), tmp_path, port, port, timeout=0.2)


def test_the_previews_of_another_dashboard_are_not_taken_for_ours(tmp_path):
    (tmp_path / ".eyeball").mkdir()
    ours = json.dumps({"server_id": config.server_id(tmp_path / ".eyeball")}).encode()
    with _another_server(200, ours) as port:
        policy = "frame-ancestors http://127.0.0.1:"
        with _another_server(404, b"", Content_Security_Policy=policy + "1") as other:
            with pytest.raises(AssertionError, match="never answered"):
                _wait_until_serving(_Running(), tmp_path, port, other, timeout=0.2)
        with _another_server(404, b"", Content_Security_Policy=policy + str(port)) as previews:
            _wait_until_serving(_Running(), tmp_path, port, previews, timeout=5)


def test_a_server_that_ended_is_not_waited_for(tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", ""])
    proc.wait()
    with pytest.raises(AssertionError, match="ended"):
        _wait_until_serving(proc, tmp_path, 1, 1)


def test_the_free_ports_are_held_until_all_are_found(monkeypatch):
    open_ones = []

    class Watched(socket.socket):
        def bind(self, address):
            super().bind(address)
            open_ones.append(self)

    monkeypatch.setattr(socket, "socket", Watched)
    bound = []
    real = Watched.getsockname
    monkeypatch.setattr(Watched, "getsockname", lambda self: (
        bound.append(sum(one.fileno() != -1 for one in open_ones)), real(self))[1])
    assert len(set(_free_ports(3))) == 3
    assert bound[-1] == 3


def _run_serve_as_subprocess_and_signal(tmp_path, sig):
    """Launch `eyeball serve` for real, wait until both servers are
    actually accepting connections, then send a real OS signal — the only
    way to exercise uvicorn's Server.capture_signals() at all, since it
    installs its handler with plain signal.signal(), not anything a mock
    or an in-process call could trigger.
    """
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))

    dashboard_port, preview_port = _free_ports()
    proc = subprocess.Popen(
        _serve_argv(
            "--port", str(dashboard_port),
            "--preview-port", str(preview_port),
        ),
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_until_serving(proc, tmp_path, dashboard_port, preview_port)
        proc.send_signal(sig)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            raise AssertionError(
                f"process did not exit after {sig!r}; "
                f"stdout={out!r} stderr={err!r}"
            )
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()

    return proc.returncode, out, err, dashboard_port, preview_port


def test_digest_exits_zero_with_no_eyeball_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["digest"]) == 0
    assert capsys.readouterr().out == ""


def test_digest_exits_zero_with_a_corrupt_db(tmp_path, monkeypatch, capsys):
    d = tmp_path / ".eyeball"
    d.mkdir()
    config.db_path(d).write_text("this is not a database")
    monkeypatch.chdir(tmp_path)
    assert cli.main(["digest"]) == 0


def test_digest_prints_outstanding_tasks(tmp_path, monkeypatch, capsys):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    conn = store.connect(config.db_path(d))
    store.create_task(conn, title="Cart badge", path="/cart", what_to_check="w")
    conn.close()
    monkeypatch.chdir(tmp_path)
    assert cli.main(["digest"]) == 0
    assert "Cart badge" in capsys.readouterr().out


def test_unknown_command_returns_nonzero(capsys):
    assert cli.main(["nonsense"]) != 0


def test_serve_reports_a_real_port_conflict(tmp_path, monkeypatch, capsys):
    """Bind the port ourselves so the real uvicorn hits a genuine OSError at
    startup. A mock of uvicorn.run would prove nothing here — the whole
    point is that real uvicorn swallows the OSError itself and calls
    sys.exit(3) rather than letting it propagate, so cmd_serve must catch
    that SystemExit, not an OSError, to report the conflict.
    """
    d = tmp_path / ".eyeball"
    d.mkdir()
    (d / "config.json").write_text("{}")
    monkeypatch.chdir(tmp_path)

    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    port = blocker.getsockname()[1]
    try:
        rc = cli.main(_serve_args("--port", str(port)))
    finally:
        blocker.close()

    assert rc == 1
    err = capsys.readouterr().err
    assert str(port) in err


def test_serve_reports_which_port_conflicted(tmp_path, monkeypatch, capsys):
    import socket

    from eyeball import config, store

    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    monkeypatch.chdir(tmp_path)

    # Bind the preview port for real. Mocking uvicorn would prove nothing —
    # the whole reason this code catches SystemExit is that real uvicorn
    # does not raise the OSError we might expect.
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen(1)
    preview_port = taken.getsockname()[1]
    try:
        free = socket.socket()
        free.bind(("127.0.0.1", 0))
        dashboard_port = free.getsockname()[1]
        free.close()

        code = cli.main(
            _serve_args(
                "--port", str(dashboard_port),
                "--preview-port", str(preview_port),
            )
        )
        assert code == 1
        out = capsys.readouterr()
        assert str(preview_port) in (out.out + out.err)
    finally:
        taken.close()

    # The dashboard bound its port successfully before previews failed.
    # asyncio.gather(dashboard.serve(), previews.serve()) would let
    # asyncio.run()'s cleanup *cancel* the dashboard task instead of
    # shutting it down, and uvicorn's main_loop has no try/finally around
    # Server.shutdown(), so cancellation skips closing its listening
    # socket. That leak isn't visible from the exit code or message alone
    # — the socket stays open (and bound) inside the still-running
    # process, so the only direct way to catch a regression is to prove
    # the port is immediately rebindable once cli.main() has returned.
    rebind = socket.socket()
    try:
        rebind.bind(("127.0.0.1", dashboard_port))
    finally:
        rebind.close()


def test_serve_shuts_down_cleanly_on_sigint(tmp_path):
    """A single Ctrl+C must stop both servers and exit 0 with no traceback.

    Each uvicorn Server wraps its own serve() in capture_signals(), which
    registers a SIGINT handler with plain signal.signal() and re-raises the
    signal once it has shut down so whatever handler it replaced still
    runs. With two servers in one process that cascades: only one of them
    receives the real OS signal, and when it finishes shutting down it
    hands the same signal to the other server's handler, which then hands
    it to Python's true default disposition once both are done —
    signal.default_int_handler, which raises an uncaught KeyboardInterrupt
    straight out of asyncio.run(). A mock can't reproduce this; it depends
    on signal.signal() actually being called twice, in nested fashion, by
    two independent uvicorn.Server instances in the same process.
    """
    rc, out, err, dashboard_port, preview_port = _run_serve_as_subprocess_and_signal(
        tmp_path, signal.SIGINT
    )
    assert rc == 0, f"stdout={out!r} stderr={err!r}"
    assert "Traceback" not in err, err

    for port in (dashboard_port, preview_port):
        s = socket.socket()
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # past answered requests; not past a listener
            s.bind(("127.0.0.1", port))
        finally:
            s.close()


def test_serve_shuts_down_cleanly_on_sigterm(tmp_path):
    """Same as SIGINT above, but SIGTERM's default disposition (SIG_DFL)
    kills the process outright with no Python code running at all once the
    signal cascades past both servers — there's no exception to catch,
    so the fix has to stop the cascade from ever reaching that default
    handler in the first place.
    """
    rc, out, err, dashboard_port, preview_port = _run_serve_as_subprocess_and_signal(
        tmp_path, signal.SIGTERM
    )
    assert rc == 0, f"stdout={out!r} stderr={err!r}"
    assert "Traceback" not in err, err

    for port in (dashboard_port, preview_port):
        s = socket.socket()
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # past answered requests; not past a listener
            s.bind(("127.0.0.1", port))
        finally:
            s.close()


def test_serve_accepts_a_preview_port_override(tmp_path, monkeypatch):
    from eyeball import config, store

    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    config.save(d, {"preview_port": 7999})
    monkeypatch.chdir(tmp_path)
    parser = cli.build_parser()
    args = parser.parse_args(["serve", "--preview-port", "8123"])
    assert args.preview_port == 8123


def test_connect_does_not_leak_a_connection_on_a_corrupt_db(tmp_path):
    """Regression test for the ResourceWarning fixed alongside Task 12: a
    PRAGMA failure during connect() must close the Connection it opened
    rather than leaking it until GC finalizes it.
    """
    db = tmp_path / "db.sqlite"
    db.write_text("this is not a database")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            store.connect(db)
        except Exception:
            pass
        gc.collect()

    assert not any(
        issubclass(w.category, ResourceWarning) for w in caught
    ), [str(w.message) for w in caught]


def test_no_notice_when_nothing_is_running():
    assert cli._still_running_notice([]) is None


def test_the_notice_names_what_survives_and_says_it_was_deliberate():
    notice = cli._still_running_notice(["web", "worker"])

    assert notice == (
        "Still running: web, worker — eyeball does not stop services "
        "when it exits."
    )


def test_a_failing_adopt_at_exit_does_not_crash_or_change_the_return_code(
    tmp_path, monkeypatch, capsys
):
    """The exit-time notice is bookkeeping, not the process's real result.

    adopt() can hit a genuine OSError (e.g. a failed _write_state while
    pruning a dead service) — that must never replace a pending return
    value or an already-printed error message with an unrelated
    traceback. Reuses the real bind-conflict path (like
    test_serve_reports_a_real_port_conflict) so cmd_serve's `finally`
    block is reached quickly without waiting on real servers, and wraps
    the *real* create_app so its ASGI/lifespan behaviour is untouched —
    only the second adopt() call, the one cmd_serve makes on the way out,
    is broken.
    """
    from eyeball import api as api_mod

    d = tmp_path / ".eyeball"
    d.mkdir()
    (d / "config.json").write_text("{}")
    monkeypatch.chdir(tmp_path)

    real_create_app = api_mod.create_app

    def _create_app_with_broken_exit_adopt(eyeball_dir, **kwargs):
        # **kwargs so this stub survives create_app growing parameters; it
        # only cares about the supervisor it then breaks.
        app = real_create_app(eyeball_dir, **kwargs)

        def _broken_adopt():
            raise OSError("disk full")

        app.state.supervisor.adopt = _broken_adopt
        return app

    monkeypatch.setattr(api_mod, "create_app", _create_app_with_broken_exit_adopt)

    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    port = blocker.getsockname()[1]
    try:
        rc = cli.main(_serve_args("--port", str(port)))
    finally:
        blocker.close()

    # The bind-conflict return code and message survive a broken adopt().
    assert rc == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert str(port) in err


def _free_ports(count=2):
    """All are held until the last is found: a port that is let go can be the next one found."""
    held = [socket.socket() for _ in range(count)]
    try:
        for s in held:
            s.bind(("127.0.0.1", 0))
        return [s.getsockname()[1] for s in held]
    finally:
        _release(held)


def _free_run(*offsets):
    """A base port where base+offset is free for every offset, with each of
    those ports bound and held so nothing else takes one meanwhile.

    Returns (base, sockets); close the sockets just before the call under
    test. Picking `base` alone and assuming its neighbours are free is what
    made the ladder tests flaky on a busy machine.
    """
    span = max(offsets)
    for _ in range(200):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        base = probe.getsockname()[1]
        probe.close()
        if base + span > 65535:
            continue
        held = []
        try:
            for offset in offsets:
                s = socket.socket()
                held.append(s)
                s.bind(("127.0.0.1", base + offset))
        except OSError:
            for s in held:
                s.close()
            continue
        return base, held
    raise RuntimeError("no free run of ports found")


def _release(sockets):
    for s in sockets:
        s.close()


def _dashboard_request(method, url):
    from eyeball import api as api_mod

    headers = {api_mod.DASHBOARD_HEADER: "1"} if method == "POST" else {}
    req = urllib.request.Request(
        url, method=method, headers=headers, data=b"" if method == "POST" else None
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read())


def test_a_service_survives_a_real_sigterm_and_stays_stoppable_after_a_restart(
    tmp_path,
):
    """Task 12's bug at the level a human actually hits it.

    `eyeball serve` quits cleanly on a real SIGTERM (not `kill -9` — see
    `_run_serve_as_subprocess_and_signal`'s docstring for why that would
    not reproduce anything: no Python shutdown runs at all) while a
    service it started is still up. Pre-fix, `cli.py`'s signal cascade
    lets `python -m` raise a clean `SystemExit(0)`, interpreter shutdown
    follows, and `BaseSubprocessTransport.__del__` SIGKILLs the recorded
    pid on the way out. On restart, `adopt()` then correctly — but
    unhelpfully — drops it, and the dashboard shows a running dev server
    whose Stop button does nothing.

    This is the e2e complement to
    test_supervisor.py::test_a_clean_interpreter_exit_after_aclose_does_not_kill_the_service:
    that one pins the bug at the Supervisor/aclose() level with a minimal
    harness that bypasses `cmd_serve` entirely; this one goes through the
    real signal handling (uvicorn's `capture_signals`, `_absorb_signal`,
    the exit-time `adopt()` call) that the unit-shaped harness cannot
    exercise.
    """
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    (d / "services.json").write_text(json.dumps({
        "services": [{"name": "web", "start": [{"cmd": "sleep 60"}]}]
    }))

    dashboard_port, preview_port = _free_ports()
    proc = subprocess.Popen(
        _serve_argv(
            "--port", str(dashboard_port),
            "--preview-port", str(preview_port),
        ),
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    pid = None
    try:
        # Both ports, matching _run_serve_as_subprocess_and_signal's own
        # precondition: signalling the instant the dashboard alone is
        # reachable races previews' own startup, which is real work this
        # test does not need to race against to make its point.
        _wait_until_serving(proc, tmp_path, dashboard_port, preview_port)

        row = _dashboard_request(
            "POST", f"http://127.0.0.1:{dashboard_port}/api/services/web/start"
        )
        assert row["ours"] is True
        pid = row["pid"]
        assert pid is not None

        proc.send_signal(signal.SIGTERM)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            raise AssertionError(f"serve did not exit after SIGTERM; stderr={err!r}")
        assert proc.returncode == 0, f"stdout={out!r} stderr={err!r}"

        record = sup.Supervisor(d).record("web")
        assert record is not None
        assert record.pid == pid
        assert sup.process_signature(record.pid) == record.signature, (
            "SIGTERM'ing eyeball serve SIGKILLed the service it started"
        )

        # Restart, the way a human relaunching `eyeball serve` would.
        dashboard_port2, preview_port2 = _free_ports()
        proc2 = subprocess.Popen(
            _serve_argv(
                "--port", str(dashboard_port2),
                "--preview-port", str(preview_port2),
            ),
            cwd=tmp_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            _wait_until_serving(proc2, tmp_path, dashboard_port2, preview_port2)

            body = _dashboard_request(
                "GET", f"http://127.0.0.1:{dashboard_port2}/api/services"
            )
            [row2] = [r for r in body["services"] if r["name"] == "web"]
            assert row2["ours"] is True, \
                "restart must re-adopt the still-running service"
            assert row2["pid"] == pid

            # Just a 2xx and a body, not a settled state: /stop now answers
            # 202 the moment the stop sequence is launched in the
            # background, before SIGTERM has necessarily even reached the
            # process — "starting" (the state module's own belt-and-braces
            # fallback for "recorded but not currently verified as owned")
            # is a legitimate answer here, not a bug. The poll loop below
            # is what actually proves the Stop button worked.
            _dashboard_request(
                "POST", f"http://127.0.0.1:{dashboard_port2}/api/services/web/stop"
            )

            deadline = time.monotonic() + 5.0
            while (
                time.monotonic() < deadline
                and sup.process_signature(pid) is not None
            ):
                time.sleep(0.05)
            assert sup.process_signature(pid) is None, \
                "the Stop button must actually work"
        finally:
            if proc2.poll() is None:
                proc2.kill()
                proc2.communicate()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
        if pid is not None:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_serve_exits_on_a_signal_while_a_dashboard_is_watching(tmp_path, sig):
    """The bug this exists to prevent: an open dashboard made serve unkillable.

    `/api/events` is an infinite generator by design — it is how the queue
    updates without a refresh — so an open tab holds a connection that never
    completes. Python 3.12 changed `asyncio.Server.wait_closed()` to wait for
    every active connection to finish, and unlike uvicorn's own wait loops it
    honours no force flag, so graceful shutdown could never finish. Ctrl+C, a
    second Ctrl+C and SIGTERM all did nothing; only SIGKILL escaped. The tool
    is unusable without that tab open, so this is the ordinary case, not an
    edge one.

    Driven as a real process with a real signal because that is the only way
    to observe it: every in-process test closes a server without a client
    attached, which is exactly the shape that hid this. Both signals are
    covered — Ctrl+C sends SIGINT, and killing from a process viewer sends
    SIGTERM, which is how this was actually hit.
    """
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))

    dashboard_port, preview_port = _free_ports()
    proc = subprocess.Popen(
        _serve_argv(
            "--port", str(dashboard_port),
            "--preview-port", str(preview_port),
        ),
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    stream = None
    try:
        _wait_until_serving(proc, tmp_path, dashboard_port, preview_port)

        # Exactly what an open dashboard tab does.
        stream = urllib.request.urlopen(
            f"http://127.0.0.1:{dashboard_port}/api/events", timeout=10
        )
        assert stream.readline(), "the SSE stream never delivered a frame"

        proc.send_signal(sig)
        try:
            out, err = proc.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            raise AssertionError(
                f"serve did not exit on {sig.name} with a client attached; "
                f"stdout={out!r} stderr={err!r}"
            )
        assert proc.returncode == 0, f"stdout={out!r} stderr={err!r}"
    finally:
        if stream is not None:
            stream.close()
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def _occupy(port):
    """Hold a port the way another eyeball instance would."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", port))
    sock.listen(1)
    return sock


def test_the_configured_pair_is_used_when_it_is_free():
    dashboard, preview = _free_ports()

    assert cli._choose_ports("127.0.0.1", dashboard, preview, explicit=False) == (
        dashboard, preview
    )


def test_an_occupied_pair_falls_back_to_the_first_rung(monkeypatch):
    # Reserved first, so the pair below cannot land inside the run.
    base, reserved = _free_run(0, 1)
    dashboard, preview = _free_ports()
    monkeypatch.setattr(cli, "FALLBACK_BASE", base)
    held = _occupy(dashboard)
    _release(reserved)
    try:
        assert cli._choose_ports("127.0.0.1", dashboard, preview, explicit=False) == (
            base, base + 1
        )
    finally:
        held.close()


def test_a_rung_is_taken_as_a_pair(monkeypatch):
    """Only the rung's *preview* port is busy, so the whole rung is skipped.

    The preview port is always the dashboard port plus one, and the dashboard
    builds preview URLs from that relationship — a rung where only half is
    free would break it.
    """
    # Reserved first, so the pair below cannot land inside the run.
    base, reserved = _free_run(0, 1, 10, 11)
    dashboard, preview = _free_ports()
    monkeypatch.setattr(cli, "FALLBACK_BASE", base)
    monkeypatch.setattr(cli, "FALLBACK_STEP", 10)
    _release(reserved)
    busy = [_occupy(dashboard), _occupy(base + 1)]
    try:
        assert cli._choose_ports("127.0.0.1", dashboard, preview, explicit=False) == (
            base + 10, base + 11
        )
    finally:
        for sock in busy:
            sock.close()


def test_an_explicit_port_never_wanders(monkeypatch):
    """You asked for that port. Landing somewhere else would be worse than failing."""
    dashboard, preview, base = _free_ports(3)
    monkeypatch.setattr(cli, "FALLBACK_BASE", base)
    held = _occupy(dashboard)
    try:
        assert cli._choose_ports("127.0.0.1", dashboard, preview, explicit=True) == (
            dashboard, preview
        )
    finally:
        held.close()


class _StopServe(Exception):
    pass


@pytest.mark.parametrize(
    "flags, pinned",
    [
        ((), False),
        (("--tester",), True),
        (("--probe",), True),
        (("--port", "7400"), True),
    ],
)
def test_sharing_pins_the_configured_ports(tmp_path, monkeypatch, flags, pinned):
    """A tester's ACL names one port pair: with --tester or --probe on, a
    busy configured pair must fail rather than wander to a spare one."""
    (tmp_path / ".eyeball").mkdir()
    (tmp_path / ".eyeball" / "config.json").write_text("{}")
    monkeypatch.chdir(tmp_path)
    seen = {}

    def fake_choose(host, dashboard, preview, explicit):
        seen["explicit"] = explicit
        raise _StopServe

    monkeypatch.setattr(cli, "_choose_ports", fake_choose)
    with pytest.raises(_StopServe):
        cli.main(_serve_args("--host", "0.0.0.0", *flags))
    assert seen["explicit"] is pinned


def test_help_lists_every_command(capsys):
    try:
        cli.main(["--help"])
    except SystemExit:
        pass
    out = capsys.readouterr().out
    for command in ("init", "serve", "mcp", "digest"):
        assert f"eyeball {command} — " in out
    # Every option of every command, not only the command names.
    for name, command in cli.build_parser()._subparsers._group_actions[0].choices.items():
        for action in command._actions:
            if action.help == argparse.SUPPRESS:  # internal, hidden on purpose
                continue
            for flag in action.option_strings:
                if flag not in ("-h", "--help"):
                    assert flag in out, f"{name} {flag} missing from eyeball --help"


def test_serve_accepts_no_window():
    parser = cli.build_parser()
    args = parser.parse_args(["serve", "--no-window"])
    assert args.no_window is True


def test_serve_defaults_window_on():
    parser = cli.build_parser()
    args = parser.parse_args(["serve"])
    assert args.no_window is False


def test_serve_args_are_always_window_less():
    """Suite-safety guard: `eyeball serve` opens a real, visible browser
    window by default. Every serve-invoking test in this file goes
    through `_serve_args`/`_serve_argv` rather than building its own argv,
    specifically so this suite can never pop a window on a machine that
    happens to have a display and a browser. A future test that reverts
    to a raw ["serve", ...] list would silently lose that guarantee — this
    pins the one property that must hold for the helpers themselves.
    """
    assert "--no-window" in _serve_args()
    assert "--no-window" in _serve_args("--port", "1")
    assert "--no-window" in _serve_argv()
    assert "--no-window" in _serve_argv("--port", "1")


def test_every_rung_busy_returns_the_configured_pair(monkeypatch):
    """So uvicorn produces the existing friendly error naming both ports."""
    dashboard, preview, base = _free_ports(3)
    monkeypatch.setattr(cli, "FALLBACK_BASE", base)
    monkeypatch.setattr(cli, "FALLBACK_RUNGS", 2)
    monkeypatch.setattr(cli, "FALLBACK_STEP", 10)
    busy = [_occupy(dashboard), _occupy(base), _occupy(base + 10)]
    try:
        assert cli._choose_ports("127.0.0.1", dashboard, preview, explicit=False) == (
            dashboard, preview
        )
    finally:
        for sock in busy:
            sock.close()


def test_cmd_mcp_screener_dispatches_to_the_scoped_report_server(
    tmp_path, monkeypatch
):
    """I1b: `eyeball mcp --screener <id>` (cli.py's cmd_mcp) is the process
    a batch's `eyeball_report` mcp server config actually spawns
    (screener_mcp.batch_dir / Screener._mcp_config). This never got a
    dispatch test — the Task 11 ledger explicitly promised one "in the
    final fix wave". Monkeypatches screener_mcp.build_server so nothing
    real (no FastMCP stdio loop, no live claude) ever runs.
    """
    from eyeball import screener_mcp

    d = tmp_path / ".eyeball"
    d.mkdir()
    (d / "config.json").write_text("{}")
    monkeypatch.chdir(tmp_path)

    captured = {}

    class _FakeServer:
        def run(self):
            captured["ran"] = True

    def _fake_build_server(start, batch_id, dashboard_port=None):
        captured["start"] = start
        captured["batch_id"] = batch_id
        captured["dashboard_port"] = dashboard_port
        return _FakeServer()

    monkeypatch.setattr(screener_mcp, "build_server", _fake_build_server)

    rc = cli.main(["mcp", "--screener", "7", "--dashboard-port", "7317"])

    assert rc == 0
    assert captured["batch_id"] == 7
    assert captured["dashboard_port"] == 7317
    assert captured["start"] == tmp_path.resolve()
    assert captured["ran"] is True


def test_cmd_mcp_without_screener_still_uses_the_plain_server(
    tmp_path, monkeypatch
):
    """Sibling guard: the `--screener` branch must not swallow the default
    dispatch — plain `eyeball mcp` still builds mcp_server, not
    screener_mcp."""
    from eyeball import mcp_server

    d = tmp_path / ".eyeball"
    d.mkdir()
    (d / "config.json").write_text("{}")
    monkeypatch.chdir(tmp_path)

    captured = {}

    class _FakeServer:
        def run(self):
            captured["ran"] = True

    def _fake_build_server(start, cwd=None):
        captured["start"] = start
        captured["cwd"] = cwd
        return _FakeServer()

    monkeypatch.setattr(mcp_server, "build_server", _fake_build_server)

    rc = cli.main(["mcp"])

    assert rc == 0
    assert captured["start"] == tmp_path.resolve()
    assert captured["cwd"] == Path.cwd()
    assert captured["ran"] is True


def test_mcp_accepts_dashboard_port():
    parser = cli.build_parser()
    args = parser.parse_args(["mcp", "--screener", "4", "--dashboard-port", "7317"])
    assert args.dashboard_port == 7317


def test_is_loopback_host():
    assert cli.is_loopback("127.0.0.1")
    assert cli.is_loopback("localhost")
    assert cli.is_loopback("::1")
    assert not cli.is_loopback("0.0.0.0")
    assert not cli.is_loopback("100.64.0.7")


def test_machine_for_loopback_is_none_and_creates_nothing(tmp_path):
    """The line that arms the lock: a loopback bind must not construct the
    machine-wide state, nor leave any of it on disk."""
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    assert cli._machine_for("127.0.0.1", eyeball_dir) is None
    assert not termlock.config_dir().exists()


def test_machine_for_non_loopback_gives_every_repo_one_token(tmp_path):
    tokens = set()
    for name in ("a", "b"):
        eyeball_dir = tmp_path / name / ".eyeball"
        eyeball_dir.mkdir(parents=True)
        tokens.add(cli._machine_for("0.0.0.0", eyeball_dir).token())
        assert not (eyeball_dir / "remote_token").exists()
    [token] = tokens
    assert token == (termlock.config_dir() / "remote_token").read_text().strip()


def test_terminal_flag_defaults_off():
    """The parser test: flag parses on and off."""
    parser = cli.build_parser()
    assert parser.parse_args(["serve"]).terminal is False
    assert parser.parse_args(["serve", "--terminal"]).terminal is True


def test_terminal_flag_is_wired_to_create_app(tmp_path, monkeypatch):
    """The wiring test: cmd_serve actually passes the flag to create_app.

    The parser test only proves parsing; this one proves the value reaches
    the app factory. If a future edit made that terminal=True or dropped the
    kwarg, this would catch it.
    """
    from eyeball import api as api_mod

    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    monkeypatch.chdir(tmp_path)

    captured_kwargs = {}

    # The real create_app, called through a wrapper that records what
    # cmd_serve passed it.
    original_create_app = api_mod.create_app

    def _wrapped_create_app(eyeball_dir, **kwargs):
        captured_kwargs.update(kwargs)
        return original_create_app(eyeball_dir, **kwargs)

    monkeypatch.setattr(api_mod, "create_app", _wrapped_create_app)

    # Test without --terminal: terminal should be False
    captured_kwargs.clear()
    blocker1 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker1.bind(("127.0.0.1", 0))
    blocker1.listen(1)
    port1 = blocker1.getsockname()[1]
    try:
        cli.main(_serve_args("--port", str(port1)))
    except SystemExit:
        pass
    finally:
        blocker1.close()
    assert captured_kwargs.get("terminal") is False

    # Test with --terminal: terminal should be True
    captured_kwargs.clear()
    blocker2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker2.bind(("127.0.0.1", 0))
    blocker2.listen(1)
    port2 = blocker2.getsockname()[1]
    try:
        cli.main(_serve_args("--port", str(port2), "--terminal"))
    except SystemExit:
        pass
    finally:
        blocker2.close()
    assert captured_kwargs.get("terminal") is True


def test_allowed_host_flag_is_repeatable_and_defaults_to_none():
    """The parser test: repeatable, and absent means no extra hosts —
    `cmd_serve` turns that None into `[]` before it reaches `create_app`."""
    parser = cli.build_parser()
    assert parser.parse_args(["serve"]).allowed_host is None
    assert parser.parse_args(
        ["serve", "--allowed-host", "a.example", "--allowed-host", "b.example"]
    ).allowed_host == ["a.example", "b.example"]


def test_bad_allowed_host_values_are_rejected():
    """The rule `cmd_serve` enforces at startup, unit-tested directly the
    same way `_machine_for` is: empty and wildcard-looking values do
    not mean what `--allowed-host` promises, so they are refused rather
    than silently admitted as something weaker."""
    assert cli._bad_allowed_host([]) is None
    assert cli._bad_allowed_host(["yourbox.tailnet.ts.net"]) is None
    assert "empty" in cli._bad_allowed_host([""])
    assert "empty" in cli._bad_allowed_host(["   "])
    assert "wildcard" in cli._bad_allowed_host(["*.tailnet.ts.net"])
    # The first bad value wins even alongside good ones.
    assert cli._bad_allowed_host(["good.example", "*"]) is not None


def test_allowed_host_wildcard_refuses_to_start(tmp_path, monkeypatch, capsys):
    d = tmp_path / ".eyeball"
    d.mkdir()
    monkeypatch.chdir(tmp_path)
    rc = cli.main(
        _serve_args("--terminal", "--allowed-host", "*.tailnet.ts.net")
    )
    assert rc == 1
    assert "wildcard" in capsys.readouterr().err


def _serve_until_bind_fails(port: int, *extra: str) -> None:
    """Run `serve` far enough to print its URLs, then let the bind fail.

    The URL lines print before uvicorn ever touches a socket, so holding
    the port is enough to exercise them without leaving a server running.
    """
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", port))
    blocker.listen(1)
    try:
        cli.main(_serve_args("--port", str(port), *extra))
    except SystemExit:
        pass
    finally:
        blocker.close()


def test_wildcard_bind_prints_the_allowed_host_not_0000(tmp_path, monkeypatch, capsys):
    """`0.0.0.0` is not an address anything can dial.

    Printing it in a login URL hands the human a string they have to
    rewrite themselves before it is any use — on a phone, from another
    room. When they have already named a host this server answers to,
    that name is what the URL should carry.
    """
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    monkeypatch.chdir(tmp_path)

    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    port = blocker.getsockname()[1]
    blocker.close()

    _serve_until_bind_fails(
        port, "--host", "0.0.0.0", "--terminal", "--tester",
        "--allowed-host", "devbox.example.ts.net",
    )

    out = capsys.readouterr().out
    assert f"http://devbox.example.ts.net:{port}" in out
    assert "0.0.0.0" not in out
    # The login URL is the one that actually gets typed on a phone.
    assert f"tester login:        http://devbox.example.ts.net:{port}/login?token=" in out


def test_a_specific_bind_host_is_printed_as_given(tmp_path, monkeypatch, capsys):
    """Only a wildcard is substituted.

    A specific `--host` is an address the human chose and can dial;
    replacing it with a name would be second-guessing them.
    """
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    monkeypatch.chdir(tmp_path)

    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    port = blocker.getsockname()[1]
    blocker.close()

    _serve_until_bind_fails(
        port, "--host", "127.0.0.1", "--terminal",
        "--allowed-host", "devbox.example.ts.net",
    )

    out = capsys.readouterr().out
    assert f"http://127.0.0.1:{port}" in out
    assert "devbox.example.ts.net" not in out


def test_allowed_host_is_wired_to_create_app(tmp_path, monkeypatch):
    """The wiring test: cmd_serve actually passes the collected names to
    create_app, the same way test_terminal_flag_is_wired_to_create_app
    proves --terminal does."""
    from eyeball import api as api_mod

    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    monkeypatch.chdir(tmp_path)

    captured_kwargs = {}
    original_create_app = api_mod.create_app

    def _wrapped_create_app(eyeball_dir, **kwargs):
        captured_kwargs.update(kwargs)
        return original_create_app(eyeball_dir, **kwargs)

    monkeypatch.setattr(api_mod, "create_app", _wrapped_create_app)

    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    port = blocker.getsockname()[1]
    try:
        cli.main(_serve_args(
            "--port", str(port), "--terminal",
            "--allowed-host", "yourbox.tailnet.ts.net",
        ))
    except SystemExit:
        pass
    finally:
        blocker.close()
    assert captured_kwargs.get("allowed_hosts") == ["yourbox.tailnet.ts.net"]
    assert captured_kwargs.get("host_guard") is True


def test_a_wildcard_bind_without_allowed_host_says_names_need_it(
    tmp_path, monkeypatch, capsys
):
    """The Host guard is on for every serve, so a MagicDNS or tunnel name
    is refused until named; serve says so rather than leaving a 421 to
    explain itself."""
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    monkeypatch.chdir(tmp_path)

    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    port = blocker.getsockname()[1]
    try:
        cli.main(_serve_args(
            "--port", str(port), "--host", "0.0.0.0",
        ))
    except SystemExit:
        pass
    finally:
        blocker.close()
    assert "need --allowed-host" in capsys.readouterr().out


def test_tester_flag_defaults_off():
    parser = cli.build_parser()
    assert parser.parse_args(["serve"]).tester is False
    assert parser.parse_args(["serve", "--tester"]).tester is True


def test_tester_token_for_disabled_reads_nothing(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    (eyeball_dir / "tester_token").write_text("leftover\n")
    assert cli._tester_token_for("0.0.0.0", eyeball_dir, enabled=False, owner_token="own") is None


def test_tester_token_for_loopback_is_refused(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    with pytest.raises(ValueError, match="--tester"):
        cli._tester_token_for("127.0.0.1", eyeball_dir, enabled=True, owner_token=None)
    assert not (eyeball_dir / "tester_token").exists()


def test_tester_token_for_remote_creates_and_reuses(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    token = cli._tester_token_for("0.0.0.0", eyeball_dir, enabled=True, owner_token="own")
    assert token
    assert cli._tester_token_for("0.0.0.0", eyeball_dir, enabled=True, owner_token="own") == token
    assert not (eyeball_dir / "remote_token").exists()


def test_tester_token_equal_to_the_remote_token_is_refused(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    (eyeball_dir / "tester_token").write_text("own\n")
    with pytest.raises(ValueError, match="must differ from the owner token"):
        cli._tester_token_for("0.0.0.0", eyeball_dir, enabled=True, owner_token="own")


def test_serve_exits_1_when_tester_token_equals_remote_token(tmp_path, monkeypatch, capsys):
    d = tmp_path / ".eyeball"
    d.mkdir()
    (d / "config.json").write_text("{}")
    owner = Machine().token()
    (d / "tester_token").write_text(owner + "\n")
    monkeypatch.chdir(tmp_path)
    assert cli.main(_serve_args("--host", "0.0.0.0", "--tester")) == 1
    assert "must differ from the owner token" in capsys.readouterr().err


@pytest.mark.parametrize("kind", ["tester", "probe"])
def test_serve_exits_1_when_a_token_equals_the_repos_old_owner_token(
    tmp_path, monkeypatch, capsys, kind
):
    d = tmp_path / ".eyeball"
    d.mkdir()
    (d / "config.json").write_text("{}")
    (d / "remote_token").write_text("old-owner\n")
    (d / f"{kind}_token").write_text("old-owner\n")
    monkeypatch.chdir(tmp_path)
    assert cli.main(_serve_args("--host", "0.0.0.0", f"--{kind}")) == 1
    err = capsys.readouterr().err
    assert f"the {kind} token must" in err
    assert f"delete .eyeball/{kind}_token and restart" in err


def test_serve_tester_on_loopback_exits_1_and_writes_nothing(tmp_path, monkeypatch, capsys):
    d = tmp_path / ".eyeball"
    d.mkdir()
    monkeypatch.chdir(tmp_path)
    assert cli.main(_serve_args("--host", "127.0.0.1", "--tester")) == 1
    assert "--tester needs a non-loopback --host" in capsys.readouterr().err
    assert not (d / "tester_token").exists()
    assert not config.db_path(d).exists()


def test_login_lines_print_both_tokens():
    lines = cli._login_lines("box", 7317, "own", "tst")
    assert lines == [
        "remote login:        http://box:7317/login?token=own",
        "tester login:        http://box:7317/login?token=tst",
    ]
    assert cli._login_lines("box", 7317, "own", None) == [lines[0]]
    assert cli._login_lines("box", 7317, None, None) == []


def test_probe_flag_defaults_off():
    parser = cli.build_parser()
    assert parser.parse_args(["serve"]).probe is False
    assert parser.parse_args(["serve", "--probe"]).probe is True


def test_probe_token_for_disabled_reads_nothing(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    (eyeball_dir / "probe_token").write_text("leftover\n")
    assert cli._probe_token_for("0.0.0.0", eyeball_dir, enabled=False, owner_token="own") is None


def test_probe_token_for_loopback_is_refused(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    with pytest.raises(ValueError, match="--probe"):
        cli._probe_token_for("127.0.0.1", eyeball_dir, enabled=True, owner_token=None)
    assert not (eyeball_dir / "probe_token").exists()


def test_probe_token_for_remote_creates_and_reuses(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    token = cli._probe_token_for("0.0.0.0", eyeball_dir, enabled=True, owner_token="own")
    assert token
    assert cli._probe_token_for("0.0.0.0", eyeball_dir, enabled=True, owner_token="own") == token
    assert not (eyeball_dir / "remote_token").exists()


def test_probe_token_equal_to_the_remote_or_tester_token_is_refused(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    (eyeball_dir / "probe_token").write_text("own\n")
    with pytest.raises(ValueError, match=r"\.eyeball/probe_token"):
        cli._probe_token_for("0.0.0.0", eyeball_dir, enabled=True, owner_token="own")
    tester = cli._tester_token_for("0.0.0.0", eyeball_dir, enabled=True, owner_token="own")
    (eyeball_dir / "probe_token").write_text(tester + "\n")
    with pytest.raises(ValueError, match=r"\.eyeball/probe_token"):
        cli._probe_token_for(
            "0.0.0.0", eyeball_dir, enabled=True, owner_token="own", tester_token=tester
        )


def test_serve_probe_on_loopback_exits_1_and_writes_nothing(tmp_path, monkeypatch, capsys):
    d = tmp_path / ".eyeball"
    d.mkdir()
    monkeypatch.chdir(tmp_path)
    assert cli.main(_serve_args("--host", "127.0.0.1", "--probe")) == 1
    assert (
        "--probe needs a non-loopback --host; loopback has no remote login"
        in capsys.readouterr().err
    )
    assert not (d / "probe_token").exists()
    assert not config.db_path(d).exists()


def test_serve_exits_1_when_probe_token_equals_remote_token(tmp_path, monkeypatch, capsys):
    d = tmp_path / ".eyeball"
    d.mkdir()
    (d / "config.json").write_text("{}")
    owner = Machine().token()
    (d / "probe_token").write_text(owner + "\n")
    monkeypatch.chdir(tmp_path)
    assert cli.main(_serve_args("--host", "0.0.0.0", "--probe")) == 1
    assert ".eyeball/probe_token" in capsys.readouterr().err


def test_login_lines_include_the_probe_line():
    lines = cli._login_lines("box", 7317, "own", "tst", probe_token="p")
    assert lines[-1] == "probe login:         http://box:7317/login?token=p"
    assert len(lines) == 3
    assert cli._login_lines("box", 7317, "own", None, probe_token="p") == [
        "remote login:        http://box:7317/login?token=own",
        "probe login:         http://box:7317/login?token=p",
    ]


def test_a_wildcard_bind_prints_the_tailnet_address(monkeypatch):
    monkeypatch.setattr(cli, "_tailnet_address", lambda: "100.101.102.103")
    assert cli._shown_host("0.0.0.0", []) == "100.101.102.103"


def test_an_allowed_host_still_wins_over_the_tailnet_address(monkeypatch):
    monkeypatch.setattr(cli, "_tailnet_address", lambda: "100.101.102.103")
    assert cli._shown_host("0.0.0.0", ["box.tailnet.ts.net"]) == "box.tailnet.ts.net"


def test_without_tailscale_a_wildcard_bind_prints_as_given(monkeypatch):
    monkeypatch.setattr(cli, "_tailnet_address", lambda: None)
    assert cli._shown_host("0.0.0.0", []) == "0.0.0.0"


def test_a_specific_host_is_printed_as_given(monkeypatch):
    monkeypatch.setattr(cli, "_tailnet_address", lambda: "100.101.102.103")
    assert cli._shown_host("192.168.1.82", []) == "192.168.1.82"


def test_a_non_tailnet_route_is_not_reported_as_tailscale(monkeypatch):
    class FakeSocket:
        def __init__(self, *a): pass
        def connect(self, addr): pass
        def getsockname(self): return ("192.168.1.82", 40000)
        def close(self): pass

    monkeypatch.setattr(cli.socket, "socket", FakeSocket)
    assert cli._tailnet_address() is None


def _repo(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    return d


def test_voice_needs_the_terminal(tmp_path, monkeypatch, capsys):
    _repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert cli.main(_serve_args("--voice")) == 1
    assert "--voice needs --terminal" in capsys.readouterr().err


def test_voice_settings_for_uses_load_voice(tmp_path, capsys):
    d = _repo(tmp_path)
    (d / "config.json").write_text(json.dumps(
        {"voice": {"url": "http://127.0.0.1:7999/", "token": "tok-123"}}))
    settings, invalid = cli._voice_settings_for(d)
    assert (settings.url, settings.token) == ("http://127.0.0.1:7999", "tok-123")
    assert invalid is None
    out = capsys.readouterr()
    assert "tok-123" not in out.out + out.err


def test_voice_settings_for_is_none_when_not_set_up(tmp_path, capsys):
    d = _repo(tmp_path)
    assert cli._voice_settings_for(d) == (None, None)
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


def test_voice_settings_for_reports_a_malformed_voice_block_and_goes_on(tmp_path, capsys):
    d = _repo(tmp_path)
    (d / "config.json").write_text(json.dumps({"voice": "nope"}))
    assert cli._voice_settings_for(d) == (None, '"voice" in config.json must be an object')
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""  # the startup line prints it, once


def test_voice_startup_line_says_the_settings_are_invalid():
    assert cli._voice_startup_line(None, "bad url") == (
        "voice:               off — transcribe settings are invalid: bad url"
    )


def test_voice_startup_line_off_when_not_set_up():
    assert cli._voice_startup_line(None) == (
        "voice:               off — transcribe is not set up; run eyeball voice-setup"
    )


def test_voice_startup_line_names_the_url_and_status(monkeypatch):
    from eyeball import transcribe_client

    async def fake_probe(self):
        return "loading"

    monkeypatch.setattr(transcribe_client.TranscribeClient, "probe", fake_probe)
    line = cli._voice_startup_line(config.VoiceSettings("http://127.0.0.1:7390", "tok-123"))
    assert line == "voice:               on — transcribe at http://127.0.0.1:7390 (loading)"


class _StopServe(Exception):
    pass


def _serve_captured(tmp_path, monkeypatch, *extra):
    """Run cmd_serve up to the app factories, recording what each got."""
    from eyeball import api as api_mod
    from eyeball import preview_app as preview_mod

    d = tmp_path / ".eyeball"
    d.mkdir(exist_ok=True)
    store.init_db(config.db_path(d))
    monkeypatch.chdir(tmp_path)
    seen = {}
    original_create_app = api_mod.create_app

    def _wrapped_create_app(eyeball_dir, **kwargs):
        seen["dashboard"] = kwargs
        seen["app"] = original_create_app(eyeball_dir, **kwargs)
        return seen["app"]

    def _stop_at_preview(eyeball_dir, **kwargs):
        seen["previews"] = kwargs
        raise _StopServe

    monkeypatch.setattr(api_mod, "create_app", _wrapped_create_app)
    monkeypatch.setattr(preview_mod, "create_preview_app", _stop_at_preview)
    with pytest.raises(_StopServe):
        cli.main(_serve_args(*extra))
    return seen


def test_serve_starts_with_legacy_voice_block(tmp_path, monkeypatch, capsys):
    d = tmp_path / ".eyeball"
    d.mkdir()
    (d / "config.json").write_text(json.dumps({"voice": {
        "python": "/nonexistent/python", "model": "M", "device": "cpu",
        "compute_type": "int8", "language": "it",
    }}))
    seen = _serve_captured(tmp_path, monkeypatch, "--terminal", "--voice")
    assert seen["dashboard"]["voice"] is True
    assert seen["dashboard"]["voice_client"] is None  # no transcribe.json either
    out = capsys.readouterr().out
    note = ("config.json voice keys python, model, device, compute_type, language "
            "are ignored now; voice uses the transcribe service")
    assert out.count(note) == 1
    assert [line.split()[0] for line in out.splitlines() if note in line] == ["note:"]


def test_serve_starts_with_a_bad_transcribe_port(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from eyeball import api as api_mod

    d = tmp_path / ".eyeball"
    d.mkdir()
    (d / "config.json").write_text(json.dumps(
        {"voice": {"url": "http://127.0.0.1:99999", "token": "tok-123"}}))
    seen = _serve_captured(tmp_path, monkeypatch, "--terminal", "--voice")
    assert seen["dashboard"]["voice_client"] is None
    assert seen["dashboard"]["voice_settings_invalid"] is True
    with TestClient(seen["app"], base_url="http://localhost:7317",
                    headers={api_mod.DASHBOARD_HEADER: "1"}) as client:
        r = client.get("/api/config")
    assert r.status_code == 200
    assert r.json()["voice"] is False and r.json()["voice_status"] == "error"


def test_serve_passes_device_gate(tmp_path, monkeypatch):
    from eyeball import remoteauth
    from eyeball.machinegate import MachineGate

    seen = _serve_captured(tmp_path, monkeypatch, "--host", "0.0.0.0")
    gate = seen["dashboard"]["devices"]
    keyring = seen["dashboard"]["keyring"]
    machine = seen["dashboard"]["machine"]
    assert isinstance(gate, MachineGate)
    assert isinstance(keyring, remoteauth.Keyring)
    # One gate and one keyring, shared: an approval or a rotation made
    # through the dashboard holds on the preview origin too.
    assert seen["previews"]["devices"] is gate
    assert seen["previews"]["keyring"] is keyring
    assert keyring.token(remoteauth.OWNER) == machine.token() == Machine().token()
    assert seen["app"].state.terminal_lock.server_id == machine.id
    assert not (tmp_path / ".eyeball" / "remote_token").exists()


def test_serve_moves_the_repos_owner_devices_and_keeps_their_push_tokens(tmp_path, monkeypatch):
    """The import runs before the gate is built: the gate drops the push
    tokens of devices it cannot find."""
    from eyeball.devices import DeviceGate

    d = tmp_path / ".eyeball"
    d.mkdir()
    db = config.db_path(d)
    store.init_db(db)
    device = DeviceGate(db).check("owner", b"", "phone", "10.0.0.9").device["id"]
    conn = store.connect(db)
    try:
        store.add_push_token(conn, "ExponentPushToken[a]", device_id=device)
        conn.commit()
    finally:
        conn.close()
    seen = _serve_captured(tmp_path, monkeypatch, "--host", "0.0.0.0")
    assert [r["id"] for r in seen["dashboard"]["devices"].list()] == [device]
    conn = store.connect(db)
    try:
        assert conn.execute("SELECT device_id FROM push_tokens").fetchone()["device_id"] == device
    finally:
        conn.close()


def test_serve_on_loopback_has_no_device_gate(tmp_path, monkeypatch):
    seen = _serve_captured(tmp_path, monkeypatch)
    assert seen["dashboard"].get("devices") is None
    assert seen["previews"].get("devices") is None
    assert seen["dashboard"].get("keyring") is None
    assert seen["dashboard"].get("machine") is None
    assert seen["app"].state.terminal_lock is None
    assert not (termlock.config_dir() / "host.sqlite").exists()


def test_the_serve_help_says_where_the_tokens_live(capsys):
    cli.main(["serve", "--help"])
    out = capsys.readouterr().out
    assert "~/.config/eyeball/remote_token" in out
    assert ".eyeball/remote_token" not in out


@pytest.mark.parametrize("command", [["--help"], ["serve", "--help"]])
def test_the_help_shares_over_tailscale_and_not_with_every_network(capsys, command):
    cli.main(command)
    out = capsys.readouterr().out
    assert "eyeball serve --host tailscale --tester" in out
    assert "--host 0.0.0.0 --" not in out and "tailnet.ts.net" not in out


def test_init_prints_offer(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["init"]) == 0
    out = capsys.readouterr().out
    assert "nekocode/filetree-skill" in out
    assert out.index("nekocode/filetree-skill") < out.index("Next:")


def _fake_pairall(monkeypatch, result):
    from eyeball import hostservers, pairall

    entries = [hostservers.Entry("alpha", 7400, 1)]
    monkeypatch.setattr(hostservers, "live", lambda: entries)
    calls = {}

    def collect(got, fetch, host=None):
        calls["entries"], calls["fetch"], calls["host"] = got, fetch, host
        return result

    monkeypatch.setattr(pairall, "collect", collect)
    return calls


def test_pair_all_prints_link_and_skips(monkeypatch, capsys):
    from eyeball import pairall

    result = {
        "host": "devbox.ts.net",
        "servers": [{"repo": "alpha", "port": 7400, "secure": True, "token": "T", "pair": "P"}],
        "skipped": [{"repo": "beta", "port": 7402, "reason": "device approval is off"}],
    }
    calls = _fake_pairall(monkeypatch, result)
    assert cli.main(["pair-all", "--host", "devbox.ts.net"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "alpha  :7400"
    assert out[1] == "beta  :7402  skipped — device approval is off"
    assert out[-1] == pairall.link(result)
    assert calls["host"] == "devbox.ts.net" and calls["fetch"] is pairall.loopback_fetch


def test_pair_all_without_common_host_exits_1(monkeypatch, capsys):
    _fake_pairall(monkeypatch, {
        "host": None,
        "servers": [{"repo": "alpha", "port": 7400, "secure": True, "token": "T", "pair": "P"}],
        "skipped": [],
    })
    assert cli.main(["pair-all"]) == 1
    captured = capsys.readouterr()
    assert "--host" in captured.err
    assert "eyeball://" not in captured.out


def test_pair_all_with_nothing_included_exits_1(monkeypatch, capsys):
    _fake_pairall(monkeypatch, {
        "host": None,
        "servers": [],
        "skipped": [{"repo": "alpha", "port": 7400, "reason": "not answering"}],
    })
    assert cli.main(["pair-all"]) == 1
    captured = capsys.readouterr()
    assert "alpha  :7400  skipped — not answering" in captured.out
    assert "eyeball://" not in captured.out


def test_pair_all_is_in_the_overview(capsys):
    cli.main(["--help"])
    assert "pair-all" in capsys.readouterr().out


# -- --host tailscale ------------------------------------------------------


def test_on_tailscale_only_loopback_is_bound_at_the_start():
    assert cli._listeners(cli.TAILSCALE, 7317, 7318, None) == [
        cli.Listener("dashboard", "127.0.0.1", 7317, False),
        cli.Listener("previews", "127.0.0.1", 7318, False),
    ]


@pytest.mark.parametrize("tls", [False, True])
def test_the_tailscale_side_is_the_same_two_ports(tls):
    assert cli._tailnet_listeners("100.64.0.7", 7317, 7318, tls) == [
        cli.Listener("dashboard", "100.64.0.7", 7317, tls),
        cli.Listener("previews", "100.64.0.7", 7318, tls),
    ]


def test_on_tailscale_the_window_opens_on_loopback():
    assert cli._window_url(cli.TAILSCALE, 7317, False) == "http://127.0.0.1:7317"
    assert cli._window_url(cli.TAILSCALE, 7317, True) == "http://127.0.0.1:7317"


def test_tailscale_waits_for_nothing_and_needs_a_sign_in(tmp_path):
    assert not cli.needs_tailnet(cli.TAILSCALE, False)
    assert not cli.needs_tailnet(cli.TAILSCALE, True)
    assert not cli.is_loopback(cli.TAILSCALE)
    assert cli._machine_for(cli.TAILSCALE, tmp_path) is not None


def test_on_tailscale_the_name_or_the_address_is_shown():
    names = ["my-box.example.ts.net"]
    assert cli._shown_host(cli.TAILSCALE, [], "100.64.0.7") == "100.64.0.7"
    assert cli._shown_host(cli.TAILSCALE, names, "100.64.0.7") == names[0]
    assert cli._shown_host(cli.TAILSCALE, [], None) == "127.0.0.1"


@pytest.fixture
def interfaces(monkeypatch):
    """The machine's network interfaces, as the kernel tells them: name ->
    address, or None for one without. Those in `gone` vanish once listed."""
    found, gone = {}, set()

    def ioctl(fd, request, ifreq):
        name = ifreq[:16].rstrip(b"\0").decode()
        if name in gone:
            raise OSError(errno.ENODEV, "No such device")
        if found[name] is None:
            raise OSError(errno.EADDRNOTAVAIL, "Cannot assign requested address")
        return ifreq[:20] + socket.inet_aton(found[name]) + ifreq[24:]

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(socket, "if_nameindex", lambda: list(enumerate(found, 1)))
    monkeypatch.setattr(fcntl, "ioctl", ioctl)
    return found, gone


@pytest.mark.parametrize("found,address", [
    ({}, None),
    ({"lo": "127.0.0.1", "ppp0": "100.64.0.9"}, None),  # a carrier's, not Tailscale's
    ({"wwan0": "100.64.0.9"}, None),
    ({"my-tailscale0": "100.64.0.9"}, None),
    ({"tailscale0": "100.64.0.7"}, "100.64.0.7"),
    ({"ppp0": "100.64.0.9", "tailscale0": "100.64.0.7"}, "100.64.0.7"),
    ({"tailscale0": "192.168.1.5"}, None),
    ({"tailscale0": None}, None),
    ({"tailscale0": None, "tailscale1": "100.64.0.7"}, "100.64.0.7"),
])
def test_only_tailscales_own_interface_has_its_address(interfaces, found, address):
    interfaces[0].update(found)
    assert cli.tailscale_address() == address


def test_an_interface_that_vanishes_meanwhile_has_no_address(interfaces):
    found, gone = interfaces
    found["tailscale0"] = "100.64.0.7"
    gone.add("tailscale0")
    assert cli.tailscale_address() is None


def test_interfaces_that_cannot_be_read_are_no_error(interfaces, monkeypatch):
    def refuse(*_):
        raise OSError(errno.EMFILE, "Too many open files")

    interfaces[0]["tailscale0"] = "100.64.0.7"
    with monkeypatch.context() as m:
        m.setattr(socket, "socket", refuse)
        assert cli.tailscale_address() is None
    monkeypatch.setattr(socket, "if_nameindex", refuse)
    assert cli.tailscale_address() is None


def test_no_test_can_find_this_computers_own_address():
    """Neither in this process nor in one that a test starts and gives no
    stand-in: a server would really listen there."""
    assert cli.tailscale_address() is None
    # The names too: a computer without Tailscale would hide a missing guard.
    assert socket.if_nameindex.__name__ == "without_tailscale"
    started = subprocess.run(
        [sys.executable, "-c", "import socket; print(socket.if_nameindex.__name__)"],
        check=True, capture_output=True, text=True)
    assert started.stdout.strip() == "without_tailscale"


def test_other_systems_have_no_check_for_the_interface_yet(interfaces, monkeypatch):
    interfaces[0]["tailscale0"] = "100.64.0.7"
    monkeypatch.setattr(sys, "platform", "darwin")
    assert cli.tailscale_address() is None


def _tailscale_serve(tmp_path, address, *extra, patch=None):
    """A real `serve --host tailscale` where `address` is the Tailscale one,
    or where `patch`, a statement, says what is found. The caller ends it."""
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    ports = _free_ports()
    program = (
        "import sys; from eyeball import cli; "
        + (patch or f"cli.tailscale_address = lambda: {address!r}")
        + "; sys.exit(cli.main(sys.argv[1:]))"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", program,
         *_serve_args("--host", "tailscale", "--port", str(ports[0]),
                      "--preview-port", str(ports[1]), *extra)],
        cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    return proc, ports


def _put_away(proc):
    """For a test's `finally`: end it, if it still runs, and close its pipes."""
    with proc:
        proc.kill()


def _finish(proc):
    """What it printed, once it has ended; killed if it does not."""
    try:
        return proc.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        raise AssertionError(f"serve did not exit; stdout={out!r} stderr={err!r}") from None


def _from_tailscale(port, path, headers=None):
    """A response read as another device would. The source address matters: a
    client on 127.0.0.1 is the owner without a token."""
    conn = http.client.HTTPConnection(
        "127.0.0.2", port, timeout=10, source_address=("127.0.0.4", 0))
    deadline = time.monotonic() + 10
    while True:
        try:
            conn.request("GET", path, headers=headers or {})
            return conn, conn.getresponse()
        except ConnectionRefusedError:
            conn.close()
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def test_serve_on_tailscale_answers_there_and_here_and_stops_on_one_ctrl_c(tmp_path):
    proc, (port, preview_port) = _tailscale_serve(tmp_path, "127.0.0.2")
    stream = None
    try:
        _wait_until_serving(proc, tmp_path, port, preview_port)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/config", timeout=5) as r:
            assert json.loads(r.read())["role"] == "owner"
        for one in (port, preview_port):  # both ask who it is
            conn, answer = _from_tailscale(one, "/api/config" if one == port else "/p/999/1")
            assert answer.status in (303, 401, 403), answer.status
            conn.close()
        # Nothing else of this machine answers.
        for one in (port, preview_port):
            with pytest.raises(ConnectionRefusedError):
                socket.create_connection(("127.0.0.3", one), timeout=2)

        token = Machine().token()
        cookie = f"{remoteauth.COOKIE}={token}"
        conn, waiting = _from_tailscale(port, "/api/config", {"cookie": cookie})
        assert waiting.status == 403
        cookie += f"; {remoteauth.DEVICE_COOKIE}={waiting.headers['x-eyeball-device']}"
        conn.close()
        gate = MachineGate(Machine(), config.db_path(tmp_path / ".eyeball"))
        gate.allow(gate.list()[0]["id"], "Test phone")
        stream, events = _from_tailscale(port, "/api/events", {"cookie": cookie})
        assert events.status == 200 and events.readline()

        proc.send_signal(signal.SIGINT)
        out, err = _finish(proc)
    finally:
        if stream is not None:
            stream.close()
        _put_away(proc)
    assert proc.returncode == 0, err
    assert "Traceback" not in err and "ERROR" not in err, err
    assert "on this computer and over Tailscale (127.0.0.2)" in out
    for host in ("127.0.0.1", "127.0.0.2"):
        for one in (port, preview_port):
            with socket.socket() as again:
                again.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                again.bind((host, one))


STOPS = [signal.SIGINT, signal.SIGTERM]


@pytest.mark.parametrize("sig", STOPS)
def test_a_stop_before_the_servers_listen_for_it_is_not_lost(tmp_path, sig):
    """Whoever reads the registry can send one from the moment serve is in it."""
    proc, ports = _tailscale_serve(tmp_path, None, patch=(
        "cli.tailscale_address = lambda: None; "
        "import os; from eyeball import hostservers as h; real = h.register; "
        f"h.register = lambda *a, **k: (real(*a, **k), os.kill(os.getpid(), {int(sig)}))"))
    try:
        out, err = _finish(proc)
    finally:
        _put_away(proc)
    assert proc.returncode == 0 and "Traceback" not in err and "ERROR" not in err, err
    assert "Eyeball dashboard on" in out and "could not start" not in err
    for one in ports:
        with socket.socket() as again:
            again.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            again.bind(("127.0.0.1", one))


@pytest.mark.parametrize("sig", STOPS)
def test_a_second_stop_while_tailscale_closes_ends_cleanly_too(tmp_path, sig):
    """Loopback is gone by then, and with it the handlers of its servers."""
    proc, (port, preview_port) = _tailscale_serve(tmp_path, "127.0.0.2")
    try:
        _wait_until_serving(proc, tmp_path, port, preview_port)
        gate = MachineGate(Machine(), config.db_path(tmp_path / ".eyeball"))
        with _unfinished_request(port, gate, "POST", "/api/push/tokens"):
            proc.send_signal(sig)
            _wait_until_gone(port)
            assert proc.poll() is None  # else this is not the wait it is about
            proc.send_signal(sig)
            _, err = _finish(proc)
    finally:
        _put_away(proc)
    # uvicorn logs the request it gave up, with a traceback.
    assert proc.returncode == 0 and "KeyboardInterrupt" not in err, err


def _wait_until_gone(port, timeout=4.0):
    """Until the servers on loopback have ended; less than the grace on Tailscale."""
    deadline = time.monotonic() + timeout
    while _wait_until_listening(port, timeout=0.01):
        assert time.monotonic() < deadline, "loopback did not stop"
        time.sleep(0.02)
    time.sleep(0.5)  # they stop listening first, and end a moment later


@contextmanager
def _unfinished_request(port, gate, method, path):
    """From an approved device on the Tailscale side, one whose body never
    comes: it holds up a server that is told to stop."""
    cookie = f"{remoteauth.COOKIE}={Machine().token()}"
    conn, waiting = _from_tailscale(port, "/api/config", {"cookie": cookie})
    cookie += f"; {remoteauth.DEVICE_COOKIE}={waiting.headers['x-eyeball-device']}"
    conn.close()
    gate.allow(gate.list()[0]["id"], "Test phone")
    with socket.create_connection(
            ("127.0.0.2", port), timeout=5, source_address=("127.0.0.4", 0)) as sock:
        sock.sendall(f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.2:{port}\r\nCookie: {cookie}\r\n"
                     "X-Eyeball-Dashboard: 1\r\nContent-Type: application/json\r\n"
                     "Content-Length: 100\r\n\r\n{".encode())
        time.sleep(0.3)  # for the server to begin with it
        yield


def test_serve_on_tailscale_works_here_while_tailscale_is_off(tmp_path):
    proc, (port, preview_port) = _tailscale_serve(tmp_path, None)
    try:
        _wait_until_serving(proc, tmp_path, port, preview_port)
        for one in (port, preview_port):
            with pytest.raises(ConnectionRefusedError):
                socket.create_connection(("127.0.0.2", one), timeout=2)
        proc.send_signal(signal.SIGTERM)
        out, err = _finish(proc)
    finally:
        _put_away(proc)
    assert proc.returncode == 0, err
    assert f"Eyeball dashboard on http://127.0.0.1:{port}" in out
    assert "Tailscale is not connected; other devices can reach this once it is" in out
    assert "/login?" not in out  # no address that another device could open


def test_serve_on_tailscale_never_opens_a_carriers_address(tmp_path):
    """One in Tailscale's range, on the way out, but on another interface."""
    proc, (port, preview_port) = _tailscale_serve(tmp_path, None, patch=(
        "import socket; socket.if_nameindex = lambda: [(1, 'ppp0')]; "
        "cli._tailnet_address = lambda: '127.0.0.2'"))
    try:
        _wait_until_serving(proc, tmp_path, port, preview_port)
        for one in (port, preview_port):
            with pytest.raises(ConnectionRefusedError):
                socket.create_connection(("127.0.0.2", one), timeout=2)
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/phone-link", headers={"X-Eyeball-Dashboard": "1"})
        with urllib.request.urlopen(request, timeout=5) as r:
            assert json.loads(r.read())["hosts"] == []
        proc.send_signal(signal.SIGTERM)
        out, err = _finish(proc)
    finally:
        _put_away(proc)
    assert proc.returncode == 0, err
    assert "Tailscale is not connected" in out and "127.0.0.2" not in out + err


@pytest.fixture
def start_messages(tmp_path, monkeypatch, capsys):
    """What `serve --host tailscale` prints as it starts, on a terminal or not."""
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    monkeypatch.chdir(tmp_path)

    def start(address, *extra, terminal=True):
        monkeypatch.setattr(cli, "tailscale_address", address)
        monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal)
        port, preview_port = _free_ports()
        _serve_until_bind_fails(
            port, "--preview-port", str(preview_port), "--host", "tailscale", *extra)
        return capsys.readouterr().out

    return start


LEFT_OUT = "login links are left out"


def test_login_links_left_out_without_tailscale_are_said_to_be(start_messages):
    out = start_messages(lambda: None, "--tester", "--probe")
    assert LEFT_OUT in out and "/login?" not in out
    assert Machine().token() not in out


def test_the_left_out_links_are_said_only_where_there_would_be_some(start_messages):
    # In a log, the owner's link is never written: only the others are left out.
    out = start_messages(lambda: None, terminal=False)
    assert LEFT_OUT not in out and "not written to this log" in out
    out = start_messages(lambda: None, "--tester", terminal=False)
    assert LEFT_OUT in out and Machine().token() not in out


@pytest.mark.parametrize("address,extra", [
    ("100.64.0.7", ()), (None, ("--allowed-host", "my-box.example.ts.net"))])
def test_login_links_that_can_be_given_are(start_messages, address, extra):
    out = start_messages(lambda: address, *extra)
    assert LEFT_OUT not in out
    assert f"http://{extra[-1] if extra else address}:" in out and "/login?token=" in out


@pytest.mark.parametrize("first,then", [("100.64.0.7", None), (None, "100.64.0.7")])
def test_the_start_messages_agree_while_tailscale_comes_or_goes(start_messages, first, then):
    found = [first]
    out = start_messages(lambda: found.pop() if found else then)
    assert ("Tailscale is not connected" in out) is (first is None)
    assert (LEFT_OUT in out) is (first is None)
    assert ("100.64.0.7" in out) is (first is not None)
    assert "/login?token=" not in out or "http://100.64.0.7:" in out


def test_a_busy_port_is_looked_for_on_loopback_on_tailscale(tmp_path, monkeypatch):
    asked = []

    class Stop(Exception):
        pass

    def choose(host, *_, **__):
        asked.append(host)
        raise Stop

    (tmp_path / ".eyeball").mkdir()
    (tmp_path / ".eyeball" / "config.json").write_text("{}")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_choose_ports", choose)
    with pytest.raises(Stop):
        cli.main(_serve_args("--host", "tailscale"))
    assert asked == ["127.0.0.1"]
