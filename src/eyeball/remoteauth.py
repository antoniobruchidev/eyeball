"""Token auth for non-loopback binds. Loopback is trusted, as ever.

The guard header stays what it always was — CSRF protection — and this
layer is authentication on top, active only when serve binds beyond
loopback and constructs the apps with a token. It covers both http and
websocket scopes — a websocket handshake gets the same loopback/cookie
check, refused with a policy-violation close rather than a redirect when
it fails. Raw ASGI, not BaseHTTPMiddleware: /api/events is an infinite
stream and the nosniff middleware already documents that lesson.

The token file lives in the repo, readable by any local agent — which
grants it nothing new; a local agent can already curl loopback with the
header. The token's threat model is the network, not the machine.
A server given a `machine.Machine` takes its owner token from there
instead, one for every server this user runs; see `Keyring`.

A second, optional tester token resolves to a restricted role; see
`tester_may`. A third, optional probe token is a second restricted role
held to the very same allowlist.
"""

from __future__ import annotations

import asyncio
import html
import json
import os
import re
import secrets
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from urllib.parse import parse_qs

from . import config

if TYPE_CHECKING:  # machine imports this module
    from .machine import Machine

COOKIE = "eyeball_remote"
LOGIN_PATH = "/login"
MAX_LOGIN_BODY = 4096
TESTER_TOKEN_FILE = "tester_token"
PROBE_TOKEN_FILE = "probe_token"

OWNER = "owner"
TESTER = "tester"
PROBE = "probe"
# Roles held to `tester_may`; one predicate, one refusal.
RESTRICTED = frozenset({TESTER, PROBE})
# A dedicated scope key, not scope["state"]: that dict is seeded from
# lifespan state and is not this layer's to write into.
ROLE_KEY = "eyeball_role"
TESTER_REFUSAL = b"not available with the tester token"

# The device gate (see devices.DeviceGate). A remote request whose token is
# valid must also carry a device secret the owner has let in.
DEVICE_COOKIE = "eyeball_device"
PAIR_HEADER = b"x-eyeball-pair"
NAME_HEADER = b"x-eyeball-device-name"
# Carries a newly minted secret for clients without a cookie jar (the app).
DEVICE_HEADER = b"x-eyeball-device"
# Same reasoning as ROLE_KEY: a dedicated scope key, absent for loopback.
DEVICE_KEY = "eyeball_device"
DEVICE_MAX_AGE = 31536000
# The close code a kicked stream ends with, so a client can tell "this
# device was forgotten" from an ordinary drop and stop reconnecting.
KICKED_CODE = 4001
# devices.ALLOWED / devices.DENIED, spelled out: devices imports this module.
_ALLOWED = "allowed"
_DENIED = "denied"

LOGIN_TITLE = b"<title>Eyeball login</title>"  # what the guided setup knows it by
_LOGIN_PAGE = b"""<!doctype html>
<html><head><meta charset="utf-8">""" + LOGIN_TITLE + b"""
<style>body{font:16px system-ui;display:grid;place-items:center;
min-height:100vh;margin:0}form{display:flex;gap:8px}
input{font:inherit;padding:6px 10px}</style></head>
<body><form method="post" action="/login">
<input type="password" name="token" placeholder="remote token" autofocus>
<button>open</button></form></body></html>
"""


def load_or_create_token(eyeball_dir: Path, filename: str) -> str:
    """A repo's own tester or probe token. The owner's is the machine's."""
    path = Path(eyeball_dir) / filename
    try:
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    except FileNotFoundError:
        pass
    token = secrets.token_urlsafe(32)
    # 0600 from the first byte — mkstemp-style discipline, same reasoning
    # as the env writer: never a window where the secret is wider than it
    # ends up.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(token + "\n")
    return token


