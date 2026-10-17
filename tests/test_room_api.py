"""The room's routes: who may post, what a push may carry, how audio is served."""

import json

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, push, remoteauth, room, store
from eyeball.devices import DeviceGate

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
OWNER_TOK = "owner-tok"
TESTER_TOK = "tester-tok"
AUDIO = b"\x00\x00\x00\x18ftypM4A fake"
M4A = {"content-type": "audio/mp4"}


class _Pusher:
    def __init__(self):
        self._all = []

    @property
    def kinds(self):
        # A device knocking buzzes too; these tests are about messages.
        return [k for k in self._all if k == "message"]

    def notify(self, kind):
        self._all.append(kind)


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    (d / "remote_token").write_text(OWNER_TOK + "\n")
    (d / "tester_token").write_text(TESTER_TOK + "\n")
    return d


@pytest.fixture
def gate(eyeball_dir):
    return DeviceGate(config.db_path(eyeball_dir))


@pytest.fixture
def pusher():
    return _Pusher()


@pytest.fixture
def app(eyeball_dir, gate, pusher):
    return api.create_app(
        eyeball_dir, remote_token=OWNER_TOK, tester_token=TESTER_TOK,
        devices=gate, push_sender=pusher,
    )


def _cookies(token, device=None):
    parts = [f"{remoteauth.COOKIE}={token}"]
    if device:
        parts.append(f"{remoteauth.DEVICE_COOKIE}={device}")
    return {"cookie": "; ".join(parts)}


def _client(app):
    return TestClient(app, headers=DASHBOARD, follow_redirects=False)


def _admit(client, gate, token, name="Admitted"):
    r = client.get("/api/tasks", headers=_cookies(token))
    secret = r.headers["x-eyeball-device"]
    device = next(d for d in gate.list() if d["state"] == "pending")
    gate.allow(device["id"], name)
    return _cookies(token, secret), device["id"]


def test_tester_device_posts_and_lists(app, gate, pusher):
    with _client(app) as c:
        tester, dev = _admit(c, gate, TESTER_TOK, "Ann")
        r = c.post("/api/room/messages", json={"body": " hi ", "secret": False}, headers=tester)
        assert r.status_code == 200
        msg = r.json()
        assert msg["body"] == "hi" and msg["mine"] is True
        assert msg["sender"] == {"id": dev, "name": "Ann", "kind": "tester"}
        listed = c.get("/api/room", headers=tester).json()
        assert [m["id"] for m in listed["messages"]] == [msg["id"]]
        assert listed["unread"] == 0  # your own words are not unread
        assert c.get("/api/room/unread", headers=tester).json() == {"unread": 0}
    assert pusher.kinds == ["message"]


def test_owner_sees_unread_marks_read_and_does_not_buzz(app, gate, pusher):
    with _client(app) as c:
        tester, _ = _admit(c, gate, TESTER_TOK)
        mid = c.post("/api/room/messages", json={"body": "yo"}, headers=tester).json()["id"]
        pusher._all.clear()
        owner, _ = _admit(c, gate, OWNER_TOK)
        assert c.get("/api/room", headers=owner).json()["unread"] == 1
        assert c.get("/api/room", headers=owner).json()["messages"][0]["mine"] is False
        assert c.post("/api/room/messages", json={"body": "reply"}, headers=owner).status_code == 200
        assert pusher.kinds == []
        assert c.post("/api/room/read", json={"last_id": mid}, headers=owner).status_code == 204
        assert c.get("/api/room/unread", headers=owner).json() == {"unread": 0}
        after = c.get(f"/api/room?after={mid}", headers=owner).json()
        assert [m["body"] for m in after["messages"]] == ["reply"]


def test_owner_device_posts_as_the_owner(app, gate):
    with _client(app) as c:
        owner, _ = _admit(c, gate, OWNER_TOK)
        msg = c.post("/api/room/messages", json={"body": "boss"}, headers=owner).json()
    assert msg["sender"]["id"] == "owner" and msg["sender"]["kind"] == "owner"


def test_text_validation_is_400(eyeball_dir):
    with _client(api.create_app(eyeball_dir)) as c:  # loopback: the owner
        assert c.post("/api/room/messages", json={"body": "  "}).status_code == 400
        assert c.post("/api/room/messages", json={"body": "x" * 4001}).status_code == 400
        assert c.post("/api/room/messages", json={"body": "x" * 4000}).status_code == 200
        assert c.get("/api/room/unread").json() == {"unread": 0}


def test_the_buzz_switch_gates_the_push(eyeball_dir, gate, pusher, app):
    config.save(eyeball_dir, {"buzz": False})
    with _client(app) as c:
        tester, _ = _admit(c, gate, TESTER_TOK)
        c.post("/api/room/messages", json={"body": "quiet"}, headers=tester)
    assert pusher.kinds == []


def test_a_secret_message_buzzes_with_no_text(app, gate, pusher):
    with _client(app) as c:
        tester, _ = _admit(c, gate, TESTER_TOK)
        c.post("/api/room/messages", json={"body": "my password is hunter2", "secret": True},
               headers=tester)
    assert pusher.kinds == ["message"]
    out = push.messages(["ExponentPushToken[x]"], "message", "proj", "srv")
    assert set(out[0]) == {"to", "title", "data", "sound"}
    assert out[0]["title"] == "Message from proj"
    assert "hunter2" not in json.dumps(out)


