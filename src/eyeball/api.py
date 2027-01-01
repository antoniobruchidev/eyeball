from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
import stat
import struct
import tempfile
import threading
from collections.abc import Collection
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder as jsonable
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)
from pydantic import BaseModel
from starlette.datastructures import MutableHeaders

from . import (
    access,
    chat as chat_mod,
    cli,
    handoff as handoff_mod,
    config,
    containerlog,
    docsources,
    envfile,
    files as files_mod,
    hostservers,
    manifest as manifest_mod,
    push as push_mod,
    questions as questions_mod,
    remoteauth,
    room as room_mod,
    screener as screener_mod,
    services as services_mod,
    store,
    supervisor as supervisor_mod,
    terminal as terminal_mod,
    termlock,
    voice as voice_mod,
)
from .access import (
    DASHBOARD_HEADER,  # noqa: F401 - imported from here by pairall and the tests
    TERMINAL_LOCKED_CODE,
    UNLOCK_HEADER,  # noqa: F401 - likewise
    _action_unlock_required,
    _from_the_dashboard,
    _is_unlocked,
    _origin_ok,
    _owner_only,
    _touch_unlock,
    _unlock_key,
    _unlock_required,
)
from .agentchat import routes as chat_routes
from .agentchat.agents import claude_kind, codex_kind
from .agentchat.attachments import DAY, Folder, seal_key
from .agentchat.chats import Chats
from .agentchat.notices import Notices
from .agentchat.settings import SessionSettings, settings_file
from .agentchat.trust import Trust
from .bodies import BodyTooLarge, read_capped
from .errors import (
    Conflict,
    NotFound,
    PermissionDenied,
    TerminalLocked,
    TransitionError,
    ValidationError,
)
from .machine import Machine

logger = logging.getLogger("eyeball")

POLL_SECONDS = 2.0

# How often chats that nobody has used for too long are looked for.
REAP_SECONDS = 60.0

# Where GET /api/config points the owner when voice is not ready.
VOICE_HELP_URL = "https://github.com/antoniobruchidev/transcribe#readme"
# GET /api/config's voice_reason when the settings could not be read.
VOICE_SETTINGS_INVALID = (
    "eyeball's voice settings are invalid; see eyeball's log or run eyeball voice-setup"
)

# The revision of a file that is not there yet. A real hash can never equal
# it, which is what makes creation safe: two tabs that both opened an empty
# modal both hold this, so the second to save finds a hash where it expected
# the sentinel and is refused.
ENV_ABSENT = "absent"


class EnvWriteBody(BaseModel):
    revision: str
    key: str
    value: str


def _env_revision(data: bytes | None) -> str:
    """The spec's contract is "SHA-256 of the file's bytes" — literally,
    not of some normalised form of them. Hashing `path.read_text()`'s
    output instead would hash universal-newline-translated text, so a
    CRLF file and its LF-translated equivalent would hash the same and an
    external rewrite of only line endings would not trip the 409 it
    should.
    """
    if data is None:
        return ENV_ABSENT
    return hashlib.sha256(data).hexdigest()


def _write_env_atomically(path: Path, text: str) -> None:
    """Replace the file in one step, preserving who is allowed to read it.

    A half-written `.env` is worse than an unwritten one: it stops the
    service booting at all, and the human has no copy of what was there. The
    temp file sits in the same directory as the target, so two writers
    cannot collide and `os.replace` stays on one filesystem.

    This holds secrets, so the mode matters as much as the bytes — and it
    matters from the instant the temp file exists, not just at the end.
    `tempfile.mkstemp` creates the file `0600` before returning, via
    `O_CREAT | O_EXCL` with that mode baked into the open call, so there is
    no window where the secrets are on disk under a wider mode than they
    end up with. (`Path.write_text` would instead create it at the process
    umask — typically `0664` — leaving it world-readable-ish for however
    long it takes the code below to run a `chmod`.) Once the content is
    written, the mode is relaxed — never tightened — to match the target:
    when the target already exists, its mode is read and reapplied to the
    temp file before the replace, so an edit can only ever preserve access,
    never loosen it. When it does not exist yet, eyeball is creating a
    secrets file on the human's behalf, and the umask's usual
    world-readable default is not eyeball's choice to make silently for
    them — `0600` is, and a human who wants it more open can chmod once.
    Either way the temp file is never *more* permissive than intended at
    any point in its life, only ever less.

    Resolved before anything else touches it: `os.replace(temp, path)`
    writes onto `path` exactly as given, and a `.env -> .env.local` symlink
    — or a monorepo's shared env file — is an ordinary setup, not an
    attack. Writing to the symlink's own path would destroy it: the link
    becomes a regular file holding a fork of the content, the real target
    keeps its stale contents, and every other consumer of that file
    silently stops seeing this write. Resolving first makes the edit land
    on the file the symlink points at, leaving the symlink itself alone —
    the file this function is asked to change keeps its identity, not just
    its bytes.
    """
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f"{path.name}.", suffix=".tmp", dir=path.parent
    )
    temp = Path(temp_name)
    try:
        # encoding="utf-8" explicitly: os.fdopen defaults to the locale's
        # preferred encoding, not UTF-8, while _env_revision hashes UTF-8
        # bytes explicitly. Leaving this at the locale default would let a
        # non-ASCII value get written as bytes that do not match what the
        # next read hashes.
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except FileNotFoundError:
            mode = 0o600
        temp.chmod(mode)
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


# Serialises the guard's read-check against the write, for every service's
# env file under one lock rather than one per path — saves are rare and
# fast, so a single lock never becomes a bottleneck, and one lock has no
# per-path cleanup to get wrong. This closes the case that actually
# happens: two browser tabs open against the same `eyeball serve`, both
# racing to save the same file. It does NOT close two separate `eyeball
# serve` processes pointed at the same repo — reachable since port
# fallback landed — because a `threading.Lock` is scoped to one process;
# a second process's write can still race this one's guard-then-write
# undetected. That gap is real and unclosed, not merely undocumented.
_ENV_LOCK = threading.Lock()


async def _event_stream(
    db_path: Path,
    poll_seconds: float = POLL_SECONDS,
    services_snapshot=None,
    screener_snapshot=None,
    devices_snapshot=None,
    room_snapshot=None,
    sends_snapshot=None,
    terminals_snapshot=None,
    should_stop=None,
    include_probes: bool = True,
    shared_only: bool = False,
):
    """Poll cheap fingerprints and push a frame whenever one moves.

    Three of them now: the tasks table, written by a separate MCP process;
    the services status, which mixes process liveness with an HTTP probe;
    and the screener's own batch fingerprint. All three live on the same
    tick, so within one connection a tab polls once rather than three times
    — each extra fingerprint rides the tick the tasks fingerprint already
    needed instead of running its own interval alongside it.

    `services_snapshot` and `screener_snapshot` are each an async callable
    returning a fingerprint string, or None, in which case this behaves
    exactly as it did before that snapshot existed. The `/api/events`
    route's closures already make their own snapshots total, but this
    generator also treats a raise from either as just another fingerprint
    (`"error:<message>"`) rather than letting it escape: a stream that
    dies on a bad probe would silently kill the tasks half too, and a
    browser tab does not get to stop updating just because one caller
    forgot that contract. `poll_seconds` stays injectable so tests drive
    it in milliseconds instead of waiting on wall-clock seconds.

    `should_stop` is a predicate this generator consults each tick, and it
    is what makes Ctrl+C work. This stream is infinite by design, so the
    connection an open dashboard holds never completes on its own — and
    since Python 3.12 `asyncio.Server.wait_closed()` waits for every active
    connection to finish and honours no force flag, uvicorn's graceful
    shutdown could never get past it. A second Ctrl+C did not help, because
    `force_exit` is checked by uvicorn's own wait loops and not by
    `wait_closed()`; only SIGKILL escaped. Ending the stream ourselves is
    what lets the connection close, so the server can. None means "run
    forever", which is right for a caller driving this directly.
    """
    last_token = None
    last_services = None
    last_screener = None
    last_devices = None
    last_room = None
    last_sends = None
    last_terminals = None
    keepalive_ticks = 0
    while True:
        if should_stop is not None and should_stop():
            # Returning ends the response, which lets the connection close,
            # which lets the server finish shutting down. Checked at the top
            # of the tick rather than mid-sleep: one poll interval of delay
            # on the way out is not worth a second timer to shave.
            return

        conn = store.connect(db_path)
        try:
            token = store.change_token(
                conn, include_probes=include_probes, shared_only=shared_only
            )
        finally:
            conn.close()

        pushed = False
        if token != last_token:
            last_token = token
            pushed = True
            yield f"event: tasks\ndata: {json.dumps({'token': token})}\n\n"

        if services_snapshot is not None:
            try:
                snapshot = await services_snapshot()
            except Exception as exc:
                # Must not kill the stream: see docstring above. A raise here
                # becomes just another fingerprint, so the strip can show
                # the failure and the tasks half keeps updating regardless.
                snapshot = f"error:{exc}"
            if snapshot != last_services:
                last_services = snapshot
                pushed = True
                yield f"event: services\ndata: {json.dumps({'token': snapshot})}\n\n"

        if screener_snapshot is not None:
            try:
                snapshot = await screener_snapshot()
            except Exception as exc:
                # Same contract as services_snapshot above: must not kill
                # the stream.
                snapshot = f"error:{exc}"
            if snapshot != last_screener:
                last_screener = snapshot
                pushed = True
                yield f"event: screener\ndata: {json.dumps({'token': snapshot})}\n\n"

        if devices_snapshot is not None:
            try:
                snapshot = await devices_snapshot()
            except Exception as exc:
                # Same contract as the snapshots above.
                snapshot = f"error:{exc}"
            if snapshot != last_devices:
                last_devices = snapshot
                pushed = True
                yield f"event: devices\ndata: {json.dumps({'token': snapshot})}\n\n"

        if room_snapshot is not None:
            try:
                snapshot = await room_snapshot()
            except Exception as exc:
                # Same contract as the snapshots above.
                snapshot = f"error:{exc}"
            if snapshot != last_room:
                last_room = snapshot
                pushed = True
                yield f"event: room\ndata: {json.dumps({'token': snapshot})}\n\n"

        if sends_snapshot is not None:
            try:
                snapshot = await sends_snapshot()
            except Exception as exc:
                # Same contract as the snapshots above.
                snapshot = f"error:{exc}"
            if snapshot != last_sends:
                last_sends = snapshot
                pushed = True
                yield f"event: sends\ndata: {json.dumps({'token': snapshot})}\n\n"

        if terminals_snapshot is not None:
            try:
                snapshot = await terminals_snapshot()
            except Exception as exc:
                # Same contract as the snapshots above.
                snapshot = f"error:{exc}"
            if snapshot != last_terminals:
                last_terminals = snapshot
                pushed = True
                yield f"event: terminals\ndata: {json.dumps({'token': snapshot})}\n\n"

        if pushed:
            keepalive_ticks = 0
        else:
            keepalive_ticks += 1
            if keepalive_ticks >= 7:  # ~15s at a 2s poll
                keepalive_ticks = 0
                yield ": keepalive\n\n"
        await asyncio.sleep(poll_seconds)


def terminals_fingerprint(registry, handoffs) -> str:
    """What moves the dashboard's tab strip: a tab appearing or going, a
    child exiting, a handoff tab turning from waiting to running to
    finished. Carries no text, like the other fingerprints."""
    rows = []
    for row in registry.list():
        h = handoffs.for_session(row["id"]) if handoffs is not None else None
        rows.append((row["id"], row["exited"], h.state() if h is not None else None))
    return json.dumps(rows)


class VerdictBody(BaseModel):
    verdict: str
    note: str | None = None
    # The preview version the dashboard had on screen when the human decided.
    # Absent (an older client, or a task with no previews) means "the latest".
    preview_version: int | None = None


class RoomBody(BaseModel):
    body: str
    secret: bool = False


class RoomReadBody(BaseModel):
    last_id: int


class ArchiveBody(BaseModel):
    reason: str


class ShareBody(BaseModel):
    ids: list[int]
    shared: bool


class PushTokenBody(BaseModel):
    token: str


class ScreenBody(BaseModel):
    task_ids: list[int]


class ConfigBody(BaseModel):
    base_url: str | None = None
    port: int | None = None
    preview_port: int | None = None
    roles: list[str] | None = None
    buzz: bool | None = None


# The Source route returns agent-authored bytes from the dashboard's own
# origin. text/plain is not sniffed into HTML by any current browser, but
# `sandbox` puts the response in an opaque origin if one ever renders it,
# and `default-src 'none'` means nothing in it can load or run.
SOURCE_CSP = "default-src 'none'; sandbox"


# The names loopback is reachable under. `::1` appears bare and bracketed
# because a Host header carries the bracketed form and `urlsplit` does not
# strip it for us.
LOOPBACK_HOST_NAMES = frozenset({"localhost", "127.0.0.1", "::1"})


