import asyncio
import json
import time

from fastapi.responses import StreamingResponse
from starlette.requests import Request

from eyeball import api, config, store


def test_change_token_moves_when_a_task_is_created(conn):
    before = store.change_token(conn)
    store.create_task(conn, title="a", path="/a", what_to_check="w")
    assert store.change_token(conn) != before


def test_change_token_moves_when_a_verdict_is_recorded(conn):
    t = store.create_task(conn, title="a", path="/a", what_to_check="w")
    before = store.change_token(conn)
    store.set_verdict(conn, t["id"], "pass", actor="human")
    assert store.change_token(conn) != before


def test_change_token_is_stable_without_writes(conn):
    store.create_task(conn, title="a", path="/a", what_to_check="w")
    assert store.change_token(conn) == store.change_token(conn)


# NOTE on coverage: live SSE over real HTTP is not exercised here. FastAPI's
# TestClient (and httpx's ASGITransport underneath it) fully buffer an ASGI
# app's response body before returning anything to the caller, so a request
# against a never-ending generator like `_event_stream` hangs the test
# process forever rather than failing — confirmed by direct experiment
# against this repo's installed fastapi/starlette/httpx versions. The tests
# below instead drive `_event_stream` directly as a plain async generator,
# with every wait bounded by `asyncio.wait_for` so a regression is a
# failure, never a hang. The wire format (that a task filed while the
# dashboard is open appears without a refresh) is verified by hand during
# Task 16's manual check instead.


async def _next_frame(gen, timeout=1.0):
    return await asyncio.wait_for(gen.__anext__(), timeout=timeout)


def test_first_frame_is_immediate_and_carries_a_token(db_path):
    store.init_db(db_path)
    poll_seconds = 0.01

    async def run():
        gen = api._event_stream(db_path, poll_seconds=poll_seconds)
        try:
            t0 = time.monotonic()
            frame = await _next_frame(gen)
            elapsed = time.monotonic() - t0
        finally:
            await gen.aclose()
        return frame, elapsed

    frame, elapsed = asyncio.run(run())
    assert frame.startswith("event: tasks\n")
    payload = json.loads(frame.split("data: ", 1)[1].strip())
    assert "token" in payload
    # Proves the sleep sits at the end of the loop body, not the start: if it
    # were first, the first frame would take a full poll_seconds to arrive.
    # Bounded against the interval this test actually configured (not the
    # production POLL_SECONDS constant), with margin for scheduling jitter
    # but well short of a full poll interval, so a sleep-first regression
    # genuinely fails this assertion instead of coasting under a slack bound.
    assert elapsed < poll_seconds / 2


def test_a_write_produces_a_new_frame_with_a_changed_token(db_path):
    store.init_db(db_path)

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01)
        try:
            first = await _next_frame(gen)
            conn = store.connect(db_path)
            try:
                store.create_task(conn, title="a", path="/a", what_to_check="w")
            finally:
                conn.close()
            second = await _next_frame(gen)
        finally:
            await gen.aclose()
        return first, second

    first, second = asyncio.run(run())
    first_token = json.loads(first.split("data: ", 1)[1].strip())["token"]
    second_token = json.loads(second.split("data: ", 1)[1].strip())["token"]
    assert first_token != second_token


def test_keepalive_fires_when_nothing_changes(db_path):
    store.init_db(db_path)

    # keepalive fires after 7 unchanged ticks; pull frames until we see one.
    async def run_until_keepalive():
        gen = api._event_stream(db_path, poll_seconds=0.01)
        try:
            await _next_frame(gen)  # initial "tasks" frame
            for _ in range(10):
                chunk = await _next_frame(gen)
                if chunk == ": keepalive\n\n":
                    return chunk
            raise AssertionError("no keepalive frame seen")
        finally:
            await gen.aclose()

    chunk = asyncio.run(run_until_keepalive())
    assert chunk == ": keepalive\n\n"


