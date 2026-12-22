"""Buzz the owner's phone through Expo's push service.

A push says only *that* something happened and on which server: the title
names the project, `data` carries the server id and the kind, and there is
no body. The phone fetches the reply or notice itself over the authenticated
API, so nothing an agent wrote ever passes through Expo or the lock screen.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import logging
import threading
import urllib.error
import urllib.request
from pathlib import Path

from . import config, hostservers, store

logger = logging.getLogger("eyeball")

EXPO_URL = "https://exp.host/--/api/v2/push/send"
_CHUNK = 100  # Expo's per-request message limit
_TIMEOUT_SECONDS = 10
# Expo unreachable, slow or hanging up: routine on a laptop, so one warning
# line. Anything else is a bug in eyeball and keeps its traceback.
_NETWORK_ERRORS = (
    urllib.error.URLError,
    TimeoutError,
    ConnectionError,
    http.client.HTTPException,
)

_TITLES = {
    "reply": "Reply from {project}",
    "permission": "Permission asked from {project}",
    "device": "Device waiting at {project}",
    "message": "Message from {project}",
    "file": "File from {project}",
    "lockout": "Device locked out at {project}",
}


def messages(tokens: list[str], kind: str, project: str, server_id: str) -> list[dict]:
    title = _TITLES[kind].format(project=project)
    return [
        {
            "to": token,
            "title": title,
            "data": {"server": server_id, "kind": kind},
            "sound": "default",
        }
        for token in tokens
    ]


def _post_json(url: str, payload: list[dict]) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"accept": "application/json", "content-type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
        return json.loads(response.read())


def send(msgs: list[dict], post=_post_json) -> list[str]:
    """Post to Expo in chunks; return the tokens Expo says are no longer registered."""
    dead: list[str] = []
    for start in range(0, len(msgs), _CHUNK):
        chunk = msgs[start : start + _CHUNK]
        tickets = post(EXPO_URL, chunk).get("data") or []
        # Tickets come back in the order the messages went out.
        for msg, ticket in zip(chunk, tickets):
            if (
                isinstance(ticket, dict)
                and ticket.get("status") == "error"
                and (ticket.get("details") or {}).get("error") == "DeviceNotRegistered"
            ):
                dead.append(msg["to"])
    return dead


class Pusher:
    """Sends pushes off the request path. Every failure is logged and swallowed:
    a phone that cannot be buzzed must never fail the reply that triggered it."""

    def __init__(self, eyeball_dir: Path, post=_post_json):
        self._eyeball_dir = Path(eyeball_dir)
        self._post = post
        # Strong references, or the event loop may collect a running task.
        self._pending: set[asyncio.Task] = set()
        # The app's loop, bound at startup and remembered from any call
        # made on it. A sync route runs on a worker thread with no running
        # loop of its own, and its buzz must still go out.
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def notify(self, kind: str) -> None:
        """Callable from the loop or from any thread; never raises."""
        try:
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is not None:
                self._loop = running
                self._schedule(kind)
                return
            loop = self._loop
            if loop is not None and loop.is_running() and not loop.is_closed():
                loop.call_soon_threadsafe(self._schedule, kind)
                return
            # No loop to hand it to (a script, or a loop already gone):
            # a short-lived thread still keeps it off the caller's path.
            threading.Thread(
                target=self._send_logged, args=(kind,), daemon=True,
                name="eyeball-push",
            ).start()
        except Exception:
            logger.exception("could not schedule a %s push", kind)

    def _schedule(self, kind: str) -> None:
        try:
            task = asyncio.get_running_loop().create_task(self._send_in_background(kind))
        except Exception:
            logger.exception("could not schedule a %s push", kind)
            return
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    def _send_logged(self, kind: str) -> None:
        try:
            self._send(kind)
        except _NETWORK_ERRORS as exc:
            logger.warning("could not send a %s push: %s", kind, _reason(exc))
        except Exception:
            logger.exception("could not send a %s push", kind)

    async def _send_in_background(self, kind: str) -> None:
        try:
            await asyncio.to_thread(self._send, kind)
        except _NETWORK_ERRORS as exc:
            logger.warning("could not send a %s push: %s", kind, _reason(exc))
        except Exception:
            logger.exception("could not send a %s push", kind)

    def _send(self, kind: str) -> None:
        conn = store.connect(config.db_path(self._eyeball_dir))
        try:
            tokens = store.push_tokens(conn)
            if not tokens:
                return
            msgs = messages(
                tokens,
                kind,
                config.project_name(self._eyeball_dir),
                config.server_id(self._eyeball_dir),
            )
            for token in send(msgs, post=self._post):
                store.remove_push_token(conn, token)
        finally:
            conn.close()


def notify_machine(
    repo_dirs: list[Path], kind: str, owners: set[str], post=_post_json
) -> None:
    """Buzz every phone registered with any of these repo folders, once each.

    `owners` are the ids of the machine's owner devices. A repo that has not
    run since a phone was forgotten still holds its push token: that phone is
    skipped. A token from before devices existed names none, and is kept.

    For the repo manager, which has no phones of its own. The message comes
    from the first repo that knows the phone and has Buzz on, so the app can
    open it. The databases are only read: a token Expo no longer knows is left
    for its repo's own server to drop. Takes as long as the network does and
    never raises: call it off the request path.
    """
    live = {entry.path for entry in hostservers.live()}
    waiting: dict[str, dict] = {}
    for folder in repo_dirs:
        try:
            found = _repo_messages(
                Path(folder) / config.DIRNAME, kind, owners, live=str(folder) in live
            )
        except (OSError, ValueError, store.DatabaseError) as exc:
            logger.warning("could not read the phones of %s: %s", folder, exc)
            continue
        for msg in found:
            waiting.setdefault(msg["to"], msg)
    try:
        send(list(waiting.values()), post=post)
    except _NETWORK_ERRORS as exc:
        logger.warning("could not send a %s push: %s", kind, _reason(exc))
    except Exception:
        logger.exception("could not send a %s push", kind)


def _repo_messages(
    eyeball_dir: Path, kind: str, owners: set[str], live: bool
) -> list[dict]:
    db = config.db_path(eyeball_dir)
    if not db.is_file() or not config.load(eyeball_dir)["buzz"]:
        return []
    server_id = config.known_server_id(eyeball_dir)
    if server_id is None:
        return []  # no phone has ever connected to it
    claims = store.peek(db, store.push_claims, live)
    tokens = [token for token, device in claims if device is None or device in owners]
    return messages(tokens, kind, config.project_name(eyeball_dir), server_id)


def _reason(exc: BaseException) -> str:
    # URLError wraps the socket error; its own str adds "<urlopen error ...>".
    if isinstance(exc, urllib.error.URLError) and not isinstance(exc, urllib.error.HTTPError):
        return str(exc.reason)
    return str(exc) or type(exc).__name__
