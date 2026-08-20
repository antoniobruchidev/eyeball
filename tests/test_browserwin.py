import asyncio
import subprocess
import sys
import time

import pytest

from eyeball import browserwin

# A stand-in "browser": lives until killed, exits on SIGTERM.
FAKE = [sys.executable, "-c",
        "import signal, time; signal.signal(signal.SIGTERM, "
        "lambda *a: exit(0)); time.sleep(600)"]

SHORT = [sys.executable, "-c", "pass"]  # exits immediately


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_launch_records_a_cdp_endpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(browserwin, "have_display", lambda: True)
    win = browserwin.BrowserWindow(tmp_path / "profile")
    reason = win.launch("http://127.0.0.1:7317", command=FAKE)
    try:
        assert reason is None
        assert win.cdp_endpoint.startswith("http://127.0.0.1:")
    finally:
        win.close()
        # Ensure the daemon thread in close() finishes and process is fully reaped
        if win._proc is not None:
            # Wait for daemon thread to complete (max 5 seconds for grace + force)
            for _ in range(50):
                if win._proc.poll() is not None:
                    break
                time.sleep(0.1)
            # If still running, kill it
            if win._proc.poll() is None:
                win._proc.kill()
                win._proc.wait(timeout=1)


def test_wait_returns_when_the_browser_exits(tmp_path, monkeypatch):
    monkeypatch.setattr(browserwin, "have_display", lambda: True)
    win = browserwin.BrowserWindow(tmp_path / "profile")
    win.launch("http://127.0.0.1:7317", command=SHORT)

    async def go():
        await asyncio.wait_for(win.wait(), timeout=5)

    _run(go())
    # SHORT process should already be exited, but ensure it's reaped
    if win._proc is not None and win._proc.poll() is None:
        win._proc.kill()
        win._proc.wait(timeout=1)


def test_close_terminates_the_process(tmp_path, monkeypatch):
    monkeypatch.setattr(browserwin, "have_display", lambda: True)
    win = browserwin.BrowserWindow(tmp_path / "profile")
    win.launch("http://127.0.0.1:7317", command=FAKE)
    win.close()

    async def go():
        await asyncio.wait_for(win.wait(), timeout=5)

    _run(go())
    # Ensure the daemon thread in close() finishes and process is fully reaped
    if win._proc is not None:
        # Wait for daemon thread to complete (max 5 seconds for grace + force)
        for _ in range(50):
            if win._proc.poll() is not None:
                break
            time.sleep(0.1)
        # If still running, kill it
        if win._proc.poll() is None:
            win._proc.kill()
            win._proc.wait(timeout=1)


def test_launch_without_a_browser_reports_why(tmp_path, monkeypatch):
    monkeypatch.setattr(browserwin, "find_browser", lambda: None)
    monkeypatch.setattr(browserwin, "have_display", lambda: True)
    win = browserwin.BrowserWindow(tmp_path / "profile")
    reason = win.launch("http://127.0.0.1:7317")
    assert reason is not None and "browser" in reason.lower()


def test_launch_without_a_display_reports_why(tmp_path, monkeypatch):
    monkeypatch.setattr(browserwin, "have_display", lambda: False)
    win = browserwin.BrowserWindow(tmp_path / "profile")
    reason = win.launch("http://127.0.0.1:7317")
    assert reason is not None and "display" in reason.lower()


def test_argv_opens_a_normal_tabbed_window(tmp_path):
    # --app mode has no tab strip, so CDP-opened screener pages landed as
    # detached windows. A normal window with the dashboard as its first
    # tab lets the screener open task tabs beside it, on the screen the
    # human is watching.
    argv = browserwin._argv("chrome-bin", "http://127.0.0.1:7317", tmp_path, 9229)
    assert argv[0] == "chrome-bin"
    assert argv[-1] == "http://127.0.0.1:7317"
    assert not any(a.startswith("--app") for a in argv)
    assert f"--user-data-dir={tmp_path}" in argv
    assert "--remote-debugging-port=9229" in argv