def _cookies(scope, *names: str) -> dict[str, bytes]:
    """The raw bytes of each of `names` the request carries, never decoded.

    In the order asked for, so a server's own cookie comes before a bare
    one another server on the same host left in the jar.

    Cookie values are compared byte-for-byte against the token, so this
    stays in bytes end-to-end — no `latin-1`/`utf-8` decode of the value
    half, which is exactly the step that used to turn a non-ASCII cookie
    into a `compare_digest` TypeError (500) instead of an ordinary
    refusal.
    """
    found: dict[bytes, bytes] = {}
    for name, value in scope.get("headers") or []:
        if name == b"cookie":
            for part in value.split(b";"):
                key, _, val = part.strip().partition(b"=")
                found.setdefault(key, val)
    return {name: found[name.encode()] for name in names if name.encode() in found}


def _header(scope, name: bytes) -> bytes:
    for key, value in scope.get("headers") or []:
        if key == name:
            return value
    return b""


async def _respond(send, status, headers, body=b""):
    await send({"type": "http.response.start", "status": status,
                "headers": headers})
    await send({"type": "http.response.body", "body": body})


def _set_cookie_headers(name: str, token: str) -> list:
    cookie = (f"{name}={token}; HttpOnly; SameSite=Lax; Path=/"
              .encode("latin-1"))
    return [(b"location", b"/"), (b"set-cookie", cookie)]


def _is_secure(scope) -> bool:
    return scope.get("scheme") in ("https", "wss")


def _device_cookie_header(name: str, secret: str, secure: bool) -> tuple:
    cookie = (f"{name}={secret}; HttpOnly; SameSite=Lax; Path=/;"
              f" Max-Age={DEVICE_MAX_AGE}")
    if secure:
        cookie += "; Secure"
    return (b"set-cookie", cookie.encode("latin-1"))


def _waiting_page(name: str) -> bytes:
    # The name may come from the client's own header, so it is escaped:
    # this page must never render markup a stranger chose.
    shown = f"<p>{html.escape(name)}</p>" if name else ""
    return (
        "<!doctype html>\n<html><head><meta charset=\"utf-8\">"
        "<meta http-equiv=\"refresh\" content=\"5\">"
        "<title>Eyeball</title>"
        "<style>body{font:16px system-ui;display:grid;place-items:center;"
        "min-height:100vh;margin:0;text-align:center}</style></head>"
        "<body><main><p>Waiting for the owner to let this device in.</p>"
        f"{shown}</main></body></html>\n"
    ).encode()