def test_events_route_is_wired_as_a_streaming_sse_response(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    app = api.create_app(d)

    route = next(r for r in app.routes if getattr(r, "path", None) == "/api/events")
    assert "GET" in route.methods

    async def call_endpoint():
        return await asyncio.wait_for(route.endpoint(Request({"type": "http", "headers": []})), timeout=1.0)

    response = asyncio.run(call_endpoint())
    assert isinstance(response, StreamingResponse)
    assert response.media_type == "text/event-stream"


def test_a_services_frame_follows_the_tasks_frame(db_path):
    store.init_db(db_path)

    async def snapshot():
        return "steady"

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01, services_snapshot=snapshot)
        try:
            return await _next_frame(gen), await _next_frame(gen)
        finally:
            await gen.aclose()

    tasks_frame, services_frame = asyncio.run(run())

    assert tasks_frame.startswith("event: tasks\n")
    assert services_frame.startswith("event: services\n")
    assert json.loads(services_frame.split("data: ", 1)[1])["token"] == "steady"


def test_a_services_frame_is_pushed_when_the_status_moves(db_path):
    store.init_db(db_path)
    current = {"value": "down"}

    async def snapshot():
        return current["value"]

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01, services_snapshot=snapshot)
        try:
            await _next_frame(gen)   # tasks
            await _next_frame(gen)   # services, first time
            current["value"] = "up"
            return await _next_frame(gen)
        finally:
            await gen.aclose()

    frame = asyncio.run(run())

    assert frame.startswith("event: services\n")
    assert json.loads(frame.split("data: ", 1)[1])["token"] == "up"


def test_a_steady_status_does_not_push_every_tick(db_path):
    """Otherwise uptime alone would make this a two-second heartbeat."""
    store.init_db(db_path)

    async def snapshot():
        return "steady"

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01, services_snapshot=snapshot)
        try:
            await _next_frame(gen)   # tasks
            await _next_frame(gen)   # services
            return await _next_frame(gen, timeout=2.0)
        finally:
            await gen.aclose()

    assert asyncio.run(run()).startswith(":")


def test_the_stream_is_unchanged_without_a_services_snapshot(db_path):
    store.init_db(db_path)

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01)
        try:
            return await _next_frame(gen), await _next_frame(gen, timeout=2.0)
        finally:
            await gen.aclose()

    first, second = asyncio.run(run())

    assert first.startswith("event: tasks\n")
    assert second.startswith(":")


def test_a_raising_services_snapshot_does_not_kill_the_stream(db_path):
    """A bad probe must not take the tasks half of the connection down with it.

    Without a guard, an exception from `services_snapshot()` propagates
    straight out of the generator on `await`, so the whole SSE connection
    dies — every open tab silently stops hearing about new tasks too, not
    just services. The proof this survived is a *tasks* frame arriving
    after the raise, not just that the call didn't blow up the test.
    """
    store.init_db(db_path)

    async def snapshot():
        raise RuntimeError("boom")

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01, services_snapshot=snapshot)
        try:
            first = await _next_frame(gen)  # tasks
            second = await _next_frame(gen)  # services, encodes the failure
            conn = store.connect(db_path)
            try:
                store.create_task(conn, title="a", path="/a", what_to_check="w")
            finally:
                conn.close()
            third = await _next_frame(gen)  # tasks again: stream is still alive
        finally:
            await gen.aclose()
        return first, second, third

    first, second, third = asyncio.run(run())

    assert first.startswith("event: tasks\n")
    assert second.startswith("event: services\n")
    assert json.loads(second.split("data: ", 1)[1])["token"].startswith("error:")
    assert third.startswith("event: tasks\n")


def test_a_screener_frame_follows_the_tasks_frame(db_path):
    store.init_db(db_path)

    async def snapshot():
        return "steady"

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01, screener_snapshot=snapshot)
        try:
            return await _next_frame(gen), await _next_frame(gen)
        finally:
            await gen.aclose()

    tasks_frame, screener_frame = asyncio.run(run())

    assert tasks_frame.startswith("event: tasks\n")
    assert screener_frame.startswith("event: screener\n")
    assert json.loads(screener_frame.split("data: ", 1)[1])["token"] == "steady"


def test_a_screener_frame_is_pushed_when_the_status_moves(db_path):
    store.init_db(db_path)
    current = {"value": "a"}

    async def snapshot():
        return current["value"]

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01, screener_snapshot=snapshot)
        try:
            await _next_frame(gen)   # tasks
            await _next_frame(gen)   # screener, first time
            current["value"] = "b"
            return await _next_frame(gen)
        finally:
            await gen.aclose()

    frame = asyncio.run(run())

    assert frame.startswith("event: screener\n")
    assert json.loads(frame.split("data: ", 1)[1])["token"] == "b"


