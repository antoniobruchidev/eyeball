"""The links that pair a phone with this whole computer.

`computer_link` leads to the repo manager, which tells the app its repos.
`link` is for a computer without one, and names every running server: the
host asks each running sibling (found through `hostservers`) for its
phone link over loopback, where it is the owner, and packs the answers
into a single `eyeball://connect` URL the phone scans once. Only the host
produces this: it holds every server's owner token.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from typing import Callable
from urllib.parse import quote

from .hostservers import Entry

LOOPBACK_ONLY = "listens on this machine only"
NO_DEVICE_GATE = "device approval is off"
NOT_ANSWERING = "not answering"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a 3xx becomes an HTTPError; the token stays on loopback


# Loopback only: never route through an environment proxy, never follow a redirect.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def loopback_fetch(
    port: int, timeout: float = 5.0, path: str = "/api/phone-link"
) -> tuple[int, dict]:
    """GET `path` from a sibling over loopback: (status, json body)."""
    from .api import DASHBOARD_HEADER  # api imports this module

    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        headers={DASHBOARD_HEADER: "1"},
    )
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        with exc:
            try:
                body = json.loads(exc.read() or b"{}")
            except ValueError:
                body = {}
        return exc.code, body if isinstance(body, dict) else {}


def collect(
    entries: list[Entry],
    fetch: Callable[[int], tuple[int, dict]],
    host: str | None = None,
) -> dict:
    """Ask each entry for its phone link; include the pairable ones."""
    servers: list[dict] = []
    skipped: list[dict] = []
    host_lists: list[list[str]] = []
    for entry in entries:
        try:
            status, body = fetch(entry.port)
        except Exception:
            status, body = None, None
        reason = None
        if status == 409:
            reason = LOOPBACK_ONLY
        elif (
            status != 200
            or not isinstance(body, dict)
            or not isinstance(body.get("token"), str)
            or not isinstance(body.get("pair", ""), str)
        ):
            reason = NOT_ANSWERING
        elif not body.get("pair"):
            reason = NO_DEVICE_GATE
        if reason is not None:
            skipped.append({"repo": entry.repo, "port": entry.port, "reason": reason})
            continue
        servers.append({
            "repo": entry.repo,
            "port": entry.port,
            "secure": bool(body.get("secure")),
            "token": body["token"],
            "pair": body["pair"],
        })
        hosts = body.get("hosts")
        host_lists.append([h for h in hosts if isinstance(h, str)] if isinstance(hosts, list) else [])
    if not host:
        host = None
        if host_lists:
            host = next(
                (name for name in host_lists[0] if all(name in hl for hl in host_lists[1:])),
                None,
            )
    return {"host": host, "servers": servers, "skipped": skipped}


def link(result: dict) -> str:
    """The eyeball://connect URL carrying every included server."""
    return _connect(result["host"], "all", result["servers"])


def computer_link(host: str, port: int, secure: bool, token: str, pair: str) -> str:
    """The eyeball://connect URL for the repo manager at `host`. It names no
    repo, so it works before there is one."""
    manager = {"port": port, "secure": secure, "token": token, "pair": pair}
    return _connect(host, "manager", manager)


def _connect(host: str, name: str, value: list | dict) -> str:
    packed = json.dumps(value, separators=(",", ":")).encode()
    encoded = base64.urlsafe_b64encode(packed).decode().rstrip("=")
    return f"eyeball://connect?host={quote(host, safe='')}&{name}={encoded}"
