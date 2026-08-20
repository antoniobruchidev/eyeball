"""The owned browser window: an app-mode Chromium whose lifetime is serve's.

The profile is dedicated (never the user's daily browser) for two reasons
stated in the spec: no user cookies exist in the screener's reach, and
process exit is a truthful close signal — a shared profile would hand the
window to an existing Chrome and lie about lifetime.

The CDP endpoint is a local escalation surface on the same footing as the
README's curl paragraph: loopback-only, random unpublished port, granting
nothing a local shell does not already have.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path

BROWSERS = ("google-chrome", "google-chrome-stable",
            "chromium", "chromium-browser")


def find_browser() -> str | None:
    for name in BROWSERS:
        found = shutil.which(name)
        if found:
            return found
    return None


def have_display() -> bool:
    if sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _argv(browser: str, url: str, profile_dir, cdp_port: int) -> list[str]:
    """A normal, tabbed window — not --app mode.

    App mode has no tab strip, so pages the screener opens over CDP landed
    as detached windows. A plain window with the dashboard as its first tab
    keeps everything the screener does visible as tabs beside the queue,
    which is the point of screening on the human's own screen.
    """
    return [
        browser,
        f"--user-data-dir={profile_dir}",
        f"--remote-debugging-port={cdp_port}",
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
        url,
    ]


class BrowserWindow:
    def __init__(self, profile_dir: Path):
        self.profile_dir = Path(profile_dir)
        self.cdp_endpoint: str | None = None
        self._proc: subprocess.Popen | None = None

    def launch(self, url: str, *, command: list[str] | None = None) -> str | None:
        """Open the window. Returns None on success, or the reason it cannot.

        The reason is a sentence for the serve banner, not an exception:
        no window is the ordinary state of an SSH session, and serve must
        fall back to print-the-URL with a note, never fail.
        """
        if not have_display():
            return "no display found, so the window stays closed"
        browser = command[0] if command else find_browser()
        if browser is None:
            return "no Chromium-family browser found on PATH"
        port = free_port()
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        argv = list(command) if command else _argv(
            browser, url, self.profile_dir, port
        )
        try:
            self._proc = subprocess.Popen(
                argv,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            return f"could not launch the browser: {exc}"
        self.cdp_endpoint = f"http://127.0.0.1:{port}"
        return None

    async def wait(self) -> None:
        """Return when the browser process exits. Runs the blocking wait in
        a thread so the event loop keeps serving while it watches."""
        import asyncio
        if self._proc is None:
            return
        await asyncio.get_running_loop().run_in_executor(None, self._proc.wait)

    def close(self) -> None:
        if self._proc is None or self._proc.poll() is not None:
            return
        self._proc.terminate()
        # Grace, then force — in a helper thread so shutdown never blocks
        # on a hung browser.
        def _force(proc=self._proc):
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        threading.Thread(target=_force, daemon=True).start()