def test_tester_cannot_clear_the_room_but_owner_can(app, gate):
    with _client(app) as c:
        tester, _ = _admit(c, gate, TESTER_TOK)
        c.post("/api/room/messages", json={"body": "a"}, headers=tester)
        r = c.delete("/api/room", headers=tester)
        assert r.status_code == 403 and r.text == "not available with the tester token"
        owner, _ = _admit(c, gate, OWNER_TOK)
        assert len(c.get("/api/room", headers=owner).json()["messages"]) == 1
        assert c.get("/api/room", headers=owner).json()["cleared_through"] == 0
        assert c.delete("/api/room", headers=owner).status_code == 204
        body = c.get("/api/room", headers=owner).json()
        assert body["messages"] == [] and body["cleared_through"] == 1
        new = c.post("/api/room/messages", json={"body": "b"}, headers=tester).json()
        assert new["id"] > body["cleared_through"]


def test_delete_is_yours_only_unless_owner(app, gate):
    with _client(app) as c:
        ann, _ = _admit(c, gate, TESTER_TOK, "Ann")
        bob, _ = _admit(c, gate, TESTER_TOK, "Bob")
        mid = c.post("/api/room/messages", json={"body": "ann's"}, headers=ann).json()["id"]
        assert c.delete(f"/api/room/messages/{mid}", headers=bob).status_code == 403
        assert c.delete(f"/api/room/messages/{mid}", headers=ann).status_code == 204
        owner, _ = _admit(c, gate, OWNER_TOK)
        assert c.delete("/api/room/messages/9999", headers=owner).status_code == 404
        gone = c.get("/api/room", headers=owner).json()["messages"][0]
        assert gone["deleted"] is True and gone["body"] is None


def test_voice_round_trip(app, gate, eyeball_dir, pusher):
    with _client(app) as c:
        tester, _ = _admit(c, gate, TESTER_TOK)
        r = c.post("/api/room/voice?duration_ms=2500&secret=1", content=AUDIO,
                   headers={**tester, **M4A})
        assert r.status_code == 200
        msg = r.json()
        assert msg["audio"] is True and msg["duration_ms"] == 2500 and msg["secret"] is True
        got = c.get(f"/api/room/messages/{msg['id']}/audio", headers=tester)
        assert got.status_code == 200 and got.content == AUDIO
        assert got.headers["content-type"] == "audio/mp4"
        assert got.headers["cache-control"] == "no-store"
        part = c.get(f"/api/room/messages/{msg['id']}/audio",
                     headers={**tester, "range": "bytes=0-9"})
        assert part.status_code == 206 and part.content == AUDIO[:10]
        assert (eyeball_dir / "room" / f"{msg['id']}.m4a").exists()
        c.delete(f"/api/room/messages/{msg['id']}", headers=tester)
        assert c.get(f"/api/room/messages/{msg['id']}/audio", headers=tester).status_code == 404
    assert pusher.kinds == ["message"]


def test_voice_rejections_are_400(eyeball_dir):
    with _client(api.create_app(eyeball_dir)) as c:
        url = "/api/room/voice?duration_ms=1000"
        assert c.post(url, content=AUDIO, headers={"content-type": "audio/wav"}).status_code == 400
        assert c.post(url, content=b"", headers=M4A).status_code == 400
        assert c.post(url, content=b"x" * (room.MAX_VOICE_BYTES + 1), headers=M4A).status_code == 400
        assert c.post("/api/room/voice?duration_ms=120001", content=AUDIO, headers=M4A).status_code == 400
        assert c.post("/api/room/voice", content=AUDIO, headers=M4A).status_code == 400
        assert c.post("/api/room/voice?duration_ms=abc", content=AUDIO, headers=M4A).status_code == 400
        ok = c.post(url, content=AUDIO, headers={"content-type": "Audio/MP4; codecs=mp4a"})
        assert ok.status_code == 200


def test_a_restricted_caller_without_a_gate_is_not_the_owner(eyeball_dir):
    app = api.create_app(eyeball_dir, remote_token=OWNER_TOK, tester_token=TESTER_TOK)
    with _client(app) as c:
        msg = c.post("/api/room/messages", json={"body": "hi"},
                     headers=_cookies(TESTER_TOK)).json()
    assert msg["sender"] == {"id": "tester", "name": "Tester", "kind": "tester"}


def test_event_stream_announces_the_room(eyeball_dir):
    import asyncio

    async def go():
        conn = store.connect(config.db_path(eyeball_dir))
        async def snap():
            return room.fingerprint(conn)
        stream = api._event_stream(config.db_path(eyeball_dir), poll_seconds=0.01,
                                   room_snapshot=snap, should_stop=None)
        frames = []
        async for frame in stream:
            frames.append(frame)
            if any(f.startswith("event: room") for f in frames):
                break
        await stream.aclose()
        conn.close()
        return frames

    assert any(f.startswith("event: room") for f in asyncio.run(go()))


def test_a_typed_tester_message_buzzes_through_the_real_pusher(eyeball_dir, gate):
    # The text route is a sync def, so FastAPI runs it on a worker thread
    # where there is no running loop; the real Pusher must still send.
    import threading

    posted = threading.Event()
    sent = []

    def post(url, payload):
        sent.extend(m["data"]["kind"] for m in payload)
        posted.set()
        return {"data": [{"status": "ok"} for _ in payload]}

    real = push.Pusher(eyeball_dir, post=post)
    built = api.create_app(
        eyeball_dir, remote_token=OWNER_TOK, tester_token=TESTER_TOK,
        devices=gate, push_sender=real,
    )
    config.save(eyeball_dir, {"buzz": False})  # no "device" push from _admit
    with _client(built) as c:
        tester, _ = _admit(c, gate, TESTER_TOK)
        conn = store.connect(config.db_path(eyeball_dir))
        try:
            store.add_push_token(conn, "ExponentPushToken[owner]")
        finally:
            conn.close()
        config.save(eyeball_dir, {"buzz": True})
        r = c.post("/api/room/messages", json={"body": "typed"}, headers=tester)
        assert r.status_code == 200
        assert posted.wait(3)
    assert sent == ["message"]
