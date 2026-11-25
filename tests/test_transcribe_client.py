import asyncio

import httpx
import pytest

from eyeball import transcribe_client
from eyeball.transcribe_client import MODEL_FAILED, TOKEN_REFUSED, TranscribeClient
from eyeball.voice import TranscriptionError

URL = "http://transcribe.test:7390"
TOKEN = "s3cret-token-value"


def run(coro):
    return asyncio.run(coro)


def err(status, code, message="boom"):
    return httpx.Response(
        status, json={"error": {"message": message, "type": "x", "code": code}}
    )


def client_for(handler):
    return TranscribeClient(URL, TOKEN, transport=httpx.MockTransport(handler))


def transcribe(handler, **kw):
    async def go():
        c = client_for(handler)
        try:
            return await c.transcribe(b"audio", "clip.m4a", "audio/mp4"), c.status
        finally:
            await c.aclose()

    return run(go())


def failure(handler):
    async def go():
        c = client_for(handler)
        try:
            with pytest.raises(TranscriptionError) as exc:
                await c.transcribe(b"audio", "clip.m4a", "audio/mp4")
            return str(exc.value), c.status
        finally:
            await c.aclose()

    return run(go())


def test_clip_sent_with_filename_and_type():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["ctype"] = request.headers["content-type"]
        seen["body"] = request.content
        return httpx.Response(200, json={"text": "hi"})

    transcribe(handler)
    assert seen["url"] == URL + "/v1/audio/transcriptions"
    assert seen["auth"] == f"Bearer {TOKEN}"
    assert seen["ctype"].startswith("multipart/form-data")
    body = seen["body"]
    assert b'name="file"; filename="clip.m4a"' in body
    assert b"Content-Type: audio/mp4" in body
    assert b'name="response_format"' in body and b"json" in body
    assert b"language" not in body


def test_returns_text():
    text, status = transcribe(lambda r: httpx.Response(200, json={"text": " hello "}))
    assert text == "hello"
    assert status == "ready"


def test_unreachable_message_and_status():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    msg, status = failure(handler)
    assert msg == f"transcribe is not running at {URL}"
    assert status == "unreachable"


def test_connect_timeout_is_unreachable_like_the_probe():
    def handler(request):
        raise httpx.ConnectTimeout("slow", request=request)

    msg, status = failure(handler)
    assert msg == f"transcribe is not running at {URL}"
    assert status == "unreachable"


def test_read_timeout_is_too_long():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    msg, status = failure(handler)
    assert msg == "transcribe took too long"
    assert status == "error"


def test_an_unexpected_failure_is_an_error_without_the_token():
    def handler(request):
        raise OverflowError(f"connect(): port must be 0-65535 {TOKEN}")

    msg, status = failure(handler)
    assert msg == f"eyeball could not send the clip to transcribe at {URL}"
    assert TOKEN not in msg
    assert status == "error"


def test_probe_of_a_url_that_cannot_be_requested_is_error():
    async def go():
        c = TranscribeClient("http://127.0.0.1:99999", TOKEN)
        try:
            return await c.probe(), await c.current_status()
        finally:
            await c.aclose()

    assert run(go()) == ("error", "error")


def test_401_is_error_not_unreachable():
    msg, status = failure(lambda r: err(401, "invalid_api_key"))
    assert msg == "transcribe refused eyeball's token; run eyeball voice-setup"
    assert status == "error"


def test_loading_and_queue_full_messages():
    msg, status = failure(lambda r: err(503, "model_loading"))
    assert msg == "transcribe is still loading its model; try again in a moment"
    assert status == "loading"
    msg, _ = failure(lambda r: err(503, "queue_full"))
    assert msg == "transcribe is busy; try again in a moment"
    msg, _ = failure(lambda r: err(504, "timeout"))
    assert msg == "transcribe took too long"
    msg, _ = failure(lambda r: err(413, "too_large"))
    assert msg == "that recording is too large for transcribe"
    msg, _ = failure(lambda r: err(500, "internal", "it broke"))
    assert msg == "it broke"


def probe_with(body):
    async def go():
        c = client_for(lambda r: httpx.Response(200, json=body))
        try:
            return await c.probe(), c.status
        finally:
            await c.aclose()

    return run(go())


def test_probe_statuses():
    assert probe_with({"ok": True, "model": "m", "loaded": True}) == ("ready", "ready")
    assert probe_with({"ok": True, "model": "m", "loaded": False})[0] == "loading"
    assert probe_with({"ok": False, "model": "m", "loaded": False, "error": "x"})[0] == "error"

    def down(request):
        raise httpx.ConnectTimeout("slow", request=request)

    async def go():
        c = client_for(down)
        try:
            return await c.probe()
        finally:
            await c.aclose()

    assert run(go()) == "unreachable"


