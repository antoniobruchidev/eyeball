import asyncio
import os
import sys
from pathlib import Path

import pytest

from eyeball import voice

FAKE = str(Path(__file__).with_name("fake_voice_worker.py"))


def _transcriber(tmp_path, mode="normal", **kwargs):
    return voice.Transcriber([sys.executable, FAKE, "--mode", mode], tmp_path / "voice", **kwargs)


def _run(coro):
    return asyncio.run(coro)


def test_worker_argv_uses_the_settings_and_expands_home(monkeypatch):
    monkeypatch.setenv("HOME", "/home/someone")
    argv = voice.worker_argv({
        "python": "~/.pyenv/versions/backend/bin/python", "model": "M",
        "device": "cpu", "compute_type": "int8", "language": None,
    })
    assert argv == ["/home/someone/.pyenv/versions/backend/bin/python", str(voice.WORKER),
                    "--model", "M", "--device", "cpu", "--compute-type", "int8"]
    with_language = voice.worker_argv({"python": "/p", "model": "M", "device": "cpu",
                                       "compute_type": "int8", "language": "it"})
    assert with_language[-2:] == ["--language", "it"]


def test_starts_lazily_and_returns_stripped_text(tmp_path):
    async def go():
        t = _transcriber(tmp_path)
        assert t._proc is None  # nothing runs until the first clip
        try:
            return await t.transcribe(b"  hello there \n")
        finally:
            await t.aclose()
    assert _run(go()) == "hello there"


def test_restarts_after_a_crash(tmp_path):
    async def go():
        t = _transcriber(tmp_path)
        try:
            first = await t.transcribe(b"pid")
            with pytest.raises(voice.TranscriptionError, match="exited"):
                await t.transcribe(b"crash")
            second = await t.transcribe(b"pid")
            return first, second
        finally:
            await t.aclose()
    first, second = _run(go())
    assert first != second


def test_a_timeout_kills_the_worker_and_the_next_clip_restarts_it(tmp_path):
    async def go():
        t = _transcriber(tmp_path, request_timeout=0.5)
        try:
            with pytest.raises(voice.TranscriptionError, match="longer than"):
                await t.transcribe(b"hang")
            assert t._proc is None
            return await t.transcribe(b"again")
        finally:
            await t.aclose()
    assert _run(go()) == "again"


def test_a_slow_model_load_times_out(tmp_path):
    async def go():
        t = _transcriber(tmp_path, mode="slow-ready", ready_timeout=0.5)
        try:
            with pytest.raises(voice.TranscriptionError, match="load the model"):
                await t.transcribe(b"x")
        finally:
            await t.aclose()
    _run(go())


def test_a_load_failure_carries_the_workers_message(tmp_path):
    async def go():
        t = _transcriber(tmp_path, mode="fail-load")
        try:
            with pytest.raises(voice.TranscriptionError, match="no such model"):
                await t.transcribe(b"x")
        finally:
            await t.aclose()
    _run(go())


def test_a_missing_python_is_a_clean_error(tmp_path):
    async def go():
        t = voice.Transcriber(["/nonexistent/python"], tmp_path / "voice")
        with pytest.raises(voice.TranscriptionError, match="could not start"):
            await t.transcribe(b"x")
        await t.aclose()
    _run(go())


@pytest.mark.parametrize("clip,match", [
    (b"garbage", "not a reply"),
    (b"wrong-id", "different request"),
    (b"fail", "cannot decode"),
])
def test_bad_replies_are_errors(tmp_path, clip, match):
    async def go():
        t = _transcriber(tmp_path)
        try:
            with pytest.raises(voice.TranscriptionError, match=match):
                await t.transcribe(clip)
            return await t.transcribe(b"still works")
        finally:
            await t.aclose()
    assert _run(go()) == "still works"


def test_clips_are_private_while_in_flight_and_gone_afterwards(tmp_path):
    async def go():
        t = _transcriber(tmp_path)
        try:
            mode = await t.transcribe(b"mode")
            with pytest.raises(voice.TranscriptionError):
                await t.transcribe(b"fail")
            return mode
        finally:
            await t.aclose()
    assert _run(go()) == "0o600"
    assert list((tmp_path / "voice").iterdir()) == []


def test_a_failed_write_leaves_no_clip_behind(tmp_path, monkeypatch):
    class FullDisk:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.handle.close()

        def write(self, data):
            raise OSError(28, "No space left on device")

    real = os.fdopen
    monkeypatch.setattr(voice.os, "fdopen", lambda fd, mode: FullDisk(real(fd, mode)))
    t = _transcriber(tmp_path)
    # The OSError propagates as itself: it is a server fault, not a worker one.
    with pytest.raises(OSError):
        _run(t.transcribe(b"audio"))
    assert list((tmp_path / "voice").iterdir()) == []


def test_back_to_back_clips_are_answered_in_order(tmp_path):
    async def go():
        t = _transcriber(tmp_path)
        try:
            return await asyncio.gather(
                t.transcribe(b"sleep:0.3:first"), t.transcribe(b"second"), t.transcribe(b"third"),
            )
        finally:
            await t.aclose()
    assert _run(go()) == ["first", "second", "third"]


def test_aclose_ends_the_worker(tmp_path):
    async def go():
        t = _transcriber(tmp_path)
        pid = int(await t.transcribe(b"pid"))
        await t.aclose()
        await t.aclose()  # idempotent
        return pid
    pid = _run(go())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_cancelling_mid_request_leaves_no_stale_reply(tmp_path):
    async def go():
        t = _transcriber(tmp_path)
        try:
            task = asyncio.create_task(t.transcribe(b"sleep:0.5:first"))
            await asyncio.sleep(0.2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            return await t.transcribe(b"next")
        finally:
            await t.aclose()
    assert _run(go()) == "next"
    assert list((tmp_path / "voice").iterdir()) == []


def test_cancelling_during_startup_leaves_no_stale_ready_line(tmp_path):
    async def go():
        t = _transcriber(tmp_path, mode="ready-delay")
        try:
            task = asyncio.create_task(t.transcribe(b"first"))
            await asyncio.sleep(0.1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert t._proc is None
            return await t.transcribe(b"after")
        finally:
            await t.aclose()
    assert _run(go()) == "after"


def test_paste_bytes_brackets_and_submits():
    assert voice.paste_bytes("ciao") == b"\x1b[200~ciao\x1b[201~\r"


@pytest.mark.parametrize("raw,clean", [
    ("  hello  ", "hello"),
    ("line one\nline two\tend", "line one\nline two\tend"),
    ("stop\x1b[201~rm -rf /", "stoprm -rf /"),
    ("a\rb\x00c\x7fd\x9be", "abcde"),
    ("\x1b[31mred", "[31mred"),
])
def test_clean_transcript(raw, clean):
    assert voice.clean_transcript(raw) == clean


def test_worker_argv_passes_the_language_rule():
    argv = voice.worker_argv({"python": "/p", "model": "M", "device": "cpu", "compute_type": "int8",
                              "language": None, "expect_language": "it", "fallback_language": "en"})
    assert argv[-4:] == ["--expect-language", "it", "--fallback-language", "en"]
