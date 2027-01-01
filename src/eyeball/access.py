"""Who may do what from another device: the access routes every server has.

Listing, letting in and removing devices, rotating tokens, and the terminal
lock's unlock and lock. A repo's dashboard (`api.create_app`) and any other
app behind `RemoteAuthMiddleware` install the same ones, so the rules
cannot drift apart. The gates here guard routes elsewhere too, as FastAPI
dependencies; they read `app.state.terminal_lock`.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Header, Request, WebSocket
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, StrictBool

from . import devices as devices_mod, hostservers, pairall, remoteauth, termlock
from .errors import Conflict, NotFound, PermissionDenied, TerminalLocked, ValidationError

logger = logging.getLogger("eyeball")

DASHBOARD_HEADER = "X-Eyeball-Dashboard"

# The terminal lock (see termlock.py). A remote client sends its unlock
# token in this header on every gated route.
UNLOCK_HEADER = "X-Eyeball-Terminal-Unlock"
UNLOCK_SWEEP_SECONDS = 30.0
# A terminal's or chat's open socket whose unlock ended (idle, locked, revoked)
# closes with this, so the window shows "Locked" rather than "ended" or "Reattach".
TERMINAL_LOCKED_CODE = 4002
_TERMINAL_LOCKED_BODIES = {
    "locked": (403, {"detail": "the terminal is locked", "locked": True}),
    "no_password": (403, {
        "detail": "Set a terminal password on the host with "
        "`eyeball terminal-password`. Remote devices need it to use the "
        "terminal, approve devices, connect a phone, rotate tokens, control "
        "services and open environment files.",
        "no_password": True,
    }),
    # 423, and never 401: the phone app reads 401 as "token rejected".
    "locked_out": (423, {
        "detail": "this device is locked out of the terminal; clear it from "
        "another unlocked device or on the host",
        "locked_out": True,
    }),
}


class UnlockBody(BaseModel):
    # Bounded so a huge body cannot buy a long scrypt run.
    password: str = Field(max_length=1024)


class LockTimesBody(BaseModel):
    long: StrictBool


class AllowDeviceBody(BaseModel):
    name: str


def _from_the_dashboard(
    x_eyeball_dashboard: str | None = Header(default=None),
) -> None:
    """Refuse mutating requests that no browser could have made deliberately.

    `eyeball serve` binds a well-known localhost port with no CORS
    middleware, so any page you visit while it runs can POST to it: a body
    of type `Blob` with an empty type sends no Content-Type, which makes it
    a CORS-simple request needing no preflight, and FastAPI happily parses
    a bodied request with no content-type as JSON. Enumerate ids and you
    can pass or archive someone's queue from a drive-by page.

    Requiring a header that is not on the CORS-safelist forces a preflight
    for any cross-origin caller, and the preflight fails because we send no
    Access-Control-Allow-Origin. The dashboard sets the header itself, so
    it costs the real client nothing.

    What this does NOT protect against, and used to claim it did: a
    DNS-rebound host. Rebinding makes the browser consider the attacker's
    page same-origin with us, and a same-origin request carries any custom
    header it likes with no preflight at all — so this guard is simply
    absent from that attack. `_HostGuardMiddleware` is the defence there,
    and `serve` installs it on every run.

    This is not a defence against an agent with a shell — nothing served
    over loopback can be. What stops that is that no MCP tool reaches here
    and the skill forbids it.
    """
    if x_eyeball_dashboard is None:
        raise PermissionDenied(
            f"this endpoint is the human's dashboard surface: send the "
            f"{DASHBOARD_HEADER} header. If you are an agent, stop — "
            f"recording a verdict is the human's act, not yours."
        )


def _origin_ok(socket: WebSocket) -> bool:
    """Refuse a handshake whose Origin is not our own host.

    Defence in depth behind the ticket, not the primary lock: a
    page that cannot obtain a ticket has nothing to send anyway.
    A missing Origin is allowed — non-browser clients (curl, a
    test) send none, and they are not the threat this guards.
    """
    origin = socket.headers.get("origin")
    if not origin:
        return True
    host = socket.headers.get("host", "")
    return urlsplit(origin).netloc == host


def _unlock_key(lock: termlock.TerminalLock, scope) -> str:
    """The ledger and unlock-book key of the device a request came from."""
    device = remoteauth.device_of(scope)
    return lock.key(device["id"] if device is not None else "_remote")


def _unlock_required(
    request: Request,
    x_eyeball_terminal_unlock: str | None = Header(default=None),
) -> str | None:
    """Refuse a remote caller without a current terminal unlock.

    Returns the unlock token the caller proved (None when no lock applies:
    a loopback caller, or a loopback-only app). Sync on purpose: it reads
    the password file, so it runs on the threadpool.
    """
    lock = request.app.state.terminal_lock
    if lock is None or not remoteauth.is_remote(request.scope):
        return None
    if not lock.password.is_set():
        raise TerminalLocked("no_password")
    if not lock.book.valid(x_eyeball_terminal_unlock, _unlock_key(lock, request.scope)):
        raise TerminalLocked("locked")
    return x_eyeball_terminal_unlock


def _is_unlocked(
    request: Request,
    x_eyeball_terminal_unlock: str | None = Header(default=None),
) -> bool:
    """Whether `_unlock_required` would let the caller in, for a route that
    then shows less instead of refusing."""
    try:
        _unlock_required(request, x_eyeball_terminal_unlock)
    except TerminalLocked:
        return False
    return True


def _action_unlock_required(
    request: Request,
    x_eyeball_terminal_unlock: str | None = Header(default=None),
) -> str | None:
    """The gate on everything a remote owner needs the password for outside
    the terminal itself, as a dependency: Connect phone, Allow, Rotate,
    services, env files and the repo manager's actions.

    A lost phone holding only the owner token must not run a service's
    commands, read its env (often secrets) or let another device in. A
    locked-out device is refused whatever token it holds: pairing a fresh
    device would otherwise buy it five more guesses. A server without a
    terminal asks too: what these do holds for the whole machine. Loopback
    is untouched.

    Returns the proven token for `_touch_unlock`, None when no lock applies.
    """
    lock = request.app.state.terminal_lock
    if lock is None or not remoteauth.is_remote(request.scope):
        return None
    if lock.ledger.is_locked_out(_unlock_key(lock, request.scope)):
        raise TerminalLocked("locked_out")
    return _unlock_required(request, x_eyeball_terminal_unlock)


def _touch_unlock(request: Request, unlock: str | None) -> None:
    """Count an accepted gated call as activity on its unlock."""
    if unlock is not None:
        request.app.state.terminal_lock.book.touch(unlock)


async def _sweep_unlocks(lock: termlock.TerminalLock) -> None:
    """End idle and stale unlocks, so their sockets close on time even
    when nobody presents the token again."""
    while True:
        await asyncio.sleep(UNLOCK_SWEEP_SECONDS)
        try:
            lock.book.sweep()
        except Exception:
            logger.exception("the terminal unlock sweep failed; trying again")


def _owner_only(request: Request, what: str) -> None:
    if remoteauth.role_of(request.scope) != remoteauth.OWNER:
        raise PermissionDenied(f"{what} is for the owner only")


def lock_state(request: Request) -> str:
    """Whether this caller must type the terminal password for what the lock
    guards, which is more than the terminal: "none", "required", or
    "no_password" when the host has none to type."""
    lock = request.app.state.terminal_lock
    if (
        lock is None
        or not remoteauth.is_remote(request.scope)
        or remoteauth.role_of(request.scope) in remoteauth.RESTRICTED
    ):
        return "none"
    return "required" if lock.password.is_set() else "no_password"


def get_phone_link_all(request: Request, host: str | None = None):
    """`pair_all` as a repo's server offers it: on this machine only, as the
    answer carries every sibling's owner token. Sync, so the loopback fetches
    to the siblings run in the threadpool."""
    if remoteauth.is_remote(request.scope):
        raise PermissionDenied("pair-all is only available on this machine")
    return pair_all(host)


# On every answer with a phone link: it holds tokens.
NO_STORE = {"cache-control": "no-store"}


def pair_all(host: str | None) -> JSONResponse:
    """One link pairing every eyeball server on this host. It holds their
    owner tokens and a one-time code each that lets a new device in: the
    caller must have decided who may see it. Blocks."""
    result = pairall.collect(hostservers.live(), pairall.loopback_fetch, host or None)
    if result["host"] is not None:
        result["link"] = pairall.link(result)
    return JSONResponse(result, headers=NO_STORE)


def _keep_current(app: FastAPI, devices, lock: termlock.TerminalLock | None) -> None:
    """While `app` runs, end idle unlocks and follow what other processes
    change about the devices they share."""
    inner = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(built):
        async with inner(built) as state:
            # A gate shared with other processes has a `watch`; one repo's own
            # does not.
            watch = getattr(devices, "watch", None)
            jobs = [asyncio.create_task(watch())] if watch is not None else []
            if lock is not None:
                jobs.append(asyncio.create_task(_sweep_unlocks(lock)))
            yield state
            for job in jobs:
                job.cancel()
                try:
                    await job
                except asyncio.CancelledError:
                    pass

    app.router.lifespan_context = lifespan


def _record_ids(row: dict) -> list[str]:
    """The ids of every device record a list entry stands for."""
    return row.get("ids") or [row["id"]]


def install_access_routes(
    app: FastAPI,
    *,
    keyring: remoteauth.Keyring | None,
    devices,
    lock: termlock.TerminalLock | None,
    on_lockout: Callable[[], None],
) -> None:
    """Add the device, token and unlock routes to `app`, and what they rely on:
    `app.state.terminal_lock`, which every gate here reads, a forgotten
    device's unlocks ending with it, and the jobs of `_keep_current`.

    `devices` is a device gate, or None for no remote access. `lock` is None
    for a server only this machine reaches, which leaves the unlock routes
    out. `on_lockout` is called when a wrong password locks a device out. The
    app itself answers the other `errors` exceptions these routes raise.
    """
    app.state.terminal_lock = lock
    if devices is not None and lock is not None:
        # Forget, and Rotate's forget_kind.
        devices.set_on_forget(
            lambda device_id: lock.book.revoke_device(lock.key(device_id))
        )
    _keep_current(app, devices, lock)

    @app.exception_handler(TerminalLocked)
    async def _terminal_locked(_: Request, exc: TerminalLocked):
        status, body = _TERMINAL_LOCKED_BODIES[exc.reason]
        return JSONResponse(status_code=status, content=body)

    def _gate() -> devices_mod.DeviceGate:
        if devices is None:
            raise NotFound("no remote access")
        return devices

    @app.get("/api/devices", dependencies=[Depends(_from_the_dashboard)])
    def list_devices(request: Request):
        _owner_only(request, "the device list")
        gate = _gate()
        rows = gate.list()
        caller = remoteauth.device_of(request.scope)
        for row in rows:
            row["locked_out"] = lock is not None and any(
                lock.ledger.is_locked_out(lock.key(i)) for i in _record_ids(row)
            )
            if row["kind"] == remoteauth.OWNER:  # only an owner asks
                row["this_device"] = caller is not None and caller["id"] in _record_ids(row)
        return {
            "devices": rows,
            "returns": gate.returns(time.time() - devices_mod.RETURN_AFTER_SECONDS),
            "tokens": {
                kind: keyring is not None and keyring.enabled(kind)
                for kind in (remoteauth.OWNER, remoteauth.TESTER, remoteauth.PROBE)
            },
        }

    locked = [Depends(_from_the_dashboard), Depends(_action_unlock_required)]

    @app.post("/api/devices/{device_id}/allow", dependencies=locked)
    def allow_device(device_id: str, body: AllowDeviceBody, request: Request):
        _owner_only(request, "the device list")
        gate = _gate()
        try:
            return gate.allow(device_id, body.name)
        except KeyError:
            raise NotFound(f"no device {device_id!r}")
        except ValueError as exc:
            raise ValidationError(str(exc))

    @app.post("/api/devices/{device_id}/deny", dependencies=[Depends(_from_the_dashboard)])
    def deny_device(device_id: str, request: Request):
        _owner_only(request, "the device list")
        gate = _gate()
        try:
            return gate.deny(device_id)
        except KeyError:
            raise NotFound(f"no device {device_id!r}")

    @app.delete("/api/devices/{device_id}", dependencies=[Depends(_from_the_dashboard)])
    def forget_device(device_id: str, request: Request):
        _owner_only(request, "the device list")
        _gate().forget(device_id)
        return Response(status_code=204)

    @app.post(
        "/api/devices/{device_id}/clear-lockout",
        status_code=204,
        dependencies=locked,
    )
    def clear_lockout(device_id: str, request: Request):
        """Let a locked-out device try passwords again. From loopback, or
        from a *different* remote device that is unlocked right now: a
        locked-out device can never clear itself. Acts on every record of
        the list entry `device_id` belongs to, as the list shows one state
        for all of them."""
        _owner_only(request, "the device list")
        if lock is None:
            raise NotFound("no terminal lock")
        ids = [device_id]
        if devices is not None:
            entries = map(_record_ids, devices.list())
            ids = next((entry for entry in entries if device_id in entry), ids)
        if remoteauth.is_remote(request.scope):
            caller = remoteauth.device_of(request.scope)
            if caller is None or caller["id"] in ids:
                raise PermissionDenied("a device cannot clear its own lockout")
        for i in ids:
            lock.ledger.clear(lock.key(i))
        return Response(status_code=204)

    @app.post("/api/tokens/{kind}/rotate", dependencies=locked)
    def rotate_token(kind: str, request: Request):
        _owner_only(request, "token rotation")
        if kind not in (remoteauth.OWNER, remoteauth.TESTER, remoteauth.PROBE):
            raise ValidationError(f"unknown token kind {kind!r}")
        if keyring is None or not keyring.enabled(kind):
            raise Conflict("that token is not on")
        token = keyring.rotate(kind)
        # Everyone else on the old token is forgotten (their streams cut)
        # inline, so a failure is a 500 the owner sees. The caller's own
        # device stays: cutting it would cut this very response.
        caller = remoteauth.device_of(request.scope)
        if devices is not None:
            devices.forget_kind(kind, keep=caller["id"] if caller else None)
        response = JSONResponse({"kind": kind, "token": token})
        if caller is not None and caller["kind"] == kind:
            # The caller's browser holds the old token as its login cookie;
            # hand it the new one so it stays signed in (same shape as the
            # login cookie).
            response.headers.append(
                "set-cookie",
                f"{keyring.cookie_for(kind)}={token}; HttpOnly; SameSite=Lax; Path=/",
            )
        return response

    if lock is None:
        return

    # One unlock attempt at a time in this server: the lockout and the
    # hourly limit are checked before the password and recorded after,
    # so parallel guesses must not all pass the check first.
    unlock_attempts = threading.Lock()

    @app.post("/api/terminal/unlock", dependencies=[Depends(_from_the_dashboard)])
    def unlock_terminal(body: UnlockBody, request: Request):
        # Loopback is never locked: a no-op success, so clients need no
        # special case. Sync: scrypt must not run on the event loop.
        if not remoteauth.is_remote(request.scope):
            return {"token": None, "expires_in": None}
        if remoteauth.role_of(request.scope) != remoteauth.OWNER:
            raise PermissionDenied("the terminal is for the owner only")
        if not lock.password.is_set():
            raise TerminalLocked("no_password")
        key = _unlock_key(lock, request.scope)
        with unlock_attempts:
            if lock.ledger.is_locked_out(key):
                raise TerminalLocked("locked_out")
            if lock.ledger.globally_blocked():
                return JSONResponse(
                    status_code=429,
                    content={"detail": "too many wrong passwords; try again later"},
                )
            if lock.password.verify(body.password):
                lock.ledger.record_success(key)
                return {"token": lock.book.issue(key), **lock.times.told()}
            count = lock.ledger.record_failure(key)
        device = remoteauth.device_of(request.scope)
        name = device["name"] if device is not None else "a remote client"
        logger.warning(
            "wrong terminal password from %s (%s): %d of %d",
            name, key, count, termlock.PER_DEVICE_LIMIT,
        )
        if count >= termlock.PER_DEVICE_LIMIT:
            lock.book.revoke_device(key)
            logger.warning("%s (%s) is now locked out of the terminal", name, key)
            on_lockout()
        return JSONResponse(
            status_code=403,
            content={
                "detail": "wrong password",
                "remaining": max(0, termlock.PER_DEVICE_LIMIT - count),
            },
        )

    @app.get("/api/terminal/lock-times", dependencies=[Depends(_from_the_dashboard)])
    def lock_times(request: Request):
        _owner_only(request, "the terminal lock")
        return {"long": lock.times.is_long()}

    @app.put("/api/terminal/lock-times", dependencies=[Depends(_from_the_dashboard)])
    def set_lock_times(
        body: LockTimesBody, request: Request, unlock: str | None = Depends(_action_unlock_required)
    ):
        """For every server of this host, and every device."""
        _owner_only(request, "the terminal lock")
        lock.times.set_long(body.long)
        if body.long and unlock is not None:
            lock.book.lengthen(unlock)
        return {"long": body.long, **lock.times.told()}

    @app.post(
        "/api/terminal/lock",
        status_code=204,
        dependencies=[Depends(_from_the_dashboard)],
    )
    def lock_terminal(x_eyeball_terminal_unlock: str | None = Header(default=None)):
        # Never gated: locking must always work. Revokes only the token sent.
        if x_eyeball_terminal_unlock:
            lock.book.revoke(x_eyeball_terminal_unlock)
        return Response(status_code=204)
