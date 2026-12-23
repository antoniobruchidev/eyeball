"""How the guided setup asks the repo manager: over loopback, where it is the
owner, through the same routes as the manager's page."""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable

from ..access import DASHBOARD_HEADER
from ..pairall import _OPENER  # no proxy, no redirect

_CHANGE_SECONDS = 120.0  # as long as the page waits: a change may stop a repo first
_POLL_SECONDS = 0.5


class ApiError(Exception):
    """A refusal, or status 0 when no manager answered. `detail` can be shown to
    the person; `body` has what else came with it, such as `sessions`."""

    def __init__(self, status: int, detail: str, body: dict):
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.body = body


class ManagerApi:
    def __init__(self, port: int):
        self.port = port

    @property
    def page(self) -> str:
        """Its address on this computer."""
        return f"http://127.0.0.1:{self.port}"

    def call(self, method: str, path: str, body: dict | None = None,
             timeout: float | None = None) -> dict:
        return self._call(method, path, body, timeout or _CHANGE_SECONDS)

    def wait_for(self, done: Callable[[dict], bool], seconds: float) -> dict | None:
        """Polls the list of repos until `done` says yes to it, and gives that
        list; None when the time is up. A manager that restarts meanwhile
        doesn't answer for a while, so an error only means to ask again."""
        deadline = time.monotonic() + seconds
        while True:
            left = deadline - time.monotonic()
            try:
                listed = self._call("GET", "/api/repos", None, max(left, 1.0))
            except ApiError:
                listed = None
            if listed is not None and done(listed):
                return listed
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            time.sleep(min(_POLL_SECONDS, left))

    def _call(self, method: str, path: str, body: dict | None, timeout: float) -> dict:
        headers = {DASHBOARD_HEADER: "1"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method, headers=headers,
            data=None if body is None else json.dumps(body).encode())
        try:
            try:
                with _OPENER.open(request, timeout=timeout) as answer:
                    status, raw = answer.status, answer.read()
            except urllib.error.HTTPError as refusal:
                with refusal:
                    status, raw = refusal.code, refusal.read()
        except (OSError, http.client.HTTPException) as error:
            raise ApiError(0, f"the manager is not answering on port {self.port}", {}) from error
        found = _json(raw)
        if not 200 <= status < 300:
            found = found or {}
            detail = found.get("detail") or f"the manager answered with error {status}"
            raise ApiError(status, str(detail), found)
        if found is None:
            raise ApiError(
                status, f"what answers on port {self.port} is not the Eyeball manager", {})
        return found


def _json(raw: bytes) -> dict | None:
    """The object in an answer, {} for an empty one, None if it is not one."""
    try:
        found = json.loads(raw or b"{}")
    except ValueError:
        return None
    return found if isinstance(found, dict) else None