def test_status_recovers_after_transcribe_comes_back():
    up = {"v": False}

    def handler(request):
        if not up["v"]:
            raise httpx.ConnectError("refused", request=request)
        if request.url.path == "/healthz":
            return httpx.Response(200, json={"ok": True, "model": "m", "loaded": True})
        return httpx.Response(200, json={"text": "x"})

    async def go():
        c = client_for(handler)
        try:
            with pytest.raises(TranscriptionError):
                await c.transcribe(b"a", "clip.m4a", "audio/mp4")
            assert c.status == "unreachable"
            up["v"] = True
            return await c.current_status()
        finally:
            await c.aclose()

    assert run(go()) == "ready"


def test_current_status_concurrent_calls_share_one_probe():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"ok": True, "model": "m", "loaded": True})

    async def go():
        c = client_for(handler)
        try:
            return await asyncio.gather(*[c.current_status() for _ in range(5)])
        finally:
            await c.aclose()

    assert run(go()) == ["ready"] * 5
    assert calls == ["/healthz", "/v1/models"]


def test_token_never_in_exception_text():
    def handler(request):
        raise httpx.ConnectError(f"failed with {TOKEN}", request=request)

    msg, _ = failure(handler)
    assert TOKEN not in msg
    msg, _ = failure(lambda r: err(401, "invalid_api_key", f"bad {TOKEN}"))
    assert TOKEN not in msg
    msg, _ = failure(lambda r: err(500, "internal", f"echo {TOKEN}"))
    assert TOKEN not in msg


HEALTHY = {"ok": True, "model": "m", "loaded": True}


def probe_and_reason(handler, token=TOKEN):
    async def go():
        c = TranscribeClient(URL, token, transport=httpx.MockTransport(handler))
        try:
            return await c.probe(), c.reason
        finally:
            await c.aclose()

    return run(go())


def test_the_client_ignores_proxy_settings(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.test:3128")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.test:3128")
    monkeypatch.setenv("ALL_PROXY", "socks5://proxy.test:1080")

    async def go():
        c = TranscribeClient(URL, TOKEN)
        try:
            return c._http.trust_env
        finally:
            await c.aclose()

    assert run(go()) is False


def test_a_model_that_failed_to_load_says_so():
    body = {"ok": False, "model": "m", "loaded": False, "error": "no GPU"}
    status, reason = probe_and_reason(lambda r: httpx.Response(200, json=body))
    assert (status, reason) == ("error", MODEL_FAILED)


def test_probe_reasons_for_the_other_statuses():
    def down(request):
        raise httpx.ConnectError("refused", request=request)

    assert probe_and_reason(down) == ("unreachable", f"transcribe is not running at {URL}")
    loading = {"ok": True, "model": "m", "loaded": False}
    assert probe_and_reason(lambda r: httpx.Response(200, json=loading))[0] == "loading"
    assert probe_and_reason(lambda r: httpx.Response(200, json=HEALTHY)) == ("ready", None)


@pytest.mark.parametrize("refusal", [401, 403])
def test_probe_checks_the_token_once_healthy(refusal):
    seen = []

    def handler(request):
        seen.append((request.url.path, request.headers.get("authorization")))
        if request.url.path == "/v1/models":
            return err(refusal, "invalid_api_key")
        return httpx.Response(200, json=HEALTHY)

    status, reason = probe_and_reason(handler)
    assert (status, reason) == ("error", TOKEN_REFUSED)
    assert TOKEN not in reason
    assert seen == [("/healthz", None), ("/v1/models", f"Bearer {TOKEN}")]


@pytest.mark.parametrize("models", [
    lambda r: httpx.Response(500, json={}),
    lambda r: err(503, "model_loading"),
    "raise",
])
def test_other_token_check_failures_leave_ready(models):
    def handler(request):
        if request.url.path == "/v1/models":
            if models == "raise":
                raise httpx.ReadTimeout("slow", request=request)
            return models(request)
        return httpx.Response(200, json=HEALTHY)

    assert probe_and_reason(handler) == ("ready", None)


def test_no_token_check_without_a_token():
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, json=HEALTHY)

    assert probe_and_reason(handler, token="") == ("ready", None)
    assert seen == ["/healthz"]


def test_a_refused_token_stays_error_until_it_is_accepted(monkeypatch):
    accepted = {"v": False}

    def handler(request):
        if request.url.path == "/healthz":
            return httpx.Response(200, json=HEALTHY)
        if not accepted["v"]:
            return err(401, "invalid_api_key")
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"object": "list", "data": []})
        return httpx.Response(200, json={"text": "hi"})

    async def go():
        c = client_for(handler)
        try:
            with pytest.raises(TranscriptionError):
                await c.transcribe(b"a", "clip.m4a", "audio/mp4")
            assert (c.status, c.reason) == ("error", TOKEN_REFUSED)
            # The failed clip forces a re-probe: health alone would say ready.
            assert await c.current_status() == "error"
            assert c.reason == TOKEN_REFUSED
            monkeypatch.setattr(transcribe_client, "STATUS_MAX_AGE", -1.0)
            assert await c.current_status() == "error"
            accepted["v"] = True
            assert await c.current_status() == "ready"
            assert c.reason is None
            assert await c.transcribe(b"a", "clip.m4a", "audio/mp4") == "hi"
        finally:
            await c.aclose()

    run(go())