def _is_loopback_name(name: str) -> bool:
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _host_name(raw: str) -> str:
    """The host half of a `Host` header, lowercased, port and brackets gone."""
    raw = raw.strip().lower()
    if raw.startswith("["):
        return raw[1:].partition("]")[0]
    # A bare IPv6 literal is not legal in a Host header, but be generous
    # about reading one rather than mistaking `::1` for host `` port `:1`.
    if raw.count(":") > 1:
        return raw
    return raw.partition(":")[0]


def _host_is_allowed(raw: str, allowed: frozenset[str]) -> bool:
    name = _host_name(raw)
    if not name:
        # Every browser sends a Host, and HTTP/1.1 requires one. A request
        # without one is not the caller this door exists for.
        return False
    if name in allowed:
        return True
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    # An IP literal, whatever it is. There is no DNS lookup to rebind for
    # a literal, so a page served from a name the attacker owns can never
    # produce one — and allowing them is what keeps `--host 0.0.0.0`
    # reachable at whatever tailnet address the remote path uses.
    return True


def _local_ipv4_addresses() -> list[str]:
    """This machine's own IPv4 addresses a phone could dial, best first.

    No new dependency: the routing table's choice for an outside address
    (a UDP connect sends nothing), then whatever the machine's name
    resolves to. Loopback, link-local and wildcard addresses are dropped.
    IPv4 only, because the hosts go into a URL unbracketed.
    """
    found: list[str] = []

    def keep(address: str) -> None:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return
        if ip.version != 4 or ip.is_loopback or ip.is_link_local or ip.is_unspecified:
            return
        if address not in found:
            found.append(address)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 9))  # TEST-NET-1: routed, never sent to
        keep(sock.getsockname()[0])
    except OSError:
        pass
    finally:
        sock.close()
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        infos = []
    for info in infos:
        keep(info[4][0])
    return found


def _is_wildcard_name(name: str) -> bool:
    try:
        return ipaddress.ip_address(name).is_unspecified
    except ValueError:
        return False


def name_for_others(allowed_hosts) -> str:
    """The first allowed name another device can dial, or "". A loopback name
    or a wildcard means nothing to it."""
    return next((name for name in allowed_hosts or () if not (
        "*" in name or _is_loopback_name(name) or _is_wildcard_name(name))), "")


class _HostGuardMiddleware:
    """Refuse a request whose `Host` is not a name this server answers to.

    This is the DNS-rebinding lock, and nothing else in the stack is one.
    Under rebinding the attacker's own name resolves to our address, and
    the browser then treats us as same-origin with the attacker's page:
    `X-Eyeball-Dashboard` is sent with no preflight because the request is
    not cross-origin any more, `_origin_ok` passes because the attacker's
    Origin genuinely matches the attacker's Host, and the response is
    readable. For the review queue that was a known exposure. With
    `--terminal` it is remote code execution: open a session, read its id,
    ask for a ticket, open the socket.

    `Host` is the one header the attack cannot forge — the browser fills
    it from the URL, and the URL must carry the attacker's own name for
    DNS to be the thing that moved. So the allowlist is names: loopback's,
    plus whatever `serve` was bound to, plus any IP literal (see
    `_host_is_allowed`).

    What it costs, plainly: on a `0.0.0.0` bind, the
    dashboard is reachable at the machine's tailnet *address* but not at a
    MagicDNS *name*, because no allowlist can tell that name from an
    attacker's automatically — `--allowed-host` (see `cmd_serve`) lets the
    operator say so explicitly. Naming a host this way is no weaker than
    the IP-only default: rebinding needs a domain the attacker controls,
    and that domain is never the one typed on the command line. The
    README says so in the terminal section.

    Installed on every `serve` (and always with the terminal), innermost of the
    middlewares so its refusals still exit through `_NosniffMiddleware` —
    the same reasoning `RemoteAuthMiddleware` is installed under.
    """

    def __init__(self, app, allowed: frozenset[str]):
        self.app = app
        self.allowed = allowed

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        raw = ""
        for name, value in scope.get("headers") or []:
            if name == b"host":
                raw = value.decode("latin-1", "replace")
                break
        if _host_is_allowed(raw, self.allowed):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            # Same refusal a bad ticket gets, for the same reason: an
            # unaccepted socket tells a drive-by page nothing about which
            # check it failed.
            await send({"type": "websocket.close", "code": 1008})
            return
        # 421, not 403: "you reached the right machine under a name it does
        # not serve" is exactly what Misdirected Request means, and it
        # cannot be mistaken for the dashboard-header refusal.
        await send({
            "type": "http.response.start",
            "status": 421,
            "headers": [(b"content-type", b"text/plain; charset=utf-8")],
        })
        await send({
            "type": "http.response.body",
            "body": b"unrecognised Host header",
        })


class _NosniffMiddleware:
    """Stamp `X-Content-Type-Options: nosniff` on every response, app-wide.

    Written as raw ASGI rather than `@app.middleware("http")` on purpose:
    BaseHTTPMiddleware sits between the app and an infinite generator, and
    /api/events is exactly that. Rewriting one header on
    http.response.start leaves the SSE stream untouched.

    App-wide because per-handler hardening is what let the Source route ship
    without it — the preview app already learned that lesson. The CSP stays
    per-route: `default-src 'none'` app-wide would forbid the dashboard's
    own script and stylesheet.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_hardened(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).setdefault(
                    "x-content-type-options", "nosniff"
                )
            await send(message)

        await self.app(scope, receive, send_hardened)


_VERDICT_ACTORS = {
    remoteauth.TESTER: store.TESTER,
    remoteauth.PROBE: store.PROBE,
}


def _tester_screener_batch(batch: dict | None, hidden=()) -> dict | None:
    """The part of a screener batch a tester may see: progress, no paths,
    usage, cost or rate-limit detail."""
    if batch is None:
        return None
    return {
        "id": batch.get("id"),
        "status": batch.get("status"),
        "task_ids": [i for i in batch.get("task_ids") or [] if i not in hidden]
        if batch.get("task_ids") is not None else None,
        "done_ids": [i for i in batch.get("done_ids", []) if i not in hidden],
    }


def _task_file_row(rel: str, declared: bool, openable: bool, reason: str | None) -> dict:
    return {"path": rel, "declared": declared, "openable": openable, "reason": reason,
            "category": files_mod.category(rel), "test": files_mod.is_test(rel)}


def _commit_paths(checkout: Path, sha: str | None) -> list[str]:
    """Paths the task's commit touched; empty when the commit is gone."""
    if not sha or not re.fullmatch(r"[0-9a-fA-F]{4,64}", sha):
        return []
    if files_mod._git(checkout, "cat-file", "-e", f"{sha}^{{commit}}") is None:
        return []
    out = files_mod._git(
        checkout, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "--root", sha
    )
    if out is None:
        return []
    return [p.decode("utf-8", "replace") for p in out.split(b"\0") if p]


def _guard_names(bind_host: str | None, allowed_hosts) -> frozenset[str]:
    """The names a server answers to: loopback's, the bound host's and those
    given with `--allowed-host`, all without a port. The caller has refused
    wildcards and empty names among the last."""
    if bind_host == cli.TAILSCALE:  # a choice, not a name
        bind_host = None
    names = {_host_name(h) for h in (bind_host or "", *(allowed_hosts or ()))}
    return LOOPBACK_HOST_NAMES | (names - {""})


def _answer_errors(app: FastAPI, invalid: int = 400) -> None:
    """Turn the `errors` exceptions into answers; `invalid` is the status of
    a ValidationError."""

    def answer(status: int):
        async def handler(_: Request, exc: Exception):
            detail = exc.args[0] if exc.args else str(exc)
            return JSONResponse(status_code=status, content={"detail": detail})

        return handler

    for kind, status in (
        (NotFound, 404),
        (ValidationError, invalid),
        (TransitionError, 400),
        (PermissionDenied, 403),
        (Conflict, 409),
    ):
        app.add_exception_handler(kind, answer(status))