def test_a_raising_screener_snapshot_does_not_kill_the_stream(db_path):
    """A bad probe must not take the tasks half of the connection down with it.

    Without a guard, an exception from `screener_snapshot()` propagates
    straight out of the generator on `await`, so the whole SSE connection
    dies — every open tab silently stops hearing about new tasks too, not
    just the screener. The proof this survived is a *tasks* frame arriving
    after the raise, not just that the call didn't blow up the test.
    """
    store.init_db(db_path)

    async def snapshot():
        raise RuntimeError("boom")

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01, screener_snapshot=snapshot)
        try:
            first = await _next_frame(gen)  # tasks
            second = await _next_frame(gen)  # screener, encodes the failure
            conn = store.connect(db_path)
            try:
                store.create_task(conn, title="a", path="/a", what_to_check="w")
            finally:
                conn.close()
            third = await _next_frame(gen)  # tasks again: stream is still alive
        finally:
            await gen.aclose()
        return first, second, third

    first, second, third = asyncio.run(run())

    assert first.startswith("event: tasks\n")
    assert second.startswith("event: screener\n")
    assert json.loads(second.split("data: ", 1)[1])["token"].startswith("error:")
    assert third.startswith("event: tasks\n")


def test_a_devices_frame_is_pushed_when_the_snapshot_moves(db_path):
    store.init_db(db_path)
    current = {"value": "1"}

    async def snapshot():
        return current["value"]

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01, devices_snapshot=snapshot)
        try:
            await _next_frame(gen)   # tasks
            first = await _next_frame(gen)
            current["value"] = "2"
            return first, await _next_frame(gen)
        finally:
            await gen.aclose()

    first, second = asyncio.run(run())
    assert first.startswith("event: devices\n")
    assert json.loads(second.split("data: ", 1)[1])["token"] == "2"


def test_a_raising_devices_snapshot_does_not_kill_the_stream(db_path):
    store.init_db(db_path)

    async def snapshot():
        raise RuntimeError("boom")

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01, devices_snapshot=snapshot)
        try:
            await _next_frame(gen)
            return await _next_frame(gen)
        finally:
            await gen.aclose()

    frame = asyncio.run(run())
    assert frame.startswith("event: devices\n")
    assert json.loads(frame.split("data: ", 1)[1])["token"].startswith("error:")


class _StubSupervisor:
    """Enough of a Supervisor for `/api/events` to fingerprint. Spawns nothing."""

    def __init__(self):
        self.state = "down"

    async def status(self, services):
        return [{
            "name": s.name, "start": s.start, "stop": s.stop, "cwd": s.cwd,
            "cwd_abs": f"/abs/{s.cwd}", "url": s.url,
            "state": self.state, "ours": self.state == "up",
            "pid": None, "started_at": None, "exit_code": None,
            "phase": None, "step": None, "failure": None,
        } for s in services]