def _is_api(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def device_of(scope) -> dict | None:
    """The device record a remote request came from, or None for loopback
    (or an app built without a gate)."""
    return scope.get(DEVICE_KEY)


def _is_loopback_client(scope) -> bool:
    client = scope.get("client")
    return bool(client) and client[0] in ("127.0.0.1", "::1")


def is_remote(scope) -> bool:
    """True for a request this layer let in from off the machine.

    Absent `ROLE_KEY` means no layer is installed (a loopback bind). The
    layer also stamps loopback clients as the owner, so the role alone does
    not say "remote": the client address, checked exactly as the layer
    checks it, does.
    """
    return ROLE_KEY in scope and not _is_loopback_client(scope)


def role_of(scope) -> str:
    """Who this request is. Absent means no lock is installed (a loopback
    bind) or the client is loopback — both of which are the owner."""
    return scope.get(ROLE_KEY, OWNER)


# Everything a tester may reach under /api, as (method, fullmatch). Deny by
# default: a route added later is closed to testers until it is listed
# here, and tests/test_tester_access.py fails until it is classified.
_TESTER_API = tuple((method, re.compile(pattern)) for method, pattern in (
    ("GET", r"/api/tasks"),
    ("GET", r"/api/tasks/\d+/preview/\d+"),
    ("POST", r"/api/tasks/\d+/verdict"),
    ("GET", r"/api/config"),
    ("GET", r"/api/events"),
    ("GET", r"/api/screener"),
    ("GET", r"/api/docs"),
    ("GET", r"/api/screenings/\d+/shot/[^/]+"),
    ("GET", r"/api/services"),
    ("GET", r"/api/services/[^/]+/logs"),
    # The room. `DELETE /api/room` (clear it) is deliberately absent.
    ("GET", r"/api/room"),
    ("GET", r"/api/room/unread"),
    ("POST", r"/api/room/messages"),
    ("POST", r"/api/room/voice"),
    ("GET", r"/api/room/messages/\d+/audio"),
    ("DELETE", r"/api/room/messages/\d+"),
    ("POST", r"/api/room/read"),
))
# Outside /api a tester may GET pages and assets — except FastAPI's own
# schema and docs, which list every owner route by name.
# DOTALL because `.` skips "\n" and Starlette's route regexes end in `$`,
# which matches before a trailing newline: "/api/x\n" must not slip past
# this fullmatch yet still reach the owner route.
_NEVER_FOR_TESTER = re.compile(
    r"/api(/.*)?|/docs(/.*)?|/redoc(/.*)?|/openapi\.json", re.DOTALL
)
# Control characters never belong in a path a tester may use; refusing them
# up front also covers the `[^/]+` segments in _TESTER_API.
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def may_see_probes(role: str) -> bool:
    """Deny by default: only the owner and the probe token see probe tasks."""
    return role in (OWNER, PROBE)


def visibility(role: str) -> dict:
    """Which tasks this role may know exist, as store keyword arguments.

    The one rule every task-showing path asks: probes only for the owner
    and the probe token, and only shared tasks for any restricted role.
    The owner is never filtered."""
    return {"include_probes": may_see_probes(role), "shared_only": role in RESTRICTED}


def may_use_voice(role: str) -> bool:
    """Owner only: voice input types into a shell. The voice endpoint and
    /api/config both ask this, and nowhere else."""
    return role == OWNER


def may_hear_replies(role: str) -> bool:
    """Owner only: a reply is the agent's own words about the owner's work."""
    return role == OWNER


def may_chat(role: str) -> bool:
    """Owner only: the chat is the owner's own work with Claude, and writing
    in it types into a shell."""
    return role == OWNER


def tester_may(method: str | None, path: str) -> bool:
    """Whether the tester token opens this request. A websocket has no
    method, so it never matches: the terminal socket is
    owner only, and a tester never gets it."""
    if _CONTROL_CHARS.search(path):
        return False
    if method == "HEAD":
        method = "GET"
    for allowed, pattern in _TESTER_API:
        if method == allowed and pattern.fullmatch(path):
            return True
    return method == "GET" and not _NEVER_FOR_TESTER.fullmatch(path)


TOKEN_FILES = {OWNER: "remote_token", TESTER: TESTER_TOKEN_FILE, PROBE: PROBE_TOKEN_FILE}


class _Match(NamedTuple):
    """The live token some supplied bytes turned out to equal."""

    kind: str
    token: str
    legacy: bool = False  # a repo's own old owner token, not the machine's


class Keyring:
    """The live tokens, one per role, and the only place their bytes live.

    The middleware asks this on every request instead of caching, so a
    rotation takes effect on the very next request: the old token and every
    cookie carrying it stop matching, with no restart.

    With a `machine` the owner token is the one every server on it shares,
    and any of them may rotate it. The repo's own old `remote_token`, if it
    has one, still opens this repo until then. Signing in with that one, or
    asking for the phone link, must not reveal the machine's: those answers
    use `login_cookie` and `owner_token_for`, not `token(OWNER)`. Only an
    explicit rotation gives its caller the new token, whichever it held.
    """

    def __init__(
        self,
        eyeball_dir: Path | None,
        owner: str | None = None,
        tester: str | None = None,
        probe: str | None = None,
        machine: Machine | None = None,
    ):
        if machine is None and not owner:
            raise ValueError("RemoteAuthMiddleware requires a non-empty token")
        if machine is not None and owner is not None:
            raise ValueError("the owner token comes from the machine or the caller, not both")
        self.eyeball_dir = Path(eyeball_dir) if eyeball_dir is not None else None
        self._machine = machine
        owners = {owner} if machine is None else {machine.token(), self._legacy_token()}
        if tester is not None and (not tester or tester in owners):
            # Equal tokens would make every owner a tester or the reverse,
            # depending on which comparison ran first.
            raise ValueError(
                "the tester token must be non-empty and differ from the owner token; "
                f"delete .eyeball/{TOKEN_FILES[TESTER]} and restart"
            )
        if probe is not None and (not probe or probe in owners or probe == tester):
            raise ValueError(
                "the probe token must be non-empty and differ from the owner and tester tokens; "
                f"delete .eyeball/{TOKEN_FILES[PROBE]} and restart"
            )
        # Browsers scope cookies by host, not port, so every dashboard on one
        # host name shares a jar: with one name for all of them, logging in
        # or pairing on one overwrote the cookie of the one before. The bare
        # names stay readable (see `_cookies`) for the phone app, which
        # writes its cookie header by hand and keeps one per server anyway.
        suffix = f"_{config.server_id(self.eyeball_dir)}" if self.eyeball_dir else ""
        self.cookie = COOKIE + suffix
        self.device_cookie = DEVICE_COOKIE + suffix
        # The tokens held here; with a machine the owner's is asked for each
        # time, since another process may have rotated it.
        self._tokens: dict[str, str | None] = {OWNER: owner, TESTER: tester, PROBE: probe}

    def _legacy_token(self) -> str | None:
        """This repo's own old owner token, while it is still accepted."""
        if self._machine is None or self.eyeball_dir is None:
            return None
        try:
            token = (self.eyeball_dir / TOKEN_FILES[OWNER]).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return None  # missing, or unusable: it opens nothing
        return token if token and self._machine.legacy_allowed() else None

    def token(self, kind: str) -> str | None:
        if kind == OWNER and self._machine is not None:
            return self._machine.token()
        return self._tokens.get(kind)

    def enabled(self, kind: str) -> bool:
        return self.token(kind) is not None

    def _match(self, supplied: bytes) -> _Match | None:
        """The token these credential bytes equal, or None. The owner wins.

        Every comparison against supplied credentials (cookie, login query,
        login form) happens in bytes, never str: `secrets.compare_digest`
        raises TypeError on a str argument that is not pure ASCII, and a
        remote client controls all three of those inputs.
        """
        if not supplied:
            return None

        def equals(token: str | None) -> bool:
            return token is not None and secrets.compare_digest(supplied, token.encode())

        # The token compared is the token returned, never one read again
        # later: a rotation in between would hand the new one to whoever
        # proved the old one.
        owner = self.token(OWNER)
        if equals(owner):
            return _Match(OWNER, owner)
        legacy = self._legacy_token()
        if equals(legacy):
            return _Match(OWNER, legacy, legacy=True)
        for kind in (TESTER, PROBE):
            token = self._tokens[kind]
            if equals(token):
                return _Match(kind, token)
        return None

    def role_for(self, supplied: bytes) -> str | None:
        """The role these credential bytes carry, or None. The owner wins."""
        match = self._match(supplied)
        return match.kind if match else None

    # -- cookies -----------------------------------------------------------

    def cookie_for(self, kind: str) -> str:
        """The login cookie's name: the machine's for its owner, so one login
        covers every server there, and this server's own otherwise."""
        return self._machine_name(COOKIE, kind) or self.cookie

    def device_cookie_for(self, kind: str, secure: bool = False) -> str:
        """The device cookie's name. The machine's is another one over https:
        a `Secure` cookie is neither sent to an http server on the same host
        name nor can one replace it, so with one name for both, that server
        would never know the device."""
        shared = self._machine_name(DEVICE_COOKIE, kind)
        if shared is None:
            return self.device_cookie
        return f"{shared}_s" if secure else shared

    def _machine_name(self, bare: str, kind: str) -> str | None:
        if kind == OWNER and self._machine is not None:
            return f"{bare}_m{self._machine.id}"
        return None

    def _signed_in(self, scope) -> _Match | None:
        """What a request's login cookies prove.

        With a machine, one jar may hold several (the machine's, this
        repo's tester one, a bare one), some of them dead, so the first
        that matches counts. Without, only the first one present does.
        """
        names = (self.cookie_for(OWNER), self.cookie, COOKIE)
        supplied = list(_cookies(scope, *names).values())
        if self._machine is None:
            supplied = supplied[:1]
        return next((m for m in map(self._match, supplied) if m), None)

    def identify(self, scope) -> str | None:
        """The role a request's cookies carry, or None."""
        match = self._signed_in(scope)
        return match.kind if match else None

    def device_secrets(self, scope, kind: str) -> list[tuple[str, bytes]]:
        """The device secrets a request may present as this kind, each with
        its cookie's name, in order of preference.

        With a machine there may be several: an owner approved before the
        machine had a cookie holds this repo's. Without, only the first one
        present counts."""
        names = (
            self.device_cookie_for(kind, _is_secure(scope)), self.device_cookie, DEVICE_COOKIE,
        )
        found = list(_cookies(scope, *names).items())
        return found if self._machine is not None else found[:1]

    def outdated_device_cookie(self, name: str, kind: str) -> bool:
        """Whether a device known by the cookie `name` should be given the
        machine's instead, so the other servers know it too. Never for the
        bare name: that is the app, which keeps its own cookies."""
        return name == self.device_cookie != DEVICE_COOKIE and (
            name != self.device_cookie_for(kind)
        )

    def login_cookie(self, supplied: bytes) -> tuple[str, str] | None:
        """The login cookie to set, as (name, value), for these credentials.

        Its value is always the token supplied. An old per-repo token goes
        under the repo's name: it is no use to the other servers."""
        match = self._match(supplied)
        if match is None:
            return None
        return (self.cookie if match.legacy else self.cookie_for(match.kind)), match.token

    # -- handing out and replacing tokens ----------------------------------

    def owner_token_for(self, scope) -> str | None:
        """The owner token to show an owner request: the one it signed in
        with, or None if that has been rotated away since. Loopback is
        trusted with the current one."""
        if self._machine is None or not is_remote(scope):
            return self.token(OWNER)
        match = self._signed_in(scope)
        return match.token if match and match.kind == OWNER else None

    def rotate(self, kind: str) -> str:
        """Mint a fresh token for an enabled kind, persist it, swap it in."""
        if not self.enabled(kind):
            raise ValueError(f"no {kind} token to rotate")
        if kind == OWNER and self._machine is not None:
            return self._machine.rotate_token()
        if self.eyeball_dir is None:
            raise ValueError("no eyeball directory to persist a rotated token in")
        token = secrets.token_urlsafe(32)
        # Same discipline as load_or_create_token: 0600 from the first
        # byte. The file already exists, so O_TRUNC rewrites it in place
        # (and a file someone loosened keeps its mode; the mode argument
        # only matters on create).
        fd = os.open(self.eyeball_dir / TOKEN_FILES[kind],
                     os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
        self._tokens[kind] = token
        return token


class RemoteAuthMiddleware:
    def __init__(
        self,
        app,
        token: str | None = None,
        tester_token: str | None = None,
        probe_token: str | None = None,
        keyring: Keyring | None = None,
        devices=None,
        may_mint: bool = True,
    ):
        self.app = app
        self.keyring = keyring if keyring is not None else Keyring(
            None, token or "", tester_token, probe_token
        )
        # A devices.DeviceGate, or None for no device gating at all (the
        # library default; `eyeball serve` always passes one with a token).
        self.devices = devices
        self.may_mint = may_mint

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        if _is_loopback_client(scope):
            scope[ROLE_KEY] = OWNER
            await self.app(scope, receive, send)
            return
        # http-only, and ahead of the cookie check, exactly where the
        # baseline had it: a client that already holds a valid cookie
        # must still be able to revisit /login (the README tells people
        # to open http://host:port/login?token=... and a re-visit while
        # still logged in is ordinary, not an edge case) and get the
        # login page / query-token handling, not a 404 from whatever the
        # inner app mounts at that path. The `scope["type"] == "http"`
        # guard is what keeps a websocket handshake to /login out of
        # _login — a websocket scope has no "method" key, and _login's
        # fallback branch assumes one.
        if scope["type"] == "http" and scope.get("path") == LOGIN_PATH:
            await self._login(scope, receive, send)
            return
        role = self.keyring.identify(scope)
        device_headers: list = []
        if role is not None and self.devices is not None:
            decision, device_headers = self._check_device(scope, role)
            if decision.state != _ALLOWED:
                await self._refuse_device(scope, send, decision, device_headers)
                return
            scope[DEVICE_KEY] = decision.device
        if role in RESTRICTED and not tester_may(scope.get("method"), scope.get("path", "")):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            else:
                await _respond(send, 403,
                               [(b"content-type", b"text/plain; charset=utf-8")]
                               + device_headers,
                               TESTER_REFUSAL)
            return
        if role is not None:
            scope[ROLE_KEY] = role
            if self.devices is None:
                await self.app(scope, receive, send)
            else:
                await self._run_tracked(scope, receive, send, device_headers)
            return
        if scope["type"] == "websocket":
            # A websocket handshake has no 303 to be bounced with and no
            # login form to render: browsers surface neither. Refuse it as
            # a policy violation and let the page ask the human to log in.
            #
            # This branch is why the terminal is not the one unauthenticated
            # door in the house: without it every non-http scope sailed
            # past this layer untouched.
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope.get("method") == "GET":
            await _respond(send, 303, [(b"location", LOGIN_PATH.encode())])
        else:
            await _respond(send, 401,
                           [(b"content-type", b"text/plain; charset=utf-8")],
                           b"remote access requires login")

    def _check_device(self, scope, role):
        """The gate's decision, and the headers that give the client its
        device cookie when it needs a new one."""
        client = scope.get("client")
        presented = self.keyring.device_secrets(scope, role)
        best = 0
        if len(presented) > 1:
            # A dead or waiting cookie must not hide one the owner let in.
            best = self.devices.best_known(role, [s for _, s in presented]) or 0
        name, secret = presented[best] if presented else ("", b"")
        # Synchronous sqlite on the loop: a couple of short local queries,
        # the same trade the rest of the request path already makes.
        decision = self.devices.check(
            role,
            secret,
            _header(scope, b"user-agent").decode("latin-1"),
            client[0] if client else "",
            pair=_header(scope, PAIR_HEADER),
            # A websocket handshake has no response a new secret could
            # ride on, so minting for one would only leave a pending row
            # nobody can ever claim: an unknown device there is refused.
            may_mint=self.may_mint and scope["type"] == "http",
            name_hint=_header(scope, NAME_HEADER).decode("utf-8", "replace"),
        )
        secure = _is_secure(scope)
        cookie = self.keyring.device_cookie_for(role, secure)
        if decision.new_secret is not None:
            return decision, [
                _device_cookie_header(cookie, decision.new_secret, secure),
                (DEVICE_HEADER, decision.new_secret.encode("latin-1")),
            ]
        # No new secret but a device: the gate knows the one presented.
        if decision.device is not None and self.keyring.outdated_device_cookie(name, role):
            return decision, [_device_cookie_header(cookie, secret.decode("latin-1"), secure)]
        return decision, []

    async def _refuse_device(self, scope, send, decision, extra):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        api = _is_api(scope.get("path", ""))
        if decision.state == _DENIED:
            if api:
                await _respond(send, 403, [(b"content-type", b"application/json")] + extra,
                               json.dumps({"detail": "device_denied"}).encode())
            else:
                await _respond(send, 403,
                               [(b"content-type", b"text/plain; charset=utf-8")] + extra,
                               b"This device is not allowed.")
            return
        # Pending, or capped (the waiting list is full): both wait.
        if not api and scope.get("method") == "GET":
            name = (decision.device or {}).get("name", "")
            await _respond(send, 200,
                           [(b"content-type", b"text/html; charset=utf-8"),
                            (b"cache-control", b"no-store")] + extra,
                           _waiting_page(name))
            return
        await _respond(send, 403, [(b"content-type", b"application/json")] + extra,
                       json.dumps({"detail": "device_pending"}).encode())

    async def _run_tracked(self, scope, receive, send, extra_headers):
        """Run the app for an allowed device so the gate can cut it off.

        Forgetting or denying a device must end the streams it already has
        open (an SSE feed, the terminal socket), not just refuse its next
        request. The closer may run on a worker thread or on the loop, so
        it only ever hops onto this loop to set an event; the wrapped
        receive races the real one against that event and, once it is set,
        tells the app the client went away.
        """
        loop = asyncio.get_running_loop()
        cut = asyncio.Event()
        websocket = scope["type"] == "websocket"
        closed = False  # a websocket.close went out, from the app or from us

        def closer():
            loop.call_soon_threadsafe(cut.set)

        async def close_socket():
            nonlocal closed
            if websocket and not closed:
                closed = True
                try:
                    await send({"type": "websocket.close", "code": KICKED_CODE})
                except Exception:
                    pass  # the connection is already gone; nothing to tell

        def gone():
            if websocket:
                return {"type": "websocket.disconnect", "code": KICKED_CODE}
            return {"type": "http.disconnect"}

        async def guarded_receive():
            if cut.is_set():
                await close_socket()
                return gone()
            real = asyncio.ensure_future(receive())
            kicked = asyncio.ensure_future(cut.wait())
            try:
                await asyncio.wait({real, kicked}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                kicked.cancel()
                if not real.done():
                    real.cancel()
            if real.done() and not real.cancelled():
                # A message that arrived alongside the kick is still
                # delivered; the kick shows on the very next receive.
                return real.result()
            await close_socket()
            return gone()

        async def guarded_send(message):
            nonlocal closed
            if cut.is_set():
                if websocket:
                    await close_socket()
                    return  # nothing more reaches a forgotten device
                # Starlette only listens for http.disconnect on older ASGI
                # spec versions; failing the send ends a stream either way.
                raise OSError("device was cut off")
            if message["type"] == "websocket.close":
                if closed:
                    return
                closed = True
            if extra_headers and message["type"] in ("http.response.start", "websocket.accept"):
                message = dict(message)
                message["headers"] = list(message.get("headers") or []) + extra_headers
            await send(message)

        untrack = self.devices.track(scope[DEVICE_KEY]["id"], closer)
        try:
            await self.app(scope, guarded_receive, guarded_send)
        finally:
            untrack()

    async def _login(self, scope, receive, send):
        # Bytes end-to-end here too: `parse_qs` accepts (and, given bytes
        # input, returns) bytes natively, so neither the query string nor
        # the POST body is ever decoded as text. That is what keeps a raw
        # high byte or a truncated multibyte sequence from raising
        # UnicodeDecodeError before the ordinary wrong-token refusal path
        # ever gets a chance to run.
        supplied = b""
        if scope.get("method") == "GET":
            query = parse_qs(scope.get("query_string") or b"")
            values = query.get(b"token")
            if not values:
                await _respond(send, 200,
                               [(b"content-type", b"text/html; charset=utf-8")],
                               _LOGIN_PAGE)
                return
            supplied = values[0]
        elif scope.get("method") == "POST":
            body = b""
            while True:
                message = await receive()
                body += message.get("body", b"")
                if len(body) > MAX_LOGIN_BODY:
                    # Stop reading immediately — don't buffer an attacker's
                    # arbitrarily large stream just to reject it. Same
                    # refusal as a wrong token: no new oracle.
                    await _respond(send, 403,
                                   [(b"content-type",
                                     b"text/plain; charset=utf-8")],
                                   b"wrong token")
                    return
                if not message.get("more_body"):
                    break
            form = parse_qs(body)
            supplied = (form.get(b"token") or [b""])[0]
        cookie = self.keyring.login_cookie(supplied)
        if cookie is not None:
            await _respond(send, 303, _set_cookie_headers(*cookie))
        else:
            await _respond(send, 403,
                           [(b"content-type", b"text/plain; charset=utf-8")],
                           b"wrong token")
