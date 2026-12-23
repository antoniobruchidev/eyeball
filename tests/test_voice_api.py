import time

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, remoteauth, store, voice
from eyeball import terminal as terminal_mod
from voice_fakes import FakeTranscribeClient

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


def _app(eyeball_dir, voice_client, terminal=True, voice_on=None, **tokens):
    """voice_on is `serve --voice`; by default on exactly when a client is given."""
    if voice_on is None:
        voice_on = voice_client is not None
    built = api.create_app(eyeball_dir, terminal=terminal, voice=voice_on,
                           voice_client=voice_client, **tokens)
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
    fake = FakeTranscribeClient(text="  run the tests\x1b[201~ ")
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        r = _voice(client, session_id, b"\x00webm-bytes")
    assert r.status_code == 200
    assert r.json() == {"text": "run the tests", "injected": True}
    assert written == [b"\x1b[200~run the tests\x1b[201~\r"]
    assert fake.clips == [b"\x00webm-bytes"]
    assert fake.closed  # the lifespan shut the client down


def test_silence_writes_nothing(eyeball_dir):
    with TestClient(_app(eyeball_dir, FakeTranscribeClient(text="  ")), base_url=LOOPBACK_URL,
                    headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        r = _voice(client, session_id)
    assert r.json() == {"text": "", "injected": False}
    assert written == []


def test_unknown_session_is_404(eyeball_dir):
    fake = FakeTranscribeClient()
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        assert _voice(client, "nope").status_code == 404
    assert fake.clips == []  # refused before any transcription


def test_an_exited_session_is_409_before_transcribing(eyeball_dir):
    fake = FakeTranscribeClient()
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

    app = _app(eyeball_dir, FakeTranscribeClient(text="important words", during=end_it))
    holder["app"] = app
    with TestClient(app, base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        holder["id"] = session_id
        r = _voice(client, session_id)
    assert r.status_code == 409
    assert r.json()["text"] == "important words"
    assert written == []


def test_endpoint_503_when_transcribe_down_with_reason(eyeball_dir):
    down = "transcribe is not running at http://127.0.0.1:7390"
    with TestClient(_app(eyeball_dir, FakeTranscribeClient(error=down)),
                    base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        r = _voice(client, session_id)
    assert r.status_code == 503
    assert r.json() == {"detail": down, "reason": "voice_unavailable"}
    assert written == []


def test_endpoint_503_when_transcribe_not_set_up(eyeball_dir):
    with TestClient(_app(eyeball_dir, None, voice_on=True), base_url=LOOPBACK_URL,
                    headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        r = _voice(client, session_id)
    assert r.status_code == 503
    assert r.json() == {
        "detail": "voice needs the transcribe service; run eyeball voice-setup",
        "reason": "voice_unavailable",
    }
    assert written == []


def test_empty_and_oversized_bodies_are_refused(eyeball_dir):
    fake = FakeTranscribeClient()
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, _ = _open_session(client)
        assert _voice(client, session_id, b"").status_code == 400
        assert _voice(client, session_id, b"x" * (voice.MAX_CLIP_BYTES + 1)).status_code == 413
        assert _voice(client, session_id, b"x" * voice.MAX_CLIP_BYTES).status_code == 200
    assert len(fake.clips) == 1


def _report(client, session_id, path, **body):
    """As the hooks of the Claude that the fixture shell stands in for."""
    session = client.app.state.terminals.get(session_id)
    r = client.post(f"/api/terminal/sessions/{session_id}/{path}",
                    json={"session_id": "s1", "pid": session.pid, "at": time.monotonic(), **body},
                    headers={"x-eyeball-reply-token": session.reply_token})
    assert r.status_code < 300, r.text


CHAT_HOOK = ("chat/events", {"hook_event_name": "SessionStart", "source": "startup"})
QUESTION_HOOK = ("questions", {"event": "SessionStart"})


def _spoken(client, session_id, mark="?proof=1"):
    return client.post(f"/api/terminal/sessions/{session_id}/voice{mark}", content=b"audio")


@pytest.mark.parametrize("hooks", [(), (CHAT_HOOK,), (QUESTION_HOOK,)])
@pytest.mark.parametrize("mark", ["?proof=1", "?proof=", "?proof=later"])
def test_voice_of_a_new_app_needs_a_claude_that_reports_its_questions(eyeball_dir, hooks, mark):
    fake = FakeTranscribeClient(text="important words")
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        for path, body in hooks:
            _report(client, session_id, path, **body)
        r = _spoken(client, session_id, mark)
    assert r.status_code == 409 and r.json()["reason"] == "hooks_old"
    assert r.json()["text"] == "important words"
    assert written == []


def test_voice_of_a_new_app_reaches_a_claude_that_does(eyeball_dir):
    with TestClient(_app(eyeball_dir, FakeTranscribeClient(text="go on")), base_url=LOOPBACK_URL,
                    headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        for path, body in (CHAT_HOOK, QUESTION_HOOK):
            _report(client, session_id, path, **body)
        r = _spoken(client, session_id)
    assert r.status_code == 200 and r.json() == {"text": "go on", "injected": True}
    assert written == [b"\x1b[200~go on\x1b[201~\r"]


def test_voice_of_the_app_1_0_0_works_without_the_hooks_as_before(eyeball_dir):
    """It says nothing of itself. A question that is known holds it back too."""
    with TestClient(_app(eyeball_dir, FakeTranscribeClient(text="go on")), base_url=LOOPBACK_URL,
                    headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        assert _voice(client, session_id).json() == {"text": "go on", "injected": True}
        _report(client, session_id, "notices", message="Claude needs your permission to use Bash")
        r = _voice(client, session_id)
    assert r.status_code == 409 and r.json()["reason"] == "question_open"
    assert len(written) == 1


@pytest.mark.parametrize("mark", ["", "?proof=1"])
def test_a_question_that_comes_while_transcribing_holds_voice_back(eyeball_dir, mark):
    holder = {}

    async def ask():
        app, session_id = holder["client"].app, holder["id"]
        app.state.questions.notice(app.state.terminals.get(session_id), {})

    with TestClient(_app(eyeball_dir, FakeTranscribeClient(text="yes please", during=ask)),
                    base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        holder.update(client=client, id=session_id)
        for path, body in (CHAT_HOOK, QUESTION_HOOK):
            _report(client, session_id, path, **body)
        r = _spoken(client, session_id, mark)
    assert r.status_code == 409 and r.json()["reason"] == "question_open"
    assert r.json()["text"] == "yes please" and written == []


def test_the_dashboard_header_is_required(eyeball_dir):
    with TestClient(_app(eyeball_dir, FakeTranscribeClient()), base_url=LOOPBACK_URL) as client:
        assert client.post("/api/terminal/sessions/x/voice", content=b"a").status_code == 403


def test_route_absent_without_voice_or_without_terminal(eyeball_dir):
    # No route: 404, or 405 when a built dashboard's static mount at "/"
    # catches the path and only allows GET.
    with TestClient(_app(eyeball_dir, None), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        assert _voice(client, "x").status_code in (404, 405)
        assert client.get("/api/config").json()["voice"] is False
    with TestClient(_app(eyeball_dir, FakeTranscribeClient(), terminal=False), base_url=LOOPBACK_URL,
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
    fake = FakeTranscribeClient()
    app = _app(eyeball_dir, fake, **TOKENS)
    assert _voice(_remote(app, token), "any").status_code == status
    assert fake.clips == []


def test_config_reports_voice_to_the_owner_only(eyeball_dir):
    app = _app(eyeball_dir, FakeTranscribeClient(), **TOKENS)
    assert _remote(app, "owner-tok").get("/api/config").json()["voice"] is True
    assert _remote(app, "tester-tok").get("/api/config").json()["voice"] is False
    assert _remote(app, "probe-tok").get("/api/config").json()["voice"] is False


@pytest.mark.parametrize("status", ["ready", "unreachable"])
def test_config_reports_voice_status_for_owner_only(eyeball_dir, status):
    fake = FakeTranscribeClient(status=status)
    app = _app(eyeball_dir, fake, **TOKENS)
    owner = _remote(app, "owner-tok").get("/api/config").json()
    assert owner["voice_status"] == status
    asks = fake.status_asks
    for token in ("tester-tok", "probe-tok"):
        values = _remote(app, token).get("/api/config").json()
        assert "voice_status" not in values and "voice_help" not in values
    assert fake.status_asks == asks  # a restricted caller never triggers a probe


def test_config_has_no_voice_status_without_the_voice_flag(eyeball_dir):
    with TestClient(_app(eyeball_dir, None), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        values = client.get("/api/config").json()
    assert "voice_status" not in values and "voice_help" not in values


@pytest.mark.parametrize("status,voice_flag", [
    ("ready", True), ("loading", False), ("unreachable", False), ("error", False),
])
def test_voice_flag_true_only_when_ready(eyeball_dir, status, voice_flag):
    with TestClient(_app(eyeball_dir, FakeTranscribeClient(status=status)),
                    base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        values = client.get("/api/config").json()
    assert values["voice"] is voice_flag
    assert values["voice_status"] == status


HELP = "https://github.com/antoniobruchidev/transcribe#readme"


@pytest.mark.parametrize("status", ["loading", "unreachable", "error"])
def test_voice_help_when_not_ready(eyeball_dir, status):
    with TestClient(_app(eyeball_dir, FakeTranscribeClient(status=status)),
                    base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        assert client.get("/api/config").json()["voice_help"] == HELP
    with TestClient(_app(eyeball_dir, FakeTranscribeClient(status="ready")),
                    base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        assert "voice_help" not in client.get("/api/config").json()


def test_a_client_alone_does_not_turn_voice_on(eyeball_dir):
    built = api.create_app(eyeball_dir, terminal=True, voice_client=FakeTranscribeClient())
    with TestClient(built, base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        values = client.get("/api/config").json()
        assert _voice(client, "x").status_code in (404, 405)
    assert values["voice"] is False and "voice_status" not in values


def test_invalid_voice_settings_report_error(eyeball_dir):
    built = api.create_app(eyeball_dir, terminal=True, voice=True, voice_settings_invalid=True)
    with TestClient(built, base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        values = client.get("/api/config").json()
    assert values["voice"] is False
    assert values["voice_status"] == "error"
    assert values["voice_help"] == HELP


def test_config_is_200_when_the_client_url_cannot_be_requested(eyeball_dir):
    from eyeball.transcribe_client import TranscribeClient

    client_ = TranscribeClient("http://127.0.0.1:99999", "tok-123")
    with TestClient(_app(eyeball_dir, client_), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        r = client.get("/api/config")
        assert r.status_code == 200
        assert r.json()["voice_status"] == "error"
        session_id, written = _open_session(client)
        v = _voice(client, session_id)
    assert v.status_code == 503 and v.json()["reason"] == "voice_unavailable"
    assert "tok-123" not in v.text
    assert written == []


def test_voice_not_configured_reports_status_and_help(eyeball_dir):
    with TestClient(_app(eyeball_dir, None, voice_on=True), base_url=LOOPBACK_URL,
                    headers=DASHBOARD) as client:
        values = client.get("/api/config").json()
    assert values["voice"] is False
    assert values["voice_status"] == "not_configured"
    assert values["voice_help"] == HELP


@pytest.mark.parametrize("header,filename,content_type", [
    ("audio/mp4", "clip.m4a", "audio/mp4"),
    ("audio/webm;codecs=opus", "clip.webm", "audio/webm"),
    ("audio/ogg", "clip.ogg", "audio/ogg"),
    ("audio/wav", "clip.wav", "audio/wav"),
    ("application/octet-stream", "clip.bin", "application/octet-stream"),
    (None, "clip.bin", "application/octet-stream"),
])
def test_content_type_maps_to_filename(eyeball_dir, header, filename, content_type):
    fake = FakeTranscribeClient()
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, _ = _open_session(client)
        headers = {"content-type": header} if header else {}
        r = client.post(f"/api/terminal/sessions/{session_id}/voice", content=b"audio",
                        headers=headers)
    assert r.status_code == 200
    assert fake.uploads == [(filename, content_type)]


def test_voice_works_after_transcribe_starts_late(eyeball_dir):
    fake = FakeTranscribeClient(status="unreachable",
                                error="transcribe is not running at http://127.0.0.1:7390")
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        assert client.get("/api/config").json()["voice"] is False
        session_id, written = _open_session(client)
        assert _voice(client, session_id).status_code == 503
        # transcribe comes up; eyeball is not restarted
        fake.error = None
        fake.status = "ready"
        assert client.get("/api/config").json()["voice"] is True
        r = _voice(client, session_id)
    assert r.status_code == 200 and r.json()["injected"] is True
    assert written == [b"\x1b[200~hello\x1b[201~\r"]


def test_no_whisper_process_started(eyeball_dir, monkeypatch):
    import asyncio
    import subprocess

    spawned = []
    real_exec = asyncio.create_subprocess_exec

    async def watch_exec(*argv, **kw):
        spawned.append(argv)
        return await real_exec(*argv, **kw)

    def refuse_popen(*a, **kw):
        spawned.append(a)
        raise AssertionError("voice must not start a process")

    fake = FakeTranscribeClient(text="hi")
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, _ = _open_session(client)  # the shell itself is spawned before watching
        monkeypatch.setattr(asyncio, "create_subprocess_exec", watch_exec)
        monkeypatch.setattr(subprocess, "Popen", refuse_popen)
        assert _voice(client, session_id).status_code == 200
    assert spawned == []
    assert fake.clips == [b"audio"]


def test_the_handler_checks_the_role_itself(eyeball_dir):
    """Defence in depth: even if the middleware let a tester through, the
    handler refuses it."""
    fake = FakeTranscribeClient()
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
    fake = FakeTranscribeClient()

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
    fake = FakeTranscribeClient()
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        assert client.get("/api/config").json()["voice"] is False
        session_id, _ = _open_session(client)
        assert _voice(client, session_id).status_code == 403
    assert fake.clips == []


def test_voice_refused_when_claude_not_in_front(eyeball_dir, monkeypatch):
    monkeypatch.setattr(terminal_mod, "foreground_agent", lambda _session: None)
    fake = FakeTranscribeClient(text="rm -rf build")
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
        front[0] = None  # e.g. Ctrl-Z while transcribe runs: the shell is back in front

    fake = FakeTranscribeClient(text="run the tests", during=suspend_claude)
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


@pytest.mark.parametrize("reason", [
    "transcribe could not load its model; see transcribe's log",
    "transcribe refused eyeball's token; run eyeball voice-setup",
])
def test_config_names_the_cause_of_an_error(eyeball_dir, reason):
    fake = FakeTranscribeClient(status="error", reason=reason)
    app = _app(eyeball_dir, fake, **TOKENS)
    assert _remote(app, "owner-tok").get("/api/config").json()["voice_reason"] == reason
    for token in ("tester-tok", "probe-tok"):
        assert "voice_reason" not in _remote(app, token).get("/api/config").json()


@pytest.mark.parametrize("status", ["ready", "loading", "unreachable"])
def test_no_voice_reason_unless_error(eyeball_dir, status):
    fake = FakeTranscribeClient(status=status, reason="something")
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        assert "voice_reason" not in client.get("/api/config").json()


def test_no_voice_reason_when_not_configured(eyeball_dir):
    with TestClient(_app(eyeball_dir, None, voice_on=True), base_url=LOOPBACK_URL,
                    headers=DASHBOARD) as client:
        assert "voice_reason" not in client.get("/api/config").json()


def test_invalid_voice_settings_give_their_reason(eyeball_dir):
    built = api.create_app(eyeball_dir, terminal=True, voice=True, voice_settings_invalid=True)
    with TestClient(built, base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        values = client.get("/api/config").json()
    assert values["voice_reason"] == api.VOICE_SETTINGS_INVALID


def test_a_refused_token_reaches_the_config_without_the_token(eyeball_dir):
    import httpx

    from eyeball.transcribe_client import TOKEN_REFUSED, TranscribeClient

    secret = "a-long-secret-token-value-1234567890"

    def handler(request):
        if request.url.path == "/healthz":
            return httpx.Response(200, json={"ok": True, "model": "m", "loaded": True})
        return httpx.Response(401, json={"error": {"message": "Incorrect API key provided.",
                                                   "code": "invalid_api_key"}})

    client_ = TranscribeClient("http://127.0.0.1:7390", secret,
                               transport=httpx.MockTransport(handler))
    with TestClient(_app(eyeball_dir, client_), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        r = client.get("/api/config")
    values = r.json()
    assert values["voice_status"] == "error" and values["voice"] is False
    assert values["voice_reason"] == TOKEN_REFUSED
    assert secret not in r.text


QUESTION = {
    "detail": "Claude is asking for permission in that terminal; answer it first",
    "reason": "question_open",
}


def _hook(client, session_id, path, body):
    """Post what a Claude Code hook would, with the session's own token."""
    token = client.app.state.terminals.get(session_id).reply_token
    r = client.post(f"/api/terminal/sessions/{session_id}/{path}", json=body,
                    headers={"x-eyeball-reply-token": token})
    assert r.status_code < 300


def _ask_permission(client, session_id):
    _hook(client, session_id, "notices", {"message": "Claude needs your permission to use Bash"})


def _event(client, session_id, name):
    _hook(client, session_id, "handoffs/events", {"event": name})


def test_voice_is_refused_while_claude_asks_for_permission(eyeball_dir):
    fake = FakeTranscribeClient(text="run the tests")
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        _ask_permission(client, session_id)
        r = _voice(client, session_id)
    assert r.status_code == 409
    assert r.json() == QUESTION
    assert fake.clips == []  # refused before any transcription
    assert written == []


def test_a_question_that_opens_while_transcribing_keeps_the_words(eyeball_dir):
    holder = {}

    async def ask():
        state = holder["app"].state
        state.questions.notice(state.terminals.get(holder["id"]), {})

    app = _app(eyeball_dir, FakeTranscribeClient(text="run the tests", during=ask))
    holder["app"] = app
    with TestClient(app, base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        holder["id"] = session_id
        r = _voice(client, session_id)
    assert r.status_code == 409
    assert r.json() == {**QUESTION, "text": "run the tests"}
    assert written == []


@pytest.mark.parametrize("event", ["UserPromptSubmit", "Stop"])
def test_voice_is_written_again_once_the_question_is_over(eyeball_dir, event):
    with TestClient(_app(eyeball_dir, FakeTranscribeClient(text="go on")), base_url=LOOPBACK_URL,
                    headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        _ask_permission(client, session_id)
        _event(client, session_id, event)
        r = _voice(client, session_id)
    assert r.json() == {"text": "go on", "injected": True}
    assert written == [b"\x1b[200~go on\x1b[201~\r"]


@pytest.mark.parametrize("event", ["PostToolUse", "PostToolUseFailure"])
def test_a_finished_tool_does_not_say_the_question_is_over(eyeball_dir, event):
    # Another tool, or a subagent's, may finish while the dialog is still up.
    with TestClient(_app(eyeball_dir, FakeTranscribeClient()), base_url=LOOPBACK_URL,
                    headers=DASHBOARD) as client:
        session_id, written = _open_session(client)
        _ask_permission(client, session_id)
        _event(client, session_id, event)
        r = _voice(client, session_id)
    assert r.json() == QUESTION
    assert written == []


def test_a_question_in_one_terminal_does_not_hold_another(eyeball_dir):
    with TestClient(_app(eyeball_dir, FakeTranscribeClient()), base_url=LOOPBACK_URL,
                    headers=DASHBOARD) as client:
        asking, _ = _open_session(client)
        other, written = _open_session(client)
        _ask_permission(client, asking)
        assert _voice(client, other).json()["injected"] is True
    assert len(written) == 1