def create_app(
    eyeball_dir: Path,
    supervisor=None,
    live_ports=None,
    screener=None,
    home: Path | None = None,
    remote_token: str | None = None,
    tester_token: str | None = None,
    probe_token: str | None = None,
    terminal: bool = False,
    bind_host: str | None = None,
    allowed_hosts: list[str] | None = None,
    host_guard: bool = False,
    voice: bool = False,
    voice_client=None,
    voice_settings_invalid: bool = False,
    push_sender=None,
    tls_cert: str | None = None,
    keyring: remoteauth.Keyring | None = None,
    devices=None,
    autostart: bool = False,
    terminal_lock: termlock.TerminalLock | None = None,
    machine: Machine | None = None,
) -> FastAPI:
    eyeball_dir = Path(eyeball_dir)
    db = config.db_path(eyeball_dir)
    doc_home = home

    # The newest `file` inbox row this server has seen. The MCP tool writes
    # the row from another process, so the server finds it by polling.
    sends_seen: dict = {"seq": None}

    def _latest_send() -> int:
        conn = store.connect(db)
        try:
            return store.latest_file_seq(conn)
        finally:
            conn.close()

    def _watch_sends_once() -> None:
        """One tick: buzz once for each file sent since the last one.

        The row is always written; only the buzz follows the Buzz switch.
        Until a baseline exists (startup could not read one) the first tick
        only records it.
        """
        conn = store.connect(db)
        try:
            if sends_seen["seq"] is None:
                sends_seen["seq"] = store.latest_file_seq(conn)
                return
            fresh = store.file_items_after(conn, sends_seen["seq"])
        finally:
            conn.close()
        # Only what this tick actually read moves the cursor: a row landing
        # after the read is the next tick's, and buzzes once.
        if fresh:
            sends_seen["seq"] = max(sends_seen["seq"], max(r["seq"] for r in fresh))
        if fresh and config.load(eyeball_dir)["buzz"]:
            for _ in fresh:
                buzz("file")

    async def _watch_sends(poll_seconds: float = POLL_SECONDS) -> None:
        while True:
            try:
                await asyncio.to_thread(_watch_sends_once)
            except Exception:
                logger.exception("the sends watcher failed; trying again")
            await asyncio.sleep(poll_seconds)

    def _dismiss_other_permissions(keep: Collection[str]) -> None:
        chats = app.state.chats
        if chats is not None and chats.notices is not None:
            keep = {*keep, *chats.notices.kept()}  # the chats' open questions
        conn = store.connect(db)
        try:
            store.dismiss_other_permissions(conn, keep)
        finally:
            conn.close()

    async def _autostart() -> None:
        # A broken services.json is already reported in the strip; serving
        # matters more than starting anything.
        try:
            declared = services_mod.load(eyeball_dir)
            started = await supervisor_mod.autostart(supervisor, declared)
        except services_mod.Invalid as exc:
            print(f"autostart:           skipped — {exc}", flush=True)
            return
        except Exception:
            logger.exception("autostart failed")
            return
        if started:
            print(f"autostart:           starting {', '.join(started)}", flush=True)

    async def _reap_chats(chats: Chats) -> None:
        while True:
            await asyncio.sleep(REAP_SECONDS)
            try:
                await chats.reap()
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():  # shutdown; else only something in there was cancelled
                    raise
            except Exception as error:  # its text could hold some of a chat
                logger.error("ending unused chats failed, trying again: %s", type(error).__name__)

    async def _tidy_files(files: Folder) -> None:
        """Throws away old files of the chats, now and once a day."""
        while True:
            try:
                await asyncio.to_thread(files.tidy)
            except Exception as error:  # its text has a file's name
                logger.error("removing old files of the chats failed, trying again: %s", type(error).__name__)
            await asyncio.sleep(DAY)

    @asynccontextmanager
    async def lifespan(built: FastAPI):
        # A buzz from a sync route arrives on a worker thread; the pusher
        # needs this loop to hand it to.
        bind = getattr(getattr(built.state, "pusher", None), "bind", None)
        if bind is not None:
            bind(asyncio.get_running_loop())
        # Rows already there when the server starts were sent before: they
        # never buzz.
        try:
            sends_seen["seq"] = await asyncio.to_thread(_latest_send)
        except Exception:
            # Serving matters more than one quiet send: the first tick
            # becomes the baseline instead.
            logger.exception("could not read the newest send; the watcher will")
            sends_seen["seq"] = None
        # Terminals end with their server, and with them all they asked.
        try:
            await asyncio.to_thread(_dismiss_other_permissions, ())
        except Exception:
            logger.exception("could not put old notices away in the inbox")
        sends_watch = asyncio.create_task(_watch_sends())
        handoffs = getattr(built.state, "handoffs", None)
        handoffs_run = asyncio.create_task(handoffs.run()) if handoffs is not None else None
        if handoffs_run is not None:
            # Shutdown awaits it too, but a loop that died an hour ago should
            # say so then, not at Ctrl+C.
            handoffs_run.add_done_callback(
                lambda t: t.cancelled()
                or t.exception() is None
                or logger.error("the handoff wake-up loop failed", exc_info=t.exception())
            )
        autostarting = asyncio.create_task(_autostart()) if autostart else None
        chats = built.state.chats
        chats_jobs = []
        if chats is not None:
            chats.reopen()  # the app may have run and ended before
            chats_jobs = [asyncio.create_task(_reap_chats(chats)), asyncio.create_task(_tidy_files(built.state.chat_files))]
        yield
        for job in chats_jobs:
            job.cancel()
        if chats_jobs:
            await asyncio.wait(chats_jobs)
        if autostarting is not None and not autostarting.done():
            autostarting.cancel()
        sends_watch.cancel()
        try:
            await sends_watch
        except asyncio.CancelledError:
            pass
        if handoffs_run is not None:
            handoffs_run.cancel()
            try:
                await handoffs_run
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("the handoff wake-up loop failed")
        registry = getattr(built.state, "terminals", None)
        if registry is not None:
            # Each session leads its own process group, so nothing else
            # brings these down — not uvicorn's shutdown, not the exit of
            # this process. Nor the chats' programs. Together, so that the
            # time they are given to end is waited for once.
            await asyncio.gather(chats.close_all(), registry.close_all(),
                                 *(kind.close() for kind in built.state.chat_kinds.values()))
        voice_client_ = getattr(built.state, "voice_client", None)
        if voice_client_ is not None:
            await voice_client_.aclose()

    app = FastAPI(title="Eyeball Tracker", lifespan=lifespan)
    # What the Host guard accepts, or None when no guard is installed. The
    # phone link offers only names in it, so it never hands out a 421.
    guard_allowed: frozenset[str] | None = None
    if host_guard or terminal:
        # `serve` always asks for it: rebinding against the review queue
        # reads and passes tasks, against the Files routes it reads the
        # repo's source, and against a shell it is remote code execution.
        # The cost is that a DNS name other than loopback's and the bound
        # host needs `--allowed-host`. Off by default here only so tests
        # can speak as TestClient's `testserver`; the terminal forces it
        # on whatever the caller says.
        #
        # Added first, so it ends up innermost and its refusals still exit
        # through _NosniffMiddleware. See RemoteAuthMiddleware below for
        # the same reasoning at length.
        guard_allowed = _guard_names(bind_host, allowed_hosts)
        app.add_middleware(_HostGuardMiddleware, allowed=guard_allowed)
    if keyring is None and remote_token is not None:
        keyring = remoteauth.Keyring(
            eyeball_dir, remote_token, tester_token, probe_token
        )
    app.state.keyring = keyring
    if keyring is not None:
        # Innermost lock: added *before* _NosniffMiddleware so it ends up
        # wrapped BY it, not wrapping it. RemoteAuthMiddleware's refusal
        # responses (303/401/login page) are sent directly — they never
        # call the inner app — so if this were outermost those refusals
        # would bypass _NosniffMiddleware entirely and ship without
        # X-Content-Type-Options. Innermost means every response this
        # layer emits, including refusals, still exits through the
        # hardening stamp below. None means the layer does not exist —
        # loopback-only deployments are byte-identical to before.
        app.add_middleware(
            remoteauth.RemoteAuthMiddleware,
            keyring=keyring,
            devices=devices,
        )
    app.add_middleware(_NosniffMiddleware)

    # Injectable for the same reason `_event_stream`'s poll interval is:
    # the tests for these routes are about guards and status codes, and
    # they should not spawn processes to exercise them.
    if supervisor is None:
        supervisor = supervisor_mod.Supervisor(eyeball_dir)
        supervisor.adopt()
    app.state.supervisor = supervisor

    if screener is None:
        screener = screener_mod.Screener(eyeball_dir, live_ports=live_ports)
        screener.recover()
    app.state.screener = screener

    app.state.terminals = (
        terminal_mod.Registry(
            eyeball_dir,
            # Loopback http is served in TLS mode too.
            reply_base_url=f"http://127.0.0.1:{live_ports[0]}" if live_ports else None,
        )
        if terminal
        else None
    )
    app.state.questions = questions_mod.Book() if terminal else None
    app.state.tickets = terminal_mod.TicketBook() if terminal else None
    app.state.chat_files = Folder(eyeball_dir) if terminal else None
    files_key = seal_key(termlock.config_dir()) if terminal else b""

    def stopping() -> bool:
        stops = getattr(app.state, "should_stop", None)
        return stops is not None and stops()

    # Chats run commands as the terminal does, so they exist only where it does.
    app.state.chat_kinds = {
        kind.id: kind for kind in (
            make(base_url=f"http://127.0.0.1:{live_ports[0]}" if live_ports else "",
                 results_for=lambda chat_id: app.state.handoffs.for_busy(chat_id),
                 terminals=app.state.terminals, trust=Trust(termlock.config_dir() / trusted),
                 stopping=stopping, files_key=files_key)
            for make, trusted in ((claude_kind, "trusted_repos.json"), (codex_kind, "trusted_repos_codex.json")))
    } if terminal else {}
    app.state.chats = (
        Chats(
            app.state.chat_kinds,
            settings=SessionSettings(settings_file(termlock.config_dir(), eyeball_dir.resolve().parent)),
            files_key=files_key)
        if terminal
        else None
    )
    # Handoffs open terminal tabs, so they exist only alongside the registry.
    app.state.handoffs = (
        handoff_mod.Handoffs(app.state.terminals, eyeball_dir, app.state.questions,
                             clock=app.state.terminals.clock, chats=app.state.chats)
        if terminal
        else None
    )
    # Every remote server has the lock, terminal or not: it also guards the
    # device, token and service actions. With a machine, wrong passwords
    # count per device for all its repos together.
    if not terminal and keyring is None:
        terminal_lock = None
    elif terminal_lock is None:
        terminal_lock = termlock.TerminalLock.default(
            machine.id if machine is not None else config.server_id(eyeball_dir)
        )
    # Voice types into a terminal session, so it exists only alongside one.
    # `voice` is `serve --voice`; the client is absent when transcribe is not
    # set up (or its settings are invalid), and the route then says so.
    app.state.voice = bool(terminal and voice)
    app.state.voice_client = voice_client if app.state.voice else None
    # Without a client: "error" when the settings could not be read,
    # "not_configured" when there are none.
    app.state.voice_absent_status = "error" if voice_settings_invalid else "not_configured"

    # Anything with a `notify(kind)` that returns at once; tests pass a fake.
    if push_sender is None:
        push_sender = push_mod.Pusher(eyeball_dir, machine=machine)
    app.state.pusher = push_sender
    app.state.watch_sends_once = _watch_sends_once

    def buzz(kind: str) -> None:
        """Best-effort, like the inbox write it follows: never fail the hook."""
        try:
            app.state.pusher.notify(kind)
        except Exception:
            logger.exception("could not buzz the phone for a %s", kind)

    if app.state.chats is not None:
        def chat_buzz(kind: str) -> None:
            if config.load(eyeball_dir)["buzz"]:
                buzz(kind)

        app.state.chats.notices = Notices(lambda: store.connect(db), chat_buzz)

    if devices is not None:
        def device_waiting(_device: dict) -> None:
            # The Buzz switch gates this exactly as it gates a reply.
            if config.load(eyeball_dir)["buzz"]:
                buzz("device")

        devices.set_on_waiting(device_waiting)
    app.state.devices = devices

    def is_restricted(request: Request) -> bool:
        return remoteauth.role_of(request.scope) in remoteauth.RESTRICTED

    def visibility(request: Request) -> dict:
        """The store keyword arguments that hide what this caller may not
        know exists. Every task-showing route goes through this."""
        return remoteauth.visibility(remoteauth.role_of(request.scope))

    def with_conn():
        return store.connect(db)

    def _for_viewer(task: dict, request: Request) -> dict:
        """Source code, file names and commits are for the owner and the
        owner's devices: a restricted role gets the task without them."""
        if not is_restricted(request):
            return task
        return {k: v for k, v in task.items()
                if k not in ("files", "commit_sha", "branch", "commit_anchored")}

    def restricted_batch(request: Request, batch: dict | None) -> dict | None:
        """The reduced batch view, minus tasks the caller may not know exist."""
        if batch is None:
            return None
        conn = with_conn()
        try:
            hidden = store.hidden_ids(
                conn,
                list(batch.get("task_ids") or []) + list(batch.get("done_ids") or []),
                **visibility(request),
            )
        finally:
            conn.close()
        return _tester_screener_batch(batch, hidden)

    _answer_errors(app)

    @app.get("/api/tasks")
    def list_tasks(
        status: str | None = None,
        feature: str | None = None,
        path_prefix: str | None = None,
        file_prefix: str | None = None,
        *,
        request: Request,
    ):
        if file_prefix and is_restricted(request):
            raise PermissionDenied("filtering by file is for the owner only")
        seen = visibility(request)
        conn = with_conn()
        try:
            tasks = store.list_tasks(
                conn,
                status=status.split(",") if status else None,
                feature=feature,
                path_prefix=path_prefix,
                file_prefix=file_prefix,
                **seen,
            )
            # One extra query for the whole page rather than one per task.
            grouped = store.previews_for(conn, [t["id"] for t in tasks])
            for task in tasks:
                task["previews"] = grouped.get(task["id"], [])
            grouped_screenings = store.screenings_for(
                conn, [t["id"] for t in tasks]
            )
            for task in tasks:
                task["screenings"] = grouped_screenings.get(task["id"], [])
            return {"tasks": [_for_viewer(t, request) for t in tasks],
                    "counts": store.counts(conn, **seen)}
        finally:
            conn.close()

    @app.post(
        "/api/tasks/{task_id}/verdict", dependencies=[Depends(_from_the_dashboard)]
    )
    def set_verdict(task_id: int, body: VerdictBody, request: Request):
        conn = with_conn()
        try:
            # The dashboard and the mobile app are the human-facing surfaces;
            # which human is the token's role.
            store.require_visible(conn, task_id, **visibility(request))
            return _for_viewer(store.set_verdict(
                conn,
                task_id,
                body.verdict,
                body.note,
                actor=_VERDICT_ACTORS.get(remoteauth.role_of(request.scope), store.HUMAN),
                preview_version=body.preview_version,
            ), request)
        finally:
            conn.close()

    @app.post(
        "/api/tasks/{task_id}/archive", dependencies=[Depends(_from_the_dashboard)]
    )
    def archive(task_id: int, body: ArchiveBody):
        conn = with_conn()
        try:
            return store.archive_task(conn, task_id, body.reason)
        finally:
            conn.close()

    @app.post("/api/tasks/share", dependencies=[Depends(_from_the_dashboard)])
    def share(body: ShareBody):
        """Owner only: not in remoteauth's tester allowlist, so a restricted
        token never reaches this. Unknown ids are ignored, not refused."""
        conn = with_conn()
        try:
            return {"changed": store.set_shared(conn, body.ids, body.shared)}
        finally:
            conn.close()

    @app.get(
        "/api/tasks/{task_id}/preview/{version}",
        dependencies=[Depends(_from_the_dashboard)],
    )
    def get_preview_source(task_id: int, version: int, request: Request):
        """The raw document for the Source view, read from our own store.

        Deliberately separate from the preview origin (`/p/{task_id}/...`)
        that the iframe points at: `fetch` is subject to CORS, and that
        origin sends no Access-Control-Allow-Origin on purpose, so a
        cross-origin fetch against it is blocked by the browser. Serving the
        same bytes from here, same-origin with the dashboard, sidesteps that
        without loosening the preview origin at all. Guarded the same as the
        mutating routes: the custom header forces a preflight, and the
        preflight fails for anyone but the dashboard itself.

        This is the one place in the design where agent-authored HTML
        crosses onto the protected origin, so the response is hardened even
        though the header guard already keeps a browser from being navigated
        here: nosniff (stamped app-wide) plus a CSP that permits nothing and
        sandboxes the document if anything ever does render it.
        """
        conn = with_conn()
        try:
            store.require_visible(conn, task_id, **visibility(request))
            preview = store.get_preview(conn, task_id, version)
            return PlainTextResponse(
                preview["html"],
                headers={"Content-Security-Policy": SOURCE_CSP},
            )
        finally:
            conn.close()

    @app.get("/api/config")
    async def get_config(request: Request):
        """Where the servers actually are, not what the file prefers.

        The dashboard builds every preview URL from `preview_port`, so when a
        flag or a fallback moves the servers, reporting the file's value sends
        `Open ↗` to whatever else is on the configured port — in practice
        another eyeball instance, which answers about a task of its own.

        `live_ports` is None for anything embedding this app without servers,
        and then the file is the only truth there is.
        """
        values = config.load(eyeball_dir)
        if live_ports is not None:
            values["port"], values["preview_port"] = live_ports
        # Response-only, and deliberately not a `config.DEFAULTS` key: the
        # dashboard needs to know whether to render the drawer, but the
        # capability to spawn shells must not be switchable by an HTTP
        # request. `ConfigBody` has no such field, so PUT still refuses it.
        values["terminal"] = app.state.terminals is not None
        values["chat_agents"] = (
            [] if is_restricted(request) else [kind.id for kind in app.state.chat_kinds.values() if kind.cli()]
        )
        values["voice"] = False
        if (
            app.state.voice
            and not is_restricted(request)
            and remoteauth.may_use_voice(remoteauth.role_of(request.scope))
        ):
            # Asked on every load: the re-probe in current_status() is how
            # voice comes back once transcribe starts, without a restart.
            client = app.state.voice_client
            status = (
                await client.current_status()
                if client is not None
                else app.state.voice_absent_status
            )
            values["voice_status"] = status
            values["voice"] = status == "ready"
            if status != "ready":
                values["voice_help"] = VOICE_HELP_URL
            if status == "error":
                # `error` has several causes; the mic names the real one.
                # The client's reasons are fixed sentences and never hold
                # the token.
                reason = (
                    getattr(client, "reason", None)
                    if client is not None
                    else VOICE_SETTINGS_INVALID
                )
                if reason:
                    values["voice_reason"] = reason
        values["role"] = remoteauth.role_of(request.scope)
        # Response-only, like `role`: identity and label for the phone.
        values["server_id"] = config.server_id(eyeball_dir)
        values["project"] = config.project_name(eyeball_dir)
        values["terminal_lock"] = access.lock_state(request)  # response-only
        if not is_restricted(request):
            # Read each time: a manager comes and goes without this server.
            # A remote caller is not offered one that listens on loopback only.
            manager, remote = hostservers.manager(), remoteauth.is_remote(request.scope)
            reachable = manager is not None and (manager.remote or not remote)
            values["manager_port"] = manager.port if reachable else None
            # On this computer it always speaks plain http. None where it did
            # not say: then the page takes its own scheme.
            values["manager_scheme"] = (
                (manager.scheme or None if remote else "http") if reachable else None
            )
        if is_restricted(request):
            # The middleware already refuses every terminal route to a
            # tester; this keeps the dashboard from offering one.
            values["terminal"] = False
            values["voice"] = False
        return values

    app.get("/api/phone-link/all", dependencies=[Depends(_from_the_dashboard)])(
        access.get_phone_link_all
    )

    @app.get("/api/phone-link")
    def get_phone_link(
        request: Request,
        x_eyeball_terminal_unlock: str | None = Header(default=None),
    ):
        """What the dashboard encodes into the QR code the phone scans.

        Owner only: the answer contains the owner token. A loopback-only
        server has no token to hand out, so it says how to get one.
        """
        if remoteauth.role_of(request.scope) != remoteauth.OWNER:
            raise PermissionDenied("the phone link is for the owner only")
        _action_unlock_required(request, x_eyeball_terminal_unlock)
        if keyring is None:
            return JSONResponse(
                {
                    "detail": "this server only listens on loopback; restart "
                    "it with --host tailscale so a phone can reach it"
                },
                status_code=409,
                headers=access.NO_STORE,
            )
        # The token this very request signed in with: a repo's own old one
        # must not be traded for the machine's.
        token = keyring.owner_token_for(request.scope)
        if token is None:
            raise PermissionDenied("the owner token was just rotated; sign in again")
        # TLS is a property of how serve is bound, not of this request: in
        # TLS mode the owned window reads us over plain http on 127.0.0.1
        # while every host handed to the phone only speaks https. cmd_serve
        # passes the certificate (flag or config); config is the fallback
        # for an app built without it.
        cert = tls_cert
        if cert is None:
            server = config.load_server(eyeball_dir)
            if server.get("tls_cert") and server.get("tls_key"):
                cert = server["tls_cert"]
        tls = cert is not None
        hosts: list[str] = []

        def add(name: str) -> None:
            if not name or name in hosts:
                return
            if _is_loopback_name(name) or _is_wildcard_name(name):
                return
            if guard_allowed is not None and not _host_is_allowed(name, guard_allowed):
                return
            hosts.append(name)

        add(_host_name(request.headers.get("host", "")))
        if tls:
            cert_name = Path(cert).name
            # A Tailscale certificate is named after the host it covers;
            # any other filename says nothing about a name, so skip it.
            if cert_name.endswith(".crt"):
                add(cert_name[: -len(".crt")])
        for name in allowed_hosts or ():
            add(_host_name(name))
        add(socket.gethostname())
        if not tls:
            # IP literals pass the Host guard, so there is a working
            # default even when the dashboard is read over loopback. Not in
            # TLS mode: no certificate covers an address.
            bound = _host_name(bind_host or "")
            try:
                specific = not ipaddress.ip_address(bound).is_unspecified
            except ValueError:
                specific = False
            if bind_host == cli.TAILSCALE:
                add(cli.tailscale_address() or "")
            else:
                for address in [bound] if specific else _local_ipv4_addresses():
                    add(address)
        port = live_ports[0] if live_ports is not None else config.load(eyeball_dir)["port"]
        body = {
            "hosts": hosts,
            "port": port,
            "secure": request.url.scheme == "https" or tls,
            "token": token,
            # One-time, 10 minutes: scanning the QR lets the phone in without
            # a visit to the Devices panel. Only the owner can read this.
            **({"pair": devices.mint_pairing()} if devices is not None else {}),
        }
        return JSONResponse(body, headers=access.NO_STORE)

    @app.get("/api/inbox", dependencies=[Depends(_from_the_dashboard)])
    def get_inbox(request: Request):
        _owner_only(request, "the inbox")
        conn = with_conn()
        try:
            return {"items": store.list_inbox(conn)}
        finally:
            conn.close()

    @app.get("/api/files/tree", dependencies=[Depends(_from_the_dashboard)])
    def get_files_tree(request: Request, checkout: str | None = None):
        _owner_only(request, "files")
        checkout = files_mod.checkout_for(eyeball_dir.parent, checkout)
        notes = manifest_mod.summaries(checkout)
        rows = []
        for rel in files_mod.tracked(checkout):
            if files_mod.is_secret(rel):
                continue
            try:
                size = (checkout / rel).lstat().st_size
            except OSError:
                continue  # tracked but gone from the working tree
            note = (notes or {}).get(rel)
            rows.append({
                "path": rel, "size": size, "category": files_mod.category(rel),
                "test": files_mod.is_test(rel),
                "summary": note["summary"] if note else None,
                "stale": bool(note and note["stale"]),
            })
        branch, commit = files_mod.head(checkout)
        return {"checkout": str(checkout), "branch": branch, "commit": commit,
                "manifest": notes is not None, "files": rows}

    @app.get("/api/tasks/{task_id}/files", dependencies=[Depends(_from_the_dashboard)])
    def get_task_files(task_id: int, request: Request):
        _owner_only(request, "files")
        conn = with_conn()
        try:
            task = store.get_task(conn, task_id)
        finally:
            conn.close()
        checkout = files_mod.checkout_for_branch(eyeball_dir.parent, task["branch"])
        declared = list(task["files"])
        rows = []
        for rel in declared:
            try:
                files_mod.resolve(checkout, rel)
                openable, reason = True, None
            except (NotFound, PermissionDenied) as exc:
                openable, reason = False, str(exc)
            rows.append(_task_file_row(rel, True, openable, reason))
        anchored = bool(task["commit_anchored"])
        if anchored:
            for rel in _commit_paths(checkout, task["commit_sha"]):
                # A secret's name is never listed, declared or not.
                if rel in declared or files_mod.is_secret(rel):
                    continue
                try:
                    files_mod.resolve(checkout, rel)
                    openable, reason = True, None
                except (NotFound, PermissionDenied) as exc:
                    openable, reason = False, str(exc)
                rows.append(_task_file_row(rel, False, openable, reason))
        return {"checkout": str(checkout), "anchored": anchored, "files": rows}

    @app.get("/api/files/content", dependencies=[Depends(_from_the_dashboard)])
    def get_file_content(request: Request, path: str, checkout: str | None = None):
        _owner_only(request, "files")
        root = files_mod.checkout_for(eyeball_dir.parent, checkout)
        info = files_mod.read(root, path)
        branch, commit = files_mod.head(root)
        return {**info, "checkout": str(root), "branch": branch, "commit": commit}

    # No _from_the_dashboard: <img>/<audio>/<video> cannot send the header (same
    # as the room audio route). The owner-role check below still applies, and a
    # cross-origin page cannot read the response (no CORS).
    @app.get("/api/files/raw")
    def get_file_raw(request: Request, path: str, checkout: str | None = None):
        _owner_only(request, "files")
        root = files_mod.checkout_for(eyeball_dir.parent, checkout)
        target = files_mod.resolve(root, path)
        # FileResponse answers Range requests (206); nosniff is stamped app-wide.
        return FileResponse(
            target, media_type=files_mod.media_type(path),
            headers={"cache-control": "no-store", "content-security-policy": "sandbox"},
        )

    @app.get("/api/inbox/{item_id}", dependencies=[Depends(_from_the_dashboard)])
    def get_inbox_item(item_id: str, request: Request):
        _owner_only(request, "the inbox")
        conn = with_conn()
        try:
            return store.get_inbox_item(conn, item_id)
        finally:
            conn.close()

    @app.post("/api/inbox/{item_id}/dismiss", dependencies=[Depends(_from_the_dashboard)])
    def dismiss_inbox_item(item_id: str, request: Request):
        _owner_only(request, "the inbox")
        conn = with_conn()
        try:
            store.dismiss_item(conn, item_id)
        finally:
            conn.close()
        return Response(status_code=204)

    @app.post("/api/push/tokens", dependencies=[Depends(_from_the_dashboard)])
    def add_push_token(body: PushTokenBody, request: Request):
        _owner_only(request, "phone notifications")
        conn = with_conn()
        try:
            device = remoteauth.device_of(request.scope)
            store.add_push_token(conn, body.token, device["id"] if device else None)
        finally:
            conn.close()
        return Response(status_code=204)

    @app.delete("/api/push/tokens", dependencies=[Depends(_from_the_dashboard)])
    def remove_push_token(body: PushTokenBody, request: Request):
        _owner_only(request, "phone notifications")
        conn = with_conn()
        try:
            store.remove_push_token(conn, body.token)
        finally:
            conn.close()
        return Response(status_code=204)

    def lockout_buzz() -> None:
        if config.load(eyeball_dir)["buzz"]:
            buzz("lockout")

    access.install_access_routes(
        app, keyring=keyring, devices=devices, lock=terminal_lock,
        on_lockout=lockout_buzz,
    )

    @app.put("/api/config")
    async def put_config(body: ConfigBody):
        """Write the human's preferences to the file.

        Ports are dropped while `live_ports` is in effect. GET reports where
        the servers really are, so a client that echoed what it just read
        would persist a one-off fallback port as this repo's stated
        preference — and it could not take effect before a restart anyway.
        Editing the file by hand remains the way to change the preference.
        """
        values = {k: v for k, v in body.model_dump().items() if v is not None}
        if live_ports is not None:
            values.pop("port", None)
            values.pop("preview_port", None)
        saved = await asyncio.to_thread(config.save, eyeball_dir, values)
        return saved

    @app.get("/api/events")
    async def events(request: Request):
        tester = is_restricted(request)
        owner_stream = remoteauth.role_of(request.scope) == remoteauth.OWNER

        async def services_snapshot() -> str:
            """Total by contract: `_event_stream` needs a fingerprint, never a raise.

            A `services.json` an agent just edited, or a `url` in it that is
            not a valid URL, is data this closure does not control — and one
            bad probe killing the whole SSE connection (tasks included, for
            every open tab) would be a worse failure than a stale dot in the
            services strip. `probe()` already turns a malformed url into
            "down" rather than raising, but the broad except below is the
            backstop for whatever else `supervisor.status` might someday do.
            """
            try:
                declared = services_mod.load(eyeball_dir)
            except services_mod.Invalid as exc:
                # A file that just became unparseable is itself a change
                # the strip needs to hear about.
                # A tester hears that it changed, not what the parse said.
                return "invalid" if tester else f"invalid:{exc}"
            try:
                rows = await supervisor.status(declared)
                if tester:
                    # Failure text, exit codes and phases are the owner's;
                    # a status light only needs name and state.
                    return json.dumps([[r["name"], r["state"]] for r in rows])
                return supervisor_mod.fingerprint(rows)
            except Exception as exc:
                return "error" if tester else f"error:{exc}"

        async def screener_snapshot() -> str:
            try:
                if tester:
                    return json.dumps(
                        restricted_batch(request, screener.status()), sort_keys=True, default=str
                    )
                return screener.fingerprint()
            except Exception as exc:
                return "error" if tester else f"error:{exc}"

        async def devices_snapshot() -> str:
            return devices.fingerprint()

        async def room_snapshot() -> str:
            # The same for every role: a fingerprint carries no text.
            conn = with_conn()
            try:
                return room_mod.fingerprint(conn)
            finally:
                conn.close()

        async def sends_snapshot() -> str:
            conn = with_conn()
            try:
                return str(store.latest_file_seq(conn))
            finally:
                conn.close()

        async def terminals_snapshot() -> str:
            return terminals_fingerprint(app.state.terminals, app.state.handoffs)

        def should_stop() -> bool:
            """Has the server begun shutting down?

            Read from `app.state` at request time rather than captured at
            construction, because `create_app` runs before the
            `uvicorn.Server` that owns the flag exists. Absent — anything
            embedding this app without a server — means "never stop", which
            is the old behaviour.
            """
            ask = getattr(app.state, "should_stop", None)
            return ask is not None and ask()

        return StreamingResponse(
            _event_stream(
                db,
                services_snapshot=services_snapshot,
                screener_snapshot=screener_snapshot,
                devices_snapshot=devices_snapshot if owner_stream and devices else None,
                room_snapshot=room_snapshot,
                sends_snapshot=sends_snapshot if owner_stream else None,
                terminals_snapshot=(
                    terminals_snapshot if owner_stream and app.state.terminals is not None else None
                ),
                should_stop=should_stop,
                **visibility(request),
            ),
            media_type="text/event-stream",
        )

    def _require_service(name: str) -> services_mod.Service:
        for service in services_mod.load(eyeball_dir):
            if service.name == name:
                return service
        raise NotFound(f"no service named {name!r} in .eyeball/services.json")

    @app.get("/api/services")
    async def list_services(request: Request):
        """Every declared service with its live status.

        A broken services file comes back as `error` with an empty list
        rather than a 4xx: the dashboard asked a perfectly good question,
        and the useful answer is the parse error rendered in the strip
        where the services would have been.
        """
        try:
            declared = services_mod.load(eyeball_dir)
        except services_mod.Invalid as exc:
            if is_restricted(request):
                # The parse message carries absolute paths.
                return {
                    "services": [],
                    "error": "the services file is invalid \u2014 ask the owner",
                }
            return {"services": [], "error": str(exc)}
        rows = await supervisor.status(declared)
        if is_restricted(request):
            # Commands, paths, pids and failure detail are the owner's;
            # a tester gets what a status light and a log need.
            by_name = {s.name: s for s in declared}
            rows = [{
                "name": row["name"],
                "url": row["url"],
                "state": row["state"],
                "has_logs": bool(by_name[row["name"]].container)
                or supervisor.has_log(row["name"]),
            } for row in rows]
        return {"services": rows, "error": None}

    @app.post(
        "/api/services/{name}/start", dependencies=[Depends(_from_the_dashboard)]
    )
    async def start_service(
        request: Request,
        name: str,
        unlock: str | None = Depends(_action_unlock_required),
    ):
        """Launch a service's start sequence and return at once.

        202, not 200: a sequence may bring a database up and run migrations
        before anything serves, which can take minutes. The request cannot
        hold that open, so the strip watches the rest over SSE.

        Still no request body, and that remains the point: the browser
        names a service, and the commands come from `.eyeball/services.json`
        on disk. A route that accepted one would make this a remote shell
        on a well-known localhost port.
        """
        service = _require_service(name)
        supervisor.start_in_background(service)
        _touch_unlock(request, unlock)
        return JSONResponse(
            status_code=202, content=(await supervisor.status([service]))[0]
        )

    @app.post(
        "/api/services/{name}/stop", dependencies=[Depends(_from_the_dashboard)]
    )
    async def stop_service(
        request: Request,
        name: str,
        unlock: str | None = Depends(_action_unlock_required),
    ):
        """Stop a service: run its declared stop steps, then escalate.

        The ownership check is no longer the whole rule. A container-backed
        service is stopped by its command and eyeball owns no pid at all —
        so the refusal is now narrower and more honest: 409 only when there
        is genuinely nothing to do. Signalling is still confined to a pid we
        spawned ourselves.

        Three things count as something to do, and the third is easy to
        miss: a sequence of eyeball's own still in flight. Mid-start a
        service is not owned yet — the last step, the one eyeball holds,
        has not spawned — so a start that is still running its migrations
        would answer 409 on the ownership test alone, and Stop would be
        unable to abort the one thing Stop most needs to abort. The strip
        offers Stop for the whole duration of a sequence precisely so that
        abort is reachable; refusing it here would put the error banner
        back in its place.

        Ordering trap, documented rather than fixed in this pass:
        `_require_service` runs FIRST, so a service deleted from
        `services.json` while eyeball was running it answers 404, not
        "stopped". Eyeball is then holding a live detached process with
        no UI left to stop it — the service has no row in the strip
        either, since the strip lists what is declared. Recovering means
        putting the entry back in `services.json` and clicking Stop, or
        killing it by hand.
        """
        service = _require_service(name)
        if (
            supervisor.owned(name) is None
            and not service.stop
            and supervisor.phase(name) is None
        ):
            raise Conflict(
                f"eyeball did not start {name!r} and no stop steps are "
                f"declared for it, so there is nothing it can do — stop it "
                f"where you started it."
            )
        supervisor.stop_in_background(name, service)
        _touch_unlock(request, unlock)
        return JSONResponse(
            status_code=202, content=(await supervisor.status([service]))[0]
        )

    @app.get(
        "/api/services/{name}/logs", dependencies=[Depends(_from_the_dashboard)]
    )
    def service_logs(
        request: Request, name: str, lines: int = supervisor_mod.DEFAULT_TAIL_LINES
    ):
        """The tail of a declared service's log file, as plain text.

        Declared, not owned: a log outlives the process that wrote it, and
        the tail of a service that just died is the single most useful
        thing on the panel — the strip opens this pane by itself on
        `exited`. Reading it must not depend on eyeball still holding the
        pid.

        Behind the dashboard header like the mutating routes, even though
        it only reads. A log is repo content — stack traces, env-shaped
        strings, urls — and this one is served from a well-known
        localhost port that any page in the browser can reach.

        A service that declares `container` reads Docker's log instead; see containerlog.
        """
        try:
            service = _require_service(name)
        except services_mod.Invalid:
            if is_restricted(request):
                # The parse message carries commands and absolute paths.
                return PlainTextResponse(
                    "the services file is invalid \u2014 ask the owner"
                )
            raise
        if service.container:
            return PlainTextResponse(containerlog.tail(service.container, lines))
        return PlainTextResponse(supervisor.tail(name, lines))

    def _env_file(name: str) -> Path:
        return services_mod.env_file_path(_require_service(name), eyeball_dir.parent)

    def _read_env(path: Path) -> tuple[str | None, dict]:
        """The file's text and the body describing it, or None and an empty body.

        Read once as bytes — `revision` must be the hash of exactly what
        is on disk (see `_env_revision`), and reading it a second way to
        get the text would risk seeing a different version of the file if
        something else writes between the two reads.
        """
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return None, {"path": str(path), "exists": False,
                          "revision": ENV_ABSENT, "entries": []}
        except OSError as exc:
            raise ValidationError(f"could not read {path}: {exc.strerror or exc}") from exc
        text = raw.decode("utf-8")
        return text, {
            "path": str(path),
            "exists": True,
            "revision": _env_revision(raw),
            "entries": [
                {"key": e.key, "value": e.value, "line": e.line,
                 "editable": e.editable, "reason": e.reason}
                for e in envfile.parse(text)
            ],
        }

    @app.get(
        "/api/services/{name}/env", dependencies=[Depends(_from_the_dashboard)]
    )
    def read_env(
        request: Request,
        name: str,
        unlock: str | None = Depends(_action_unlock_required),
    ):
        """The service's env file, listed.

        Behind the dashboard header like every mutating route, even though
        it only reads: this is the one response that carries secrets, and the
        header is what makes a cross-origin page unable to read it.
        """
        body = _read_env(_env_file(name))[1]
        _touch_unlock(request, unlock)
        return body

    def _guard(path: Path, revision: str) -> str:
        """The file's current text, or 409 if it moved since the caller looked."""
        text, body = _read_env(path)
        if body["revision"] != revision:
            raise Conflict({"message": f"{path} changed since you opened it",
                            "entries": body["entries"],
                            "revision": body["revision"]})
        return text or ""

    def _guarded_write(path: Path, revision: str, mutate) -> dict:
        """Guard, mutate, and write as one section, under one lock.

        `_ENV_LOCK` is held across the whole sequence, not just the guard's
        read: the race that loses a write is between one request's guard
        check and another request's write landing, and only holding the
        lock over both closes it. Centralised here, once, rather than
        repeated at each of the two call sites below, so there is exactly
        one place that could forget to take it.
        """
        with _ENV_LOCK:
            text = _guard(path, revision)
            updated = mutate(text)
            _write_env_atomically(path, updated)
        return _read_env(path)[1]

    @app.put(
        "/api/services/{name}/env", dependencies=[Depends(_from_the_dashboard)]
    )
    def write_env(
        request: Request,
        name: str,
        body: EnvWriteBody,
        unlock: str | None = Depends(_action_unlock_required),
    ):
        """Set one key.

        This route takes a body where `start` and `stop` refuse one, and the
        difference is worth stating rather than discovering: a command must
        come from disk because the browser has no business supplying one,
        whereas a value is browser-originated by definition. The rule
        underneath is unchanged — the browser names a service and a key, and
        the *path* comes from `services.json`. Nothing in this body can
        redirect the write.
        """
        path = _env_file(name)

        def mutate(text: str) -> str:
            try:
                return envfile.set_value(text, body.key, body.value)
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc

        written = _guarded_write(path, body.revision, mutate)
        _touch_unlock(request, unlock)
        return written

    @app.delete(
        "/api/services/{name}/env/{key}", dependencies=[Depends(_from_the_dashboard)]
    )
    def delete_env(
        request: Request,
        name: str,
        key: str,
        revision: str,
        unlock: str | None = Depends(_action_unlock_required),
    ):
        """Remove one key. The path still comes from disk, not from the caller."""
        path = _env_file(name)

        def mutate(text: str) -> str:
            try:
                return envfile.remove(text, key)
            except KeyError:
                raise NotFound(f"{path} has no key {key!r}") from None
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc

        written = _guarded_write(path, revision, mutate)
        _touch_unlock(request, unlock)
        return written

    @app.get("/api/screener")
    def screener_info(request: Request):
        """Whether the button can exist, and what the current batch is doing.

        Unguarded like /api/services: nothing here is a secret or a
        mutation, and the strip needs it before any click happens.
        """
        availability = screener.availability()
        batch = screener.status()
        if is_restricted(request):
            # Log paths, usage and cost are the owner's.
            return {
                "available": availability["available"],
                "reason": availability.get("reason"),
                "batch": restricted_batch(request, batch),
            }
        return {**availability, "batch": batch}

    @app.post("/api/screenings", dependencies=[Depends(_from_the_dashboard)])
    async def start_screenings(body: ScreenBody):
        """Dispatch one screening batch. 202: the session outlives the request.

        The browser names task ids and nothing else — URLs, prompts and
        file paths all come from the server's own store and config, the
        same rule that keeps start/stop bodyless.

        `async def`, not `def`: the real `Screener.start_batch` calls
        `asyncio.get_running_loop()` to launch the batch's background task,
        and a sync route runs in a threadpool with no running loop for it
        to find.
        """
        conn = with_conn()
        try:
            if store.probe_ids(conn, body.task_ids):
                raise ValidationError(screener_mod.PROBE_REFUSAL)
        finally:
            conn.close()
        batch = screener.start_batch(body.task_ids)
        return JSONResponse(status_code=202, content=jsonable(batch))

    @app.get(
        "/api/screenings/{screening_id}/shot/{name}",
        dependencies=[Depends(_from_the_dashboard)],
    )
    def screening_shot(screening_id: int, name: str, request: Request):
        """One evidence image. Guarded: evidence renders repo content."""
        if Path(name).name != name or not name:
            raise ValidationError("screenshot names are plain filenames")
        conn = with_conn()
        try:
            screening = store.get_screening(conn, screening_id)
            if store.hidden_ids(conn, [screening["task_id"]], **visibility(request)):
                # Same body as a screening that does not exist.
                raise NotFound(f"no screening with id {screening_id}")
        finally:
            conn.close()
        path = (eyeball_dir / "screenings" / str(screening["task_id"])
                / str(screening_id) / name)
        if not path.is_file():
            raise NotFound(f"screening {screening_id} has no image {name!r}")
        return FileResponse(path, media_type="image/png")

    @app.get("/api/docs", dependencies=[Depends(_from_the_dashboard)])
    def list_docs():
        """The strip's listing. Guarded like the env routes: titles and
        descriptions are repo content. Paths never leave the server —
        the ids are the whole address a browser gets."""
        groups = docsources.discover(eyeball_dir, home=doc_home)
        for group in groups:
            group.pop("root", None)
            for doc in group["docs"]:
                doc.pop("path", None)
        return {"groups": groups}

    if terminal:
        terminals = app.state.terminals
        tickets = app.state.tickets
        handoffs = app.state.handoffs
        questions = app.state.questions
        lock = app.state.terminal_lock
        def _handoff_row(h) -> dict | None:
            """What the tab strip needs of a handoff session, and no more:
            the requester, cwd and output tail stay on the token routes."""
            if h is None:
                return None
            return {
                "id": h.id, "command": h.command, "reason": h.reason,
                "state": h.state(), "outcome": h.outcome, "exit_status": h.exit_status,
            }

        def _require_session(session_id: str) -> terminal_mod.Session:
            session = terminals.get(session_id)
            if session is None:
                raise NotFound(f"no terminal session {session_id!r}")
            return session

        def _put_away_over(session) -> None:
            """Takes the questions that are over out of the inbox. Never
            fails: Claude's hooks wait for the routes that call it."""
            items = questions.over_items(session)
            if not items:
                return
            try:
                conn = with_conn()
                try:
                    for item_id in items:
                        try:
                            store.dismiss_item(conn, item_id)
                        except NotFound:
                            pass  # put away long ago
                finally:
                    conn.close()
            except Exception:
                logger.exception("could not put a question away in the inbox")

        async def _reap() -> None:
            # Before the terminals go: nobody reports a Claude that was killed.
            for row in terminals.list():
                session = terminals.get(row["id"])
                if row["exited"]:
                    questions.end(session)
                _put_away_over(session)
            await terminals.reap(questions.blocks_text)
            _put_away_stale()

        def _put_away_stale() -> None:
            """Takes every notice out of the inbox that no question or notice
            of a live terminal stands behind, however it was left there. Not
            async, and neither is what stores an item and names it to the
            book: so no item of this moment is taken for a stale one."""
            keep = {item for session in terminals.live_sessions()
                    for item in questions.kept_items(session)}
            try:
                _dismiss_other_permissions(keep)
            except Exception:
                logger.exception("could not put old notices away in the inbox")

        @app.post(
            "/api/terminal/sessions",
            status_code=201,
            dependencies=[Depends(_from_the_dashboard), Depends(_unlock_required)],
        )
        async def open_session():
            await _reap()
            session = terminals.create()
            return {
                "id": session.id,
                "created_at": session.created_at,
                "exited": False,
                "exit_status": None,
                "clients": 0,
                "foreground_agent": terminal_mod.foreground_agent(session),
                "at_prompt": terminal_mod.at_prompt(session),
                "label": session.label,
                "kept": session.keep,
            }

        @app.get(
            "/api/terminal/sessions",
            dependencies=[Depends(_from_the_dashboard)],
        )
        async def list_sessions():
            await _reap()
            return {
                "sessions": [
                    {**row, "handoff": _handoff_row(handoffs.for_session(row["id"]))}
                    for row in terminals.list()
                ]
            }

        @app.delete(
            "/api/terminal/sessions/{session_id}",
            dependencies=[Depends(_from_the_dashboard), Depends(_unlock_required)],
        )
        async def close_session(session_id: str):
            session = _require_session(session_id)
            await terminals.kill(session_id)
            questions.end(session)
            _put_away_over(session)
            return {"ok": True}

        @app.post(
            "/api/terminal/sessions/{session_id}/ticket",
            dependencies=[Depends(_from_the_dashboard)],
        )
        async def issue_ticket(session_id: str, unlock: str | None = Depends(_unlock_required)):
            _require_session(session_id)
            # The ticket carries the unlock it was issued under, so the
            # socket it opens closes when that unlock ends.
            # Attaching is no use of it: a window does that by itself, again
            # and again, after a lost connection.
            ticket = tickets.issue(session_id, holder=unlock)
            return {"ticket": ticket, "expires_in": tickets.ttl}

        def _clamp_size(value: object) -> int:
            """Clamp one resize dimension into a range the pty can take.

            `struct.pack`'s `H` format only holds 0..65535, and a
            negative or huge value from an untrusted browser tab must
            not reach it as an uncaught `struct.error`. Out of range is
            clamped rather than rejected: 2 is `set_winsize`'s own floor
            (a 1-row pty would destroy the drawer's collapsed peek), and
            1000 is far beyond any real screen while staying safely
            inside `H`'s range.

            A value that is not a number at all is NOT clamped — `int()`
            raises and the caller drops the whole frame. Coercing it to
            the floor was worse than useless: one client's size applies to
            every viewer attached to the session, so
            `{"resize": {"cols": "abc", "rows": "abc"}}` reflowed
            everyone's shell to a 2x2 pty. A frame nobody can read is not
            a request for the smallest possible terminal.
            """
            return max(2, min(1000, int(value)))

        @app.websocket("/api/terminal/ws")
        async def terminal_socket(
            socket: WebSocket, ticket: str = "", passive: str = ""
        ):
            # Origin checked BEFORE the ticket is redeemed: redeeming
            # first would spend a legitimate, single-use ticket on a
            # request that was always going to be refused for its
            # Origin, forcing the real tab to mint another one.
            if not _origin_ok(socket):
                # 1008 policy violation, before accept: an unaccepted
                # socket tells a drive-by page nothing about which check
                # it failed — bad Origin and bad ticket look identical.
                await socket.close(code=1008)
                return
            redeemed = tickets.redeem_full(ticket)
            if redeemed is None:
                await socket.close(code=1008)
                return
            session_id, holder = redeemed
            # A remote socket needs a ticket issued under an unlock that is
            # still live for this same device; a loopback ticket (no
            # holder) never opens a remote socket.
            if remoteauth.is_remote(socket.scope) and (
                holder is None
                or not lock.book.valid(holder, _unlock_key(lock, socket.scope))
            ):
                await socket.close(code=1008)
                return
            session = terminals.get(session_id)
            if session is None:
                await socket.close(code=1008)
                return

            read_only = passive == "1"
            await socket.accept()
            client = session.attach(80, 24, passive=read_only)
            if not read_only:
                session.apply_client_size()

            # Set by whichever of `pump_out` / `wait_for_exit` closes the
            # socket first, and checked by the other before it tries to.
            # The two close for unrelated reasons (this viewer fell
            # behind vs. the shell ended) and must not both act: a
            # second `send`/`close` on an already-closed socket raises
            # `RuntimeError`, which neither side recovers from. Reading
            # and setting this never straddles an `await`, so plain
            # cooperative scheduling — not a lock — is what keeps it
            # race-free.
            socket_closed = False

            async def pump_out():
                """Forward pty output to the browser.

                The ONLY consumer of `client.queue` and the ONLY writer
                of session output to the socket. `wait_for_exit` below
                never sends a byte itself; it only waits
                (`queue.join()`) for this pump to finish writing
                everything already queued, which is what lets the exit
                frame it sends be provably ordered after the last byte
                of output rather than racing it — two independent
                readers of the same queue give no such guarantee, since
                `asyncio.Queue` orders values, not which task drains
                them.

                `task_done()` after every `get()` — including the `None`
                sentinel below — is what makes `queue.join()` mean
                anything; skipping it on any path would leave
                `wait_for_exit` blocked on `join()` forever.

                `None` is the eviction sentinel (see `Client` in
                terminal.py): `_deliver` (reached from `_fan_out` and
                `_tell_passive_viewers`) queues it, and ONLY it queues
                it, the moment this client is dropped for falling
                behind — a natural session exit never does. So reaching
                this point always means this viewer was evicted, never
                that the session ended, and the socket is closed here
                with 1013 (Try Again Later) rather than left open with a
                dead pump behind it: silence with no producer is worse
                for a feature whose point is staying attached from
                across a tunnel than a visible drop the browser can
                react to by reattaching, which 1013 says is exactly the
                right move (the shell is still alive; this is only a
                slow viewer being cut loose). That is also why it is a
                different code from `wait_for_exit`'s close below — the
                browser must be able to tell "reattach" from "it's
                gone."
                """
                while True:
                    chunk = await client.queue.get()
                    if chunk is None:
                        client.queue.task_done()
                        nonlocal socket_closed
                        if not socket_closed:
                            socket_closed = True
                            await socket.close(code=1013)
                        break
                    if isinstance(chunk, str):
                        await socket.send_text(chunk)
                    else:
                        await socket.send_bytes(chunk)
                    client.queue.task_done()

            async def wait_for_exit():
                await session.exited.wait()
                # `join()` returns only once every frame already queued
                # has been popped AND marked done by `pump_out` — i.e.
                # actually written to the socket — so this exit frame is
                # provably the last thing sent for this client. Safe
                # against a frame arriving after `exited` is set:
                # `_finish()` only runs after `_detach_reader()` has
                # already removed the pty's read callback, so nothing can
                # call `_deliver` (via `_fan_out`) and therefore nothing
                # can `put` onto this queue once `exited` is set. No size
                # frame can arrive after exit either: `set_winsize`
                # returns once `master_fd < 0`, before it would call
                # `_tell_passive_viewers`. There is no race to lose.
                await client.queue.join()
                nonlocal socket_closed
                if socket_closed:
                    # This client was already evicted (see `pump_out`)
                    # and its socket closed with 1013 before the session
                    # went on to exit on its own; nothing left to say.
                    return
                socket_closed = True
                await socket.send_text(
                    json.dumps({"exit": {"status": session.exit_status}})
                )
                # A browser that never notices the exit frame would
                # otherwise leave this handler — and this client's
                # fan-out membership — alive behind a dead process
                # forever. Default close code (1000): the session ended
                # on its own, unlike `pump_out`'s 1013 above.
                await socket.close()

            outbound = asyncio.create_task(pump_out())
            watcher = asyncio.create_task(wait_for_exit())

            # The unlock this socket was ticketed under ending (idle,
            # locked, revoked, password changed) closes it with
            # TERMINAL_LOCKED_CODE. The book may fire the closer from a
            # worker thread (a sync route revoking a device), so it only
            # hops onto this loop; the close itself honours
            # `socket_closed` like the two closers above.
            loop = asyncio.get_running_loop()
            handler_live = True
            locking: list[asyncio.Task] = []

            async def close_locked():
                nonlocal socket_closed
                if socket_closed:
                    return
                socket_closed = True
                outbound.cancel()
                watcher.cancel()
                try:
                    await socket.close(code=TERMINAL_LOCKED_CODE)
                except Exception:
                    pass  # the client is already gone; nothing to tell it

            def close_locked_soon():
                if handler_live and not locking:
                    locking.append(asyncio.ensure_future(close_locked()))

            def unlock_ended():
                try:
                    loop.call_soon_threadsafe(close_locked_soon)
                except RuntimeError:
                    pass  # the loop is closed, and this socket with it

            unwatch = (
                lock.book.watch(holder, unlock_ended) if holder is not None else (lambda: None)
            )
            try:
                while True:
                    message = await socket.receive()
                    if message["type"] == "websocket.disconnect":
                        break
                    if read_only:
                        # A passive viewer (the phone app) only watches: its
                        # keystrokes and resizes are dropped here, so
                        # "read-only" never depends on the client behaving.
                        if watcher.done():
                            break
                        continue
                    if socket_closed or locking:
                        # Closing, for whatever reason: nothing more is typed.
                        if watcher.done():
                            break
                        continue
                    if holder is not None and (message.get("bytes") or message.get("text")):
                        # Input is terminal activity (a resize or the terminal's
                        # own answer is not, they come with every attach), and only a live unlock
                        # may type: checked before every write, because an
                        # idle-expired or stale token is otherwise only
                        # dropped at the next sweep. The device binding was
                        # checked at attach.
                        typed = message.get("bytes")
                        use = lock.book.touch if typed and termlock.typed_by_someone(typed) else lock.book.live
                        if not use(holder):
                            lock.book.revoke(holder)  # fires the closers, ours too
                            close_locked_soon()  # in case it had already gone
                            continue
                    if message.get("bytes"):
                        session.note_owner_input()
                        session.write(message["bytes"])
                    elif message.get("text"):
                        # Each text frame is parsed in its own guard: one
                        # malformed frame (bad JSON, a resize missing a
                        # key, a size of the wrong type) must not tear
                        # down an otherwise-healthy attachment. Applied
                        # atomically — both dimensions are validated
                        # before either is assigned — so a partially bad
                        # frame cannot leave `client.cols`/`client.rows`
                        # half updated.
                        try:
                            control = json.loads(message["text"])
                            size = control["resize"]
                            cols = _clamp_size(size["cols"])
                            rows = _clamp_size(size["rows"])
                            client.cols = cols
                            client.rows = rows
                            session.apply_client_size()
                        except (
                            ValueError,  # JSONDecodeError and int("abc")
                            KeyError,
                            TypeError,
                            struct.error,
                        ):
                            pass
                    if watcher.done():
                        break
            except WebSocketDisconnect:
                pass
            finally:
                # `detach` in its OWN finally, and the settling loop
                # catching `Exception` rather than a named pair. Starlette
                # can raise `RuntimeError` out of a send to a client that
                # vanished mid-shutdown, and anything that escaped the
                # loop below used to skip the detach entirely: the dead
                # client stayed in `_clients` forever, `client_count` never
                # returned to zero, the idle reaper could never collect the
                # session, and `apply_client_size` went on clamping the pty
                # to a departed viewer's size.
                try:
                    handler_live = False
                    unwatch()
                    outbound.cancel()
                    watcher.cancel()
                    # Settle both before touching the registry, the same
                    # cancel-then-await shape `Session.close` uses for its
                    # reaper: an unawaited cancelled task can still surface
                    # a real exception underneath the cancellation (e.g.
                    # `wait_for_exit`'s own `send_text`/`close` racing a
                    # client that vanished mid-shutdown), and leaving that
                    # unretrieved gets logged as an error at GC time
                    # instead of handled here.
                    for task in (outbound, watcher, *locking):
                        try:
                            await task
                        except (asyncio.CancelledError, WebSocketDisconnect):
                            # Routine: the viewer's socket went away. Not
                            # worth a log line, unlike anything below.
                            pass
                        except Exception:
                            logger.exception(
                                "terminal socket for session %s failed while "
                                "shutting down",
                                session.id,
                            )
                finally:
                    session.detach(client)

        @app.exception_handler(BodyTooLarge)
        async def _too_large(_: Request, exc: BodyTooLarge):
            return JSONResponse(status_code=413, content={"detail": f"{exc.noun} too large"})

        async def _from_the_requester(
            session_id: str, request: Request, limit: int, noun: str
        ) -> tuple[terminal_mod.Session, bytes]:
            """The loopback hook routes' lock and body: the live session the
            path names, proven by its reply token (no dashboard header and
            no cookie), and the request body read under a size cap. The hooks
            run on this computer (see `reply_base_url`), so a token that got
            out is of no use on another, not even to an owner's device."""
            if remoteauth.is_remote(request.scope):
                raise PermissionDenied("Claude's hooks report from this computer only")
            session = terminals.get(session_id)
            if session is None or session.exit_status is not None:
                raise NotFound(f"no terminal session {session_id!r}")
            supplied = request.headers.get("x-eyeball-reply-token", "").encode("latin-1", "replace")
            if not session.reply_token_matches(supplied):
                raise PermissionDenied("wrong reply token")
            return session, await read_capped(request, limit, noun)

        MAX_REPLY_BYTES = 256 * 1024

        @app.post("/api/terminal/sessions/{session_id}/replies")
        async def post_reply(session_id: str, request: Request):
            # Called by the Stop hook on loopback, so no dashboard header and
            # no cookie: the per-session token is the lock. It is what keeps
            # other local programs from making the owner's phone speak.
            session, body = await _from_the_requester(session_id, request, MAX_REPLY_BYTES, "reply")
            try:
                text = json.loads(body)["text"]
            except (ValueError, KeyError, TypeError):
                raise ValidationError('the body is {"text": "..."}') from None
            if not isinstance(text, str):
                raise ValidationError('the body is {"text": "..."}')
            if not text.strip():
                return Response(status_code=204)
            reply = session.add_reply(text)
            # The live frame has gone out. It is always kept for the phone;
            # only the push follows the "Buzz my phone" switch.
            try:
                conn = with_conn()
                try:
                    store.add_reply_item(
                        conn, reply["id"], session_id, reply["markdown"], reply["segments"],
                        keep=questions.helper_items(session),
                    )
                finally:
                    conn.close()
            except Exception:
                # the reply was already spoken; a full disk must not turn that into a 500
                logger.exception("could not keep reply %s in the inbox", reply["id"])
            else:
                if config.load(eyeball_dir)["buzz"]:
                    buzz("reply")
            return {"id": reply["id"]}

        MAX_NOTICE_BYTES = 16 * 1024

        @app.post("/api/terminal/sessions/{session_id}/notices")
        async def post_notice(session_id: str, request: Request):
            # Called by the Notification hook on loopback; same lock as replies.
            session, raw = await _from_the_requester(
                session_id, request, MAX_NOTICE_BYTES, "notice")
            try:
                body = json.loads(raw)
            except (ValueError, RecursionError):
                body = None
            # The owner is now being asked something in that tab, whether or
            # not the buzz is on: no wake-up may be typed over the prompt.
            # Before the body is validated on purpose: a malformed notice
            # still means a prompt may be on screen, and holding is the safe side.
            news = questions.notice(session, body if isinstance(body, dict) else {})
            message = body.get("message") if isinstance(body, dict) else None
            if not isinstance(message, str):
                raise ValidationError('the body is {"message": "..."}')
            # A question that `eyeball ask` reported has buzzed already.
            if not news or not message.strip():
                return Response(status_code=204)
            item_id = _keep_permission(session, message)
            questions.keep_notice(session, item_id)
            _put_away_over(session)
            return {"id": item_id}

        def _keep_permission(session: terminal_mod.Session, message: str) -> str | None:
            """An inbox item, and the buzz if that is on."""
            item_id = None
            try:
                conn = with_conn()
                try:
                    item_id = store.add_permission_item(
                        conn, session.id, message, keep=questions.open_items(session))["id"]
                finally:
                    conn.close()
            except Exception:
                logger.exception("could not keep a permission notice in the inbox")
            else:
                if config.load(eyeball_dir)["buzz"]:
                    buzz("permission")
            return item_id

        def _handoff_body(raw: bytes) -> dict:
            try:
                body = json.loads(raw)
            except ValueError:
                body = None
            if not isinstance(body, dict):
                raise HTTPException(status_code=422, detail="the body is a JSON object")
            return body

        # The next two are for a chat's routes too: `requester` is a terminal
        # session's id or a chat's, already proven by its token.
        async def _open_handoff(requester: str, raw: bytes) -> dict:
            body = _handoff_body(raw)
            command, reason, cwd = body.get("command"), body.get("reason"), body.get("cwd")
            if not (isinstance(command, str) and isinstance(cwd, str)
                    and (reason is None or isinstance(reason, str))):
                raise HTTPException(
                    status_code=422,
                    detail='the body is {"command": str, "reason": str|null, "cwd": str}',
                )
            await _reap()
            try:
                h = handoffs.open(requester, command, reason, cwd)
            except ValidationError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None
            return {"id": h.id, "session_id": h.session_id}

        def _read_handoff(requester: str, handoff_id: str) -> dict:
            h = handoffs.get(requester, handoff_id)
            if h is None:
                raise NotFound(f"no handoff {handoff_id!r}")
            return h.public()

        @app.post("/api/terminal/sessions/{requester}/handoffs", status_code=201)
        async def open_handoff(requester: str, request: Request):
            _, raw = await _from_the_requester(
                requester, request, handoff_mod.MAX_REQUEST_BYTES, "request")
            return await _open_handoff(requester, raw)

        @app.post("/api/terminal/sessions/{requester}/handoffs/events")
        async def post_handoff_event(requester: str, request: Request):
            session, raw = await _from_the_requester(
                requester, request, handoff_mod.MAX_REQUEST_BYTES, "event")
            body = _handoff_body(raw)
            name = body.get("event")
            if not isinstance(name, str):
                raise HTTPException(status_code=422, detail='the body is {"event": str}')
            questions.event(session, name, body)
            _put_away_over(session)
            return {"context": handoffs.event(requester, name)}

        @app.get("/api/terminal/sessions/{requester}/handoffs/{handoff_id}")
        async def get_handoff(requester: str, handoff_id: str, request: Request):
            await _from_the_requester(requester, request, 0, "request")
            return _read_handoff(requester, handoff_id)

        @app.get(
            "/api/terminal/sessions/{session_id}/replies/{reply_id}",
            dependencies=[Depends(_from_the_dashboard)],
        )
        async def get_reply(session_id: str, reply_id: str, request: Request):
            if not remoteauth.may_hear_replies(remoteauth.role_of(request.scope)):
                raise PermissionDenied("replies are for the owner only")
            session = _require_session(session_id)
            reply = session.get_reply(reply_id)
            if reply is None:
                raise NotFound(f"no reply {reply_id!r}")
            return reply

        @app.post("/api/terminal/sessions/{session_id}/chat/events", status_code=204)
        async def post_chat_event(session_id: str, request: Request):
            session, raw = await _from_the_requester(
                session_id, request, chat_mod.MAX_EVENT_BYTES, "event")
            try:
                body = json.loads(raw)
            except (ValueError, RecursionError):  # the second: nested too deeply
                body = None
            if not isinstance(body, dict):
                raise ValidationError("the body is a JSON object")
            session.chat.event(body, terminal_mod.foreground_group(session))
            questions.event(session, body["hook_event_name"], body)
            _put_away_over(session)

        @app.post("/api/terminal/sessions/{session_id}/questions")
        async def post_question(session_id: str, request: Request):
            """From `eyeball ask`: a permission question of Claude's, or an
            event that it is run for beside them."""
            try:
                session, raw = await _from_the_requester(
                    session_id, request, questions_mod.MAX_BODY_BYTES, "question")
            except BodyTooLarge:
                questions.refused(terminals.get(session_id), None)
                raise
            try:
                body = json.loads(raw)
            except (ValueError, RecursionError):
                body = None
            name = body.get("event") if isinstance(body, dict) else None
            if name in ("SessionStart", "SubagentStop"):
                if name == "SessionStart":
                    questions.announce(session, body)
                questions.event(session, name, body)
                _put_away_over(session)
                return {"id": None}
            try:
                if name != "PermissionRequest":
                    raise ValidationError("not a question")
                question = questions.open(session, body)
            except ValidationError:
                questions.refused(session, body)
                raise
            if question is not None:
                questions.keep_item(
                    session, question, _keep_permission(session, questions_mod.message(body["tool"])))
            return {"id": question}

        @app.get("/api/terminal/sessions/{session_id}/questions/{question_id}")
        async def poll_question(session_id: str, question_id: str, request: Request):
            session, _ = await _from_the_requester(session_id, request, 0, "request")
            return questions.poll(session, question_id)

        @app.post("/api/terminal/sessions/{session_id}/questions/{question_id}/taken")
        async def confirm_answer(session_id: str, question_id: str, request: Request):
            session, _ = await _from_the_requester(session_id, request, 0, "request")
            questions.taken(session, question_id)
            _put_away_over(session)
            return {}

        def _may_answer(
            request: Request, unlock: str | None = Depends(_action_unlock_required),
        ) -> str:
            """Only a device that was let in and has entered the terminal
            password. Never this computer: Claude's own commands run here and
            must not approve themselves."""
            if (not remoteauth.may_chat(remoteauth.role_of(request.scope))
                    or not remoteauth.is_remote(request.scope)
                    or remoteauth.device_of(request.scope) is None or unlock is None):
                raise PermissionDenied(
                    "Claude's questions are answered in the terminal or on a device you approved")
            return unlock

        not_answered = {
            "already_answered": "that question is answered already",
            "terminal_only": "only the terminal can answer that question now",
            "cut": "that is too long to show here, so allow it in the terminal; you can deny it here",
        }

        def _still_unlocked(unlock: str, request: Request) -> None:
            if not lock.book.valid(unlock, _unlock_key(lock, request.scope)):
                raise TerminalLocked("locked")

        @app.post(
            "/api/terminal/sessions/{session_id}/questions/{question_id}/answer",
            dependencies=[Depends(_from_the_dashboard)],
        )
        async def answer_question(
            session_id: str, question_id: str, request: Request, unlock: str = Depends(_may_answer),
        ):
            raw = await read_capped(request, MAX_MESSAGE_BYTES, "answer")
            try:
                body = json.loads(raw)
            except (ValueError, RecursionError):
                body = None
            # Nothing waits from here on: the unlock, that the question is
            # open and the answer are one step.
            session = _require_session(session_id)
            _still_unlocked(unlock, request)
            reason = questions.answer(session, question_id, body)
            if reason is not None:
                return JSONResponse(
                    status_code=409, content={"detail": not_answered[reason], "reason": reason})
            lock.book.touch(unlock)
            session.note_use()
            return {"answered": True}

        @app.post(
            "/api/terminal/sessions/{session_id}/questions/{question_id}/hide",
            dependencies=[Depends(_from_the_dashboard)],
        )
        async def hide_question(
            session_id: str, question_id: str, unlock: str = Depends(_may_answer),
        ):
            if not questions.hide(_require_session(session_id), question_id):
                return JSONResponse(status_code=409, content={
                    "detail": not_answered["already_answered"], "reason": "already_answered"})
            return {"hidden": True}

        @app.get(
            "/api/terminal/sessions/{session_id}/chat",
            dependencies=[Depends(_from_the_dashboard)],
        )
        async def get_chat(
            session_id: str, request: Request, after: int = 0, unlocked: bool = Depends(_is_unlocked),
        ):
            """What is new or changed since `after`. Another `chat` than before
            means a new conversation, so what the caller has of it goes."""
            if not remoteauth.may_chat(remoteauth.role_of(request.scope)):
                raise PermissionDenied("the chat is for the owner only")
            session = _require_session(session_id)
            session.note_use()
            chat = session.chat
            unheard = _claude_in_front(session) and not chat.heard_from(
                terminal_mod.foreground_group(session))
            answer = {
                "chat": chat.id,
                "messages": chat.changed(after),
                "state": chat.state,
                "questions": questions.shown(session, unlocked),
                "complete": chat.complete and not unheard,
            }
            _put_away_over(session)
            await asyncio.to_thread(chat_mod.with_segments, answer["messages"])
            return answer

        def _gone(session) -> bool:
            return session is None or session.exit_status is not None or session.master_fd < 0

        # Text is pasted and Enter pressed. Into a shell (Claude suspended, or
        # another program in front) that runs the sentence as a command, so
        # only Claude in the foreground may receive it.
        # Both refusals carry reason "not_foreground" so a client can tell
        # them from the other 409s (session ended) without matching copy.
        not_foreground = {
            "detail": "Claude is not the program in front in that terminal; nothing was sent",
            "reason": "not_foreground",
        }

        def _claude_in_front(session) -> bool:
            return terminal_mod.foreground_agent(session) == "claude"

        # The Enter after the words would press "Yes" in an open dialog.
        question_open = {
            "detail": "Claude is asking for permission in that terminal; answer it first",
            "reason": "question_open",
        }
        hooks_old = {
            "detail": "Eyeball cannot tell whether Claude in that terminal is asking something, "
                      "so nothing was sent; update Claude Code if it is older than 2.1.214, run "
                      "`eyeball init` in the repo, then start Claude again",
            "reason": "hooks_old",
        }

        def _send_to_claude(
            session, text: str, request: Request, unlock: str | None,
            *, spoken: bool, proof: bool,
        ) -> JSONResponse | None:
            """Type `text` into Claude, or say why not. Not async, so that
            nothing changes between the last check and the write; whatever
            took time has to come before. `proof`: only into a Claude that has
            shown that it reports its questions."""
            # Spoken words are given back, so that they are not lost.
            said = {"text": text} if spoken else {}
            # An unlock that ended meanwhile (locked on background, revoked)
            # must not still type.
            if unlock is not None and not lock.book.valid(
                unlock, _unlock_key(lock, request.scope)
            ):
                raise TerminalLocked("locked")
            # Claude may have been suspended, or have exited to the shell.
            if not _claude_in_front(session):
                return JSONResponse(status_code=409, content={**not_foreground, **said})
            foreground = terminal_mod.foreground_group(session)
            if proof and not (session.chat.heard_from(foreground)
                              and questions.heard_from(session, foreground)):
                return JSONResponse(status_code=409, content={**hooks_old, **said})
            # Asked last: Claude may have put a question up just now.
            if questions.blocks_text(session):
                return JSONResponse(status_code=409, content={**question_open, **said})
            session.write(voice_mod.paste_bytes(text))
            session.note_use()
            return None

        MAX_MESSAGE_BYTES = 64 * 1024

        @app.post(
            "/api/terminal/sessions/{session_id}/message",
            dependencies=[Depends(_from_the_dashboard)],
        )
        async def type_message(
            session_id: str,
            request: Request,
            unlock: str | None = Depends(_unlock_required),
        ):
            # A second lock behind the middleware's, as for voice.
            if not remoteauth.may_chat(remoteauth.role_of(request.scope)):
                raise PermissionDenied("the chat is for the owner only")
            raw = await read_capped(request, MAX_MESSAGE_BYTES, "message")
            try:
                text = json.loads(raw)["text"]
                text = voice_mod.clean_transcript(text)
                text.encode()
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                raise ValidationError('the body is {"text": "..."}') from None
            if not text:
                raise ValidationError("the message is empty")
            session = _require_session(session_id)
            if _gone(session):
                raise Conflict("that terminal session has ended")
            refused = _send_to_claude(session, text, request, unlock, spoken=False, proof=True)
            if refused is not None:
                return refused
            if unlock is not None:
                lock.book.touch(unlock)  # a message sent is activity
            return {"injected": True}

        if app.state.voice:
            voice_client_ = app.state.voice_client

            @app.post(
                "/api/terminal/sessions/{session_id}/voice",
                dependencies=[Depends(_from_the_dashboard)],
            )
            async def voice_input(
                session_id: str,
                request: Request,
                proof: str | None = None,
                unlock: str | None = Depends(_unlock_required),
            ):
                # `proof`, whatever its value: the client asks for the same
                # care as with typed text. The phone app 1.0.0 does not send
                # it, and its voice goes on working without the hooks.
                # The middleware already refuses /api/* to the tester and
                # probe tokens. This is the second, independent lock: voice
                # types into a shell, so "owner only" must not rest on one
                # allowlist.
                if not remoteauth.may_use_voice(remoteauth.role_of(request.scope)):
                    raise PermissionDenied("voice input is for the owner only")
                if voice_client_ is None:
                    return JSONResponse(
                        status_code=503,
                        content={
                            "detail": "voice needs the transcribe service; run eyeball voice-setup",
                            "reason": "voice_unavailable",
                        },
                    )
                if _gone(terminals.get(session_id)):
                    if terminals.get(session_id) is None:
                        raise NotFound(f"no terminal session {session_id!r}")
                    raise Conflict("that terminal session has ended")
                if not _claude_in_front(terminals.get(session_id)):
                    return JSONResponse(
                        status_code=409,
                        content=not_foreground,
                    )
                if questions.blocks_text(terminals.get(session_id)):
                    return JSONResponse(status_code=409, content=question_open)
                too_large = JSONResponse(
                    status_code=413,
                    content={"detail": "that recording is over 10 MB; keep clips under about 5 minutes"},
                )
                declared = request.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > voice_mod.MAX_CLIP_BYTES:
                    return too_large
                audio = bytearray()
                async for chunk in request.stream():
                    audio += chunk
                    if len(audio) > voice_mod.MAX_CLIP_BYTES:
                        return too_large
                if not audio:
                    raise ValidationError("the recording is empty")
                if unlock is not None:
                    lock.book.touch(unlock)  # an accepted clip is activity
                try:
                    text = await voice_client_.transcribe(
                        bytes(audio), *voice_mod.clip_name(request.headers.get("content-type"))
                    )
                except voice_mod.TranscriptionError as exc:
                    return JSONResponse(
                        status_code=503,
                        content={"detail": str(exc), "reason": "voice_unavailable"},
                    )
                text = voice_mod.clean_transcript(text)
                if not text:
                    return {"text": "", "injected": False}
                # Looked up again: transcribing took seconds, and the session may
                # have ended meanwhile. Keep the words in the reply so they are
                # not lost.
                session = terminals.get(session_id)
                if _gone(session):
                    return JSONResponse(
                        status_code=409,
                        content={
                            "detail": "the terminal session ended while you were talking; nothing was sent",
                            "text": text,
                        },
                    )
                refused = _send_to_claude(
                    session, text, request, unlock, spoken=True, proof=proof is not None)
                if refused is not None:
                    return refused
                return {"text": text, "injected": True}

        chat_routes.add_routes(
            app, chats=app.state.chats, kinds=app.state.chat_kinds,
            # Tickets of their own: a flood of one kind must not use up the other's.
            terminals=terminals, tickets=terminal_mod.TicketBook(), lock=lock, eyeball_dir=eyeball_dir,
            voice_client=app.state.voice_client, from_dashboard=_from_the_dashboard,
            unlock_required=_unlock_required, open_handoff=_open_handoff, read_handoff=_read_handoff,
            files=app.state.chat_files, stopping=stopping,
        )

    # -- the room: one chat between the owner and the allowed devices --------

    room_dir = eyeball_dir / "room"

    def room_sender(request: Request) -> dict:
        """Who is speaking. Loopback and the owner's own devices are the one
        sender "owner"; a restricted role is never taken for the owner, even
        on a server with no device gate."""
        role = remoteauth.role_of(request.scope)
        if role == remoteauth.OWNER:
            return {"id": room_mod.OWNER_ID, "name": "Owner", "kind": "owner"}
        device = remoteauth.device_of(request.scope)
        if device is not None:
            return {"id": device["id"], "name": device["name"], "kind": device["kind"]}
        return {"id": role, "name": role.title(), "kind": role}

    def room_reader(request: Request) -> str:
        """The key the unread mark is kept under: this device, else the role."""
        device = remoteauth.device_of(request.scope)
        if device is not None:
            return device["id"]
        role = remoteauth.role_of(request.scope)
        return "local" if role == remoteauth.OWNER else role

    def room_posted(request: Request, sender: dict) -> None:
        # Only others' messages buzz the owner, and only while the Buzz
        # switch is on. The push carries no text, so a secret message
        # needs no special case here.
        if sender["kind"] != "owner" and config.load(eyeball_dir)["buzz"]:
            buzz("message")

    @app.get("/api/room")
    def get_room(request: Request, after: int = 0):
        sender = room_sender(request)
        conn = with_conn()
        try:
            return {
                "messages": room_mod.list_messages(conn, after=after, viewer=sender["id"]),
                "unread": room_mod.unread(conn, room_reader(request), sender["id"]),
                "cleared_through": room_mod.cleared_through(conn),
            }
        finally:
            conn.close()

    @app.get("/api/room/unread")
    def get_room_unread(request: Request):
        conn = with_conn()
        try:
            return {
                "unread": room_mod.unread(
                    conn, room_reader(request), room_sender(request)["id"]
                )
            }
        finally:
            conn.close()

    @app.post("/api/room/messages", dependencies=[Depends(_from_the_dashboard)])
    def post_room_message(body: RoomBody, request: Request):
        sender = room_sender(request)
        conn = with_conn()
        try:
            message = room_mod.post_text(conn, sender, body.body, body.secret)
        finally:
            conn.close()
        room_posted(request, sender)
        return message

    @app.post("/api/room/voice", dependencies=[Depends(_from_the_dashboard)])
    async def post_room_voice(request: Request):
        # Parsed by hand so a bad number is a plain 400, like every other
        # refusal here, not FastAPI's 422.
        try:
            duration_ms = int(request.query_params["duration_ms"])
        except (KeyError, ValueError):
            raise ValidationError("duration_ms is required, in milliseconds")
        secret = request.query_params.get("secret") == "1"
        too_big = ValidationError("a voice note is at most 4 MiB")
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > room_mod.MAX_VOICE_BYTES:
            raise too_big
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > room_mod.MAX_VOICE_BYTES:
                raise too_big  # stop reading: the rest is never buffered
        sender = room_sender(request)
        conn = with_conn()
        try:
            message = room_mod.post_voice(
                conn, room_dir, sender, bytes(data),
                request.headers.get("content-type", ""), duration_ms, secret,
            )
        finally:
            conn.close()
        room_posted(request, sender)
        return message

    @app.get("/api/room/messages/{message_id}/audio")
    def get_room_audio(message_id: int):
        conn = with_conn()
        try:
            path = room_mod.audio_path(conn, room_dir, message_id)
        finally:
            conn.close()
        # FileResponse answers Range requests (206), which iOS and Safari
        # need before they will play audio.
        return FileResponse(
            path, media_type="audio/mp4", headers={"cache-control": "no-store"}
        )

    @app.delete("/api/room/messages/{message_id}", dependencies=[Depends(_from_the_dashboard)])
    def delete_room_message(message_id: int, request: Request):
        conn = with_conn()
        try:
            room_mod.delete(conn, room_dir, message_id, room_sender(request))
        finally:
            conn.close()
        return Response(status_code=204)

    @app.post("/api/room/read", dependencies=[Depends(_from_the_dashboard)])
    def mark_room_read(body: RoomReadBody, request: Request):
        conn = with_conn()
        try:
            room_mod.mark_read(conn, room_reader(request), body.last_id)
        finally:
            conn.close()
        return Response(status_code=204)

    @app.delete("/api/room", dependencies=[Depends(_from_the_dashboard)])
    def clear_room(request: Request):
        _owner_only(request, "clearing the room")
        conn = with_conn()
        try:
            room_mod.clear(conn, room_dir)
        finally:
            conn.close()
        return Response(status_code=204)

    _mount_static(app)
    return app


