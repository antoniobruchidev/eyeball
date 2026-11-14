import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, remoteauth, store, voice
from eyeball import terminal as terminal_mod
from voice_fakes import FakeTranscriber

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
LOOPBACK_URL = "http://localhost:7317"


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


REFUSAL = "Claude is not the program in front in that terminal; nothing was sent"


@pytest.fixture(autouse=True)
def claude_in_front(monkeypatch):
    # The fixture shells are /bin/sh; voice only reaches Claude in front,
    # so the happy paths pretend it is. Refusal tests override this.
    monkeypatch.setattr(terminal_mod, "foreground_agent", lambda _session: "claude")


def _app(eyeball_dir, transcriber, terminal=True, **tokens):
    built = api.create_app(eyeball_dir, terminal=terminal, transcriber=transcriber, **tokens)
    if terminal:
        built.state.terminals.argv = ["/bin/sh"]
    return built


def _open_session(client) -> tuple[str, list[bytes]]:
    """Open a real session, and capture what gets written to its PTY."""
    session_id = client.post("/api/terminal/sessions").json()["id"]
    written: list[bytes] = []
    client.app.state.terminals.get(session_id).write = written.append
    return session_id, written


def _voice(client, session_id, body=b"audio"):
    return client.post(f"/api/terminal/sessions/{session_id}/voice", content=body)


def test_the_transcript_is_pasted_and_submitted(eyeball_dir):
    fake = FakeTranscriber(text="  run the tests\x1b[201~ ")
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        r = _voice(client, session_id, b"\x00webm-bytes")
    assert r.status_code == 200
    assert r.json() == {"text": "run the tests", "injected": True}
    assert written == [b"\x1b[200~run the tests\x1b[201~\r"]
    assert fake.clips == [b"\x00webm-bytes"]
    assert fake.closed  # the lifespan shut the transcriber down


