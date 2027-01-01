"""Buzz the owner's phone through Expo's push service.

A push says only *that* something happened and on which server: the title
names the project (or the computer, when its repo manager speaks), `data`
carries that one's id and the kind, and there is no body. The phone fetches
the reply or notice itself over the authenticated API, so nothing an agent
wrote ever passes through Expo or the lock screen.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import logging
import re
import socket
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from . import config, hostservers, store
from .machine import Machine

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
    """Post to Expo in chunks; return the tokens Expo says are no longer registered.

    Any other refusal is logged, each reason once: the phone stays silent and nothing else would say why.
    """
    dead: list[str] = []
    refused: set[str] = set()
    for start in range(0, len(msgs), _CHUNK):
        chunk = msgs[start : start + _CHUNK]
        tickets = post(EXPO_URL, chunk).get("data") or []
        # Tickets come back in the order the messages went out.
        for msg, ticket in zip(chunk, tickets):
            if not isinstance(ticket, dict) or ticket.get("status") != "error":
                continue
            error = _refusal(ticket)
            if error == "DeviceNotRegistered":
                dead.append(msg["to"])
            else:
                refused.add(error)
    for error in sorted(refused):
        logger.warning("Expo refused to buzz a phone: %s", error)
    return dead


def _refusal(ticket: dict) -> str:
    """Expo's one-word reason. Its message is left out: it can hold the phone's token."""
    details = ticket.get("details")
    error = details.get("error") if isinstance(details, dict) else None
    return error if isinstance(error, str) and re.fullmatch(r"[A-Za-z]{1,60}", error) else "no reason given"


class Pusher:
    """Sends pushes off the request path. Every failure is logged and swallowed:
    a phone that cannot be buzzed must never fail the reply that triggered it."""

    def __init__(self, eyeball_dir: Path, post=_post_json, machine: Machine | None = None):
        self._eyeball_dir = Path(eyeball_dir)
        self._machine = machine  # None for a repo only this computer reaches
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
            tokens = self._tokens(conn)
            if not tokens:
                return
            msgs = messages(
                tokens,
                kind,
                config.project_name(self._eyeball_dir),
                config.server_id(self._eyeball_dir),
            )
            dead = send(msgs, post=self._post)
            _drop_dead(dead, lambda token: store.remove_push_token(conn, token))
            if self._machine is not None:
                _drop_dead(dead, self._machine.remove_push_token)
        finally:
            conn.close()

    def _tokens(self, conn) -> list[str]:
        """The phones registered with this repo or with the computer, each
        once. One the owner turned away may still have its token in the
        repo's table and is skipped, unless the computer's devices cannot be
        read: then all the repo's own phones buzz."""
        claims = store.push_claims(conn)
        if self._machine is not None:
            try:
                owners = self._machine.allowed_owners()
                shared = self._machine.push_tokens(owners)
            except (OSError, store.DatabaseError) as exc:
                logger.warning("could not read the phones of this computer: %s", exc)
            else:
                return list(dict.fromkeys(_wanted(claims, owners) + shared))
        return [token for token, _ in claims]


def _wanted(claims: list[tuple[str, str | None]], owners: set[str]) -> list[str]:
    """The tokens of these devices, and those from before devices existed."""
    return [token for token, device in claims if device is None or device in owners]


def _drop_dead(tokens: list[str], remove: Callable[[str], None]) -> None:
    """The push went out: a token that stays is only tried again next time."""
    for token in tokens:
        try:
            remove(token)
        except (OSError, store.DatabaseError) as exc:
            logger.warning("could not remove a phone that is no longer registered: %s", exc)


def notify_machine(
    machine: Machine, repo_dirs: list[Path], kind: str, owners: set[str], post=_post_json
) -> None:
    """Buzz every phone registered with the computer or with any of these repo
    folders, once each.

    The computer's phones get a message from the computer itself, unless every
    repo has Buzz off; one without repos buzzes. A phone that only repos know
    gets it from the first of them that has Buzz on, so today's app can open
    it.

    `owners` are the ids of the machine's allowed owner devices. A repo can
    still hold the push token of a phone that was denied or forgotten: that
    phone is skipped. A token from before devices existed names none, and is kept.

    The repos' databases are only read: a token Expo no longer knows is left
    there for the repo's own server to drop. Takes as long as the network does
    and never raises: call it off the request path.
    """
    live = {entry.path for entry in hostservers.live()}
    waiting: dict[str, dict] = {}
    switches = []
    for folder in repo_dirs:
        eyeball_dir = Path(folder) / config.DIRNAME
        try:
            if not config.db_path(eyeball_dir).is_file():
                continue  # gone, or not set up
            switches.append(config.load(eyeball_dir)["buzz"])
            if not switches[-1]:
                continue
            found = _repo_messages(eyeball_dir, kind, owners, live=str(folder) in live)
        except (OSError, ValueError, store.DatabaseError) as exc:
            logger.warning("could not read the phones of %s: %s", folder, exc)
            continue
        for msg in found:
            waiting.setdefault(msg["to"], msg)
    if any(switches) or not switches:
        try:
            shared = machine.push_tokens(owners)
        except (OSError, store.DatabaseError) as exc:
            logger.warning("could not read the phones of this computer: %s", exc)
            shared = []
        own = messages(shared, kind, socket.gethostname(), machine.id)
        waiting.update({msg["to"]: msg for msg in own})
    try:
        _drop_dead(send(list(waiting.values()), post=post), machine.remove_push_token)
    except _NETWORK_ERRORS as exc:
        logger.warning("could not send a %s push: %s", kind, _reason(exc))
    except Exception:
        logger.exception("could not send a %s push", kind)


def _repo_messages(
    eyeball_dir: Path, kind: str, owners: set[str], live: bool
) -> list[dict]:
    server_id = config.known_server_id(eyeball_dir)
    if server_id is None:
        return []  # no phone has ever connected to it
    claims = store.peek(config.db_path(eyeball_dir), store.push_claims, live)
    return messages(_wanted(claims, owners), kind, config.project_name(eyeball_dir), server_id)


def repo_claims(repo_dirs: list[Path]) -> list[tuple[str, str | None]]:
    """The push tokens these repo folders hold, each with its device's id.
    Only reads; a repo that cannot be read is left out."""
    live = {entry.path for entry in hostservers.live()}
    claims = []
    for folder in repo_dirs:
        db = config.db_path(Path(folder) / config.DIRNAME)
        try:
            if db.is_file():
                claims += store.peek(db, store.push_claims, live=str(folder) in live)
        except (OSError, store.DatabaseError) as exc:
            logger.warning("could not read the phones of %s: %s", folder, exc)
    return claims


def _reason(exc: BaseException) -> str:
    # URLError wraps the socket error; its own str adds "<urlopen error ...>".
    if isinstance(exc, urllib.error.URLError) and not isinstance(exc, urllib.error.HTTPError):
        return str(exc.reason)
    return str(exc) or type(exc).__name__