class _HttpOnly:
    """Wrap an http-only ASGI app so a websocket handshake gets a refusal.

    `app.mount("/", StaticFiles(...))` matches every scope type, not just
    http, so a websocket to an unrouted path reached StaticFiles and tripped
    its own `assert scope["type"] == "http"` — a traceback per stray socket,
    and, with `--terminal` off, exactly what a page trying
    `ws://localhost:7317/api/terminal/ws` got. 1008 instead: the same
    refusal every other unrouted socket here gives, and it says nothing
    about whether the route exists.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await self.app(scope, receive, send)


def _mount_static(app: FastAPI, page: str = "index.html") -> None:
    """Serve the built web files, with `page` at `/`, if they exist. Absent
    during backend-only dev."""
    from fastapi.staticfiles import StaticFiles

    static_dir = Path(__file__).parent / "static"
    if not (static_dir / page).exists():
        # Without this the server starts, prints its URL, and 404s at / with
        # no clue why — the symptom of a wheel built before the dashboard.
        logger.warning(
            "no built dashboard at %s: the API works but / will 404. "
            "Build it with `npm run build` in web/, or reinstall a wheel "
            "built with the dashboard included.",
            static_dir / page,
        )
        return
    # Without this a browser shows a page it has for hours and asks nobody, so
    # a device that was forgotten sees a dead dashboard, not the waiting page.
    ask_first = {"cache-control": "no-cache"}

    class Files(StaticFiles):
        def file_response(self, full_path, *args, **kwargs):
            response = super().file_response(full_path, *args, **kwargs)
            if str(full_path).endswith(".html"):
                response.headers.update(ask_first)
            return response

    if page != "index.html":  # what StaticFiles itself answers `/` with
        app.add_api_route(
            "/", lambda: FileResponse(static_dir / page, headers=ask_first),
            methods=["GET", "HEAD"], include_in_schema=False,
        )
    app.mount(
        "/",
        _HttpOnly(Files(directory=str(static_dir), html=True)),
        name="dashboard",
    )