def test_silence_writes_nothing(eyeball_dir):
    with TestClient(_app(eyeball_dir, FakeTranscriber(text="  ")), base_url=LOOPBACK_URL,
                    headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        r = _voice(client, session_id)
    assert r.json() == {"text": "", "injected": False}
    assert written == []


def test_unknown_session_is_404(eyeball_dir):
    fake = FakeTranscriber()
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        assert _voice(client, "nope").status_code == 404
    assert fake.clips == []  # refused before any transcription


def test_an_exited_session_is_409_before_transcribing(eyeball_dir):
    fake = FakeTranscriber()
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, _ = _open_session(client)
        session = client.app.state.terminals.get(session_id)
        session.exit_status = 0
        assert _voice(client, session_id).status_code == 409
    assert fake.clips == []


def test_a_session_that_ends_while_transcribing_keeps_the_words(eyeball_dir):
    holder = {}

    async def end_it():
        await holder["app"].state.terminals.kill(holder["id"])

    app = _app(eyeball_dir, FakeTranscriber(text="important words", during=end_it))
    holder["app"] = app
    with TestClient(app, base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        holder["id"] = session_id
        r = _voice(client, session_id)
    assert r.status_code == 409
    assert r.json()["text"] == "important words"
    assert written == []


def test_a_transcription_failure_is_503(eyeball_dir):
    with TestClient(_app(eyeball_dir, FakeTranscriber(error="the voice worker exited")),
                    base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        r = _voice(client, session_id)
    assert r.status_code == 503
    assert r.json()["detail"] == "the voice worker exited"
    assert written == []


def test_empty_and_oversized_bodies_are_refused(eyeball_dir):
    fake = FakeTranscriber()
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, _ = _open_session(client)
        assert _voice(client, session_id, b"").status_code == 400
        assert _voice(client, session_id, b"x" * (voice.MAX_CLIP_BYTES + 1)).status_code == 413
        assert _voice(client, session_id, b"x" * voice.MAX_CLIP_BYTES).status_code == 200
    assert len(fake.clips) == 1


def test_the_dashboard_header_is_required(eyeball_dir):
    with TestClient(_app(eyeball_dir, FakeTranscriber()), base_url=LOOPBACK_URL) as client:
        assert client.post("/api/terminal/sessions/x/voice", content=b"a").status_code == 403


def test_route_absent_without_voice_or_without_terminal(eyeball_dir):
    # No route: 404, or 405 when a built dashboard's static mount at "/"
    # catches the path and only allows GET.
    with TestClient(_app(eyeball_dir, None), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        assert _voice(client, "x").status_code in (404, 405)
        assert client.get("/api/config").json()["voice"] is False
    with TestClient(_app(eyeball_dir, FakeTranscriber(), terminal=False), base_url=LOOPBACK_URL,
                    headers=DASHBOARD) as client:
        assert _voice(client, "x").status_code in (404, 405)
        assert client.get("/api/config").json()["voice"] is False


TOKENS = dict(remote_token="owner-tok", tester_token="tester-tok", probe_token="probe-tok")


def _remote(app, token=None):
    client = TestClient(app, base_url="http://localhost", headers=DASHBOARD, follow_redirects=False)
    if token:
        client.cookies.set(remoteauth.COOKIE, token)
    return client


@pytest.mark.parametrize("token,status", [("tester-tok", 403), ("probe-tok", 403), (None, 401)])
def test_only_the_owner_gets_through(eyeball_dir, token, status):
    fake = FakeTranscriber()
    app = _app(eyeball_dir, fake, **TOKENS)
    assert _voice(_remote(app, token), "any").status_code == status
    assert fake.clips == []


def test_config_reports_voice_to_the_owner_only(eyeball_dir):
    app = _app(eyeball_dir, FakeTranscriber(), **TOKENS)
    assert _remote(app, "owner-tok").get("/api/config").json()["voice"] is True
    assert _remote(app, "tester-tok").get("/api/config").json()["voice"] is False
    assert _remote(app, "probe-tok").get("/api/config").json()["voice"] is False


def test_the_handler_checks_the_role_itself(eyeball_dir):
    """Defence in depth: even if the middleware let a tester through, the
    handler refuses it."""
    fake = FakeTranscriber()
    inner = _app(eyeball_dir, fake)

    async def as_tester(scope, receive, send):
        if scope["type"] == "http":
            scope[remoteauth.ROLE_KEY] = remoteauth.TESTER
        await inner(scope, receive, send)

    r = TestClient(as_tester, base_url=LOOPBACK_URL, headers=DASHBOARD).post(
        "/api/terminal/sessions/any/voice", content=b"a")
    assert r.status_code == 403
    assert fake.clips == []


def test_a_body_without_a_content_length_is_capped_while_streaming(eyeball_dir):
    fake = FakeTranscriber()

    def chunks():  # an iterator body: sent chunked, so no Content-Length
        for _ in range(voice.MAX_CLIP_BYTES // 65536 + 2):
            yield b"x" * 65536

    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, _ = _open_session(client)
        r = client.post(f"/api/terminal/sessions/{session_id}/voice", content=chunks())
    assert r.status_code == 413
    assert fake.clips == []


def test_config_and_endpoint_agree_with_may_use_voice(eyeball_dir, monkeypatch):
    """The room feature will widen may_use_voice; both gates must follow it."""
    monkeypatch.setattr(remoteauth, "may_use_voice", lambda role: False)
    fake = FakeTranscriber()
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        assert client.get("/api/config").json()["voice"] is False
        session_id, _ = _open_session(client)
        assert _voice(client, session_id).status_code == 403
    assert fake.clips == []


def test_voice_refused_when_claude_not_in_front(eyeball_dir, monkeypatch):
    monkeypatch.setattr(terminal_mod, "foreground_agent", lambda _session: None)
    fake = FakeTranscriber(text="rm -rf build")
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        r = _voice(client, session_id)
    assert r.status_code == 409
    assert r.json() == {"detail": REFUSAL, "reason": "not_foreground"}
    assert fake.clips == []  # refused before any transcription
    assert written == []


def test_voice_refuses_when_claude_leaves_foreground_during_transcription(
    eyeball_dir, monkeypatch
):
    front = ["claude"]
    monkeypatch.setattr(terminal_mod, "foreground_agent", lambda _session: front[0])

    async def suspend_claude():
        front[0] = None  # e.g. Ctrl-Z while Whisper runs: the shell is back in front

    fake = FakeTranscriber(text="run the tests", during=suspend_claude)
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        r = _voice(client, session_id)
    assert r.status_code == 409
    assert r.json() == {
        "detail": REFUSAL,
        "reason": "not_foreground",
        "text": "run the tests",
    }
    assert fake.clips == [b"audio"]
    assert written == []