def test_the_live_route_streams_the_real_supervisors_status(tmp_path, monkeypatch):
    """The route-to-snapshot seam, driven end to end.

    Every other test here hand-builds a `services_snapshot` and passes it
    to `_event_stream` itself, so all of them stay green if the route
    stops passing its own closure — deleting `services_snapshot=` from
    the `StreamingResponse` call was verified to break nothing. This one
    takes frames off the `StreamingResponse` the real route actually
    returns, so the only thing that can produce a `services` frame here
    is the route having wired its closure in.

    Frames are pulled from `response.body_iterator` rather than through
    `TestClient` for the reason the NOTE at the top of this file gives:
    a buffering client against a never-ending generator hangs instead of
    failing. Every wait is bounded, so a regression is a failure.

    `_event_stream` is wrapped only to shorten the tick — `poll_seconds`
    is already the injectable knob its docstring describes, but the route
    takes the default and this test needs a second tick without a
    two-second wall-clock wait. The generator, the route, and the
    closure are all the production ones.
    """
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    (d / "services.json").write_text(
        json.dumps({"services": [{"name": "web", "start": [{"cmd": "npm run dev"}]}]})
    )
    stub = _StubSupervisor()

    real_stream = api._event_stream
    monkeypatch.setattr(
        api,
        "_event_stream",
        lambda db_path, **kw: real_stream(db_path, poll_seconds=0.01, **kw),
    )

    app = api.create_app(d, supervisor=stub)
    route = next(r for r in app.routes if getattr(r, "path", None) == "/api/events")

    async def run():
        response = await asyncio.wait_for(route.endpoint(Request({"type": "http", "headers": []})), timeout=1.0)
        frames = response.body_iterator
        try:
            await _next_frame(frames)  # tasks
            first = await _next_frame(frames)
            # `create_app` self-constructs a real Screener with no batch
            # running, whose fingerprint is stable, so this fires exactly
            # once (a real change from the None sentinel) and never again
            # in this test — drained so it doesn't get mistaken below for
            # the second services frame.
            screener_frame = await _next_frame(frames)
            await _next_frame(frames)  # room: stable too
            await _next_frame(frames)  # sends: stable too
            stub.state = "up"
            second = await _next_frame(frames)
        finally:
            await frames.aclose()
        return first, screener_frame, second

    first, screener_frame, second = asyncio.run(run())

    assert first.startswith("event: services\n")
    assert screener_frame.startswith("event: screener\n")
    assert second.startswith("event: services\n")
    down = json.loads(json.loads(first.split("data: ", 1)[1])["token"])
    up = json.loads(json.loads(second.split("data: ", 1)[1])["token"])
    assert down == [["web", "down", False, None, None, None, None]]
    assert up == [["web", "up", True, None, None, None, None]]


def _devices_snapshot_passed(tmp_path, monkeypatch, token_cookie):
    from fastapi.testclient import TestClient

    from eyeball.devices import DeviceGate

    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    store.init_db(config.db_path(eyeball_dir))
    gate = DeviceGate(config.db_path(eyeball_dir))
    seen = {}

    async def fake_stream(db_path, **kwargs):
        seen.update(kwargs)
        yield ": done\n\n"

    monkeypatch.setattr(api, "_event_stream", fake_stream)
    app = api.create_app(
        eyeball_dir, remote_token="owner-tok", tester_token="tester-tok", devices=gate
    )
    with TestClient(app, headers={api.DASHBOARD_HEADER: "1"}) as c:
        r = c.get("/api/tasks", headers={"cookie": f"eyeball_remote={token_cookie}"})
        gate.allow(gate.list()[0]["id"], "x")
        cookie = f"eyeball_remote={token_cookie}; eyeball_device={r.headers['x-eyeball-device']}"
        c.get("/api/events", headers={"cookie": cookie})
    return seen, gate


def test_the_route_hands_the_owner_the_gate_fingerprint(tmp_path, monkeypatch):
    seen, gate = _devices_snapshot_passed(tmp_path, monkeypatch, "owner-tok")
    assert asyncio.run(seen["devices_snapshot"]()) == gate.fingerprint()


def test_the_route_does_not_hand_a_tester_the_devices_snapshot(tmp_path, monkeypatch):
    seen, _ = _devices_snapshot_passed(tmp_path, monkeypatch, "tester-tok")
    assert seen["devices_snapshot"] is None


def test_sends_frame_follows_the_snapshot_and_is_owner_only(db_path):
    store.init_db(db_path)

    async def snapshot():
        conn = store.connect(db_path)
        try:
            return str(store.latest_file_rowid(conn))
        finally:
            conn.close()

    def send():
        conn = store.connect(db_path)
        try:
            store.add_file_item(conn, path="a.txt", checkout="/x", reason=None,
                                is_dir=False, session_id=None)
        finally:
            conn.close()

    async def owner():
        gen = api._event_stream(db_path, poll_seconds=0.01, sends_snapshot=snapshot)
        try:
            await _next_frame(gen)  # tasks
            first = await _next_frame(gen)
            send()
            return first, await _next_frame(gen)
        finally:
            await gen.aclose()

    async def tester():
        gen = api._event_stream(db_path, poll_seconds=0.01)
        try:
            await _next_frame(gen)  # tasks
            send()
            frames = [await _next_frame(gen) for _ in range(3)]
            assert all("event: sends" not in f for f in frames)
        finally:
            await gen.aclose()

    first, second = asyncio.run(owner())
    assert first.startswith("event: sends\n")
    assert second.startswith("event: sends\n")
    assert json.loads(second.split("data: ", 1)[1])["token"] == "1"
    asyncio.run(tester())
