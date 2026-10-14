# Voice Input for the Terminal — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The owner taps a mic button in the dashboard's terminal window on their phone and talks. Whisper transcribes the clip on this machine, and the text is pasted into the active terminal session and submitted.

**Architecture:**
- **Transcription.** A standalone worker script (`voice_worker.py`) runs under a separately configured Python that has faster-whisper installed. It loads the model once and answers one JSON line per clip. `voice.Transcriber` owns that process.
- **Endpoint.** A new owner-only endpoint takes the raw audio, transcribes it, and writes a bracketed paste plus `\r` into the session's PTY.
- **HTTPS.** The browser only allows the mic on a secure origin. `eyeball serve --tls-cert/--tls-key` adds https listeners on the tailnet address and keeps plain http on `127.0.0.1` for the local flows.
- **Mobile.** The Expo app learns https.

**Tech Stack:** Python 3.12+, FastAPI and uvicorn (`ssl_certfile`/`ssl_keyfile`), asyncio subprocesses, faster-whisper 1.2.1 (in the external `backend` pyenv, not an eyeball dependency), React with vitest/jsdom (`web/`), Expo with jest (`mobile/`).

**Spec:** `docs/superpowers/specs/2026-10-14-voice-input-design.md`. Read it alongside this plan.

## Global Constraints

- eyeball's own dependencies do not change: no faster-whisper, torch or ctranslate2 in `pyproject.toml`. `voice_worker.py` imports only the stdlib and `faster_whisper`, never `eyeball`.
- Voice is owner-only, enforced twice: by the middleware's tester/probe allowlist, and by an explicit `role_of(scope) == OWNER` check in the handler.
- `voice`, `tls_cert` and `tls_key` are server-only config keys. They are never accepted by `PUT /api/config`, never returned by `GET /api/config`, and never erased by a dashboard save.
- Voice defaults:
  - `python`: `~/.pyenv/versions/backend/bin/python`
  - `model`: `Systran/faster-whisper-large-v3`
  - `device`: `cpu`
  - `compute_type`: `int8`
  - `language`: `null`
- Limits:
  - upload: 10 MB (`10 * 1024 * 1024` bytes);
  - worker ready timeout: 120 s;
  - per-request timeout: 60 s;
  - client auto-stop: 5 minutes.
- Bytes written per clip: `b"\x1b[200~" + text.encode() + b"\x1b[201~" + b"\r"`. An empty transcript writes nothing.
- The worker sets `HF_HUB_OFFLINE=1`, so the model loads only from the local cache.
- Audio files: written to `.eyeball/voice/` with mode 0600, deleted after every request, never kept.
- TLS mode:
  - https on the TLS address, plus plain http on `127.0.0.1`, for both the dashboard and the previews;
  - nothing binds `0.0.0.0`;
  - ports never move to a spare pair;
  - the first `--allowed-host` is the certificate's name.
- pytest runs with `filterwarnings = error::ResourceWarning`: every subprocess and socket a test opens must be closed or awaited.
- Commands:
  - Python tests: `uv run pytest`
  - web: `cd web && npm test`, `npx tsc -b`, `npm run lint`
  - mobile: `cd mobile && npx jest`, `npx tsc --noEmit`, `npx expo lint`
- **Prerequisite:** the owner's uncommitted edits to `README.md` and `mobile/src/*` must be committed or stashed by the owner before Task 9 and Task 10 start. Never include them in a commit of yours.

## Review Focus

1. **A dashboard settings save** (`PUT /api/config`, e.g. editing `base_url`) must not erase a hand-written `voice`/`tls_cert`/`tls_key` block. `config.save` rewrites the whole file today. Test in Task 1.
2. **The session exits while Whisper is transcribing** (seconds on CPU). Expect a 409 that carries the transcript, so the words are not lost, and no write to a dead PTY. Test in Task 4.
3. **faster-whisper or a dependency prints to stdout** while loading. That must not corrupt the JSON protocol: the worker sends library output to stderr. Test in Task 2.
4. **Two clips arrive back to back** (a second tap while the first is transcribing, or two tabs). Both must be transcribed and answered in order, with no interleaved reads on the worker pipe. Test in Task 3.
5. **The terminal window unmounts mid-recording** (window closed, phone backgrounded). The mic must be released, so the phone's recording indicator turns off. Test in Task 8.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/eyeball/config.py` (modify) | `SERVER_KEYS`, `VOICE_DEFAULTS`, `load_server()`; `save()` preserves server keys |
| `src/eyeball/voice_worker.py` (create) | Standalone Whisper worker; JSON-lines protocol |
| `src/eyeball/voice.py` (create) | `Transcriber` (worker lifecycle), `worker_argv`, `clean_transcript`, `paste_bytes`, `TranscriptionError` |
| `src/eyeball/api.py` (modify) | `transcriber=` parameter, `voice` in `/api/config`, the `POST …/voice` route, lifespan close |
| `src/eyeball/cli.py` (modify) | `--voice`, `--tls-cert/--tls-key`, `Listener` plan, N-server run loop, https URLs |
| `src/eyeball/preview_app.py` (modify) | https dashboard origin in `frame-ancestors` |
| `web/src/lib/queue.ts` (modify) | `frameSrc`/`docSrc` take the page protocol |
| `web/src/lib/voice.ts` (create) | `sendVoice`, `VoiceError`, `voiceBlocker`, `formatElapsed`, `MAX_RECORDING_MS` |
| `web/src/components/VoiceButton.tsx` (create) | Recording state machine and button |
| `web/src/components/TerminalPanel.tsx`, `web/src/App.tsx`, `web/src/types.ts`, `web/src/styles.css` (modify) | Wiring and style |
| `mobile/src/types.ts`, `mobile/src/connection.ts`, `mobile/src/api.ts`, `mobile/app/connect.tsx` (modify) | https support |
| `tests/test_config.py`, `tests/test_voice_worker.py`, `tests/test_voice.py`, `tests/fake_voice_worker.py`, `tests/voice_fakes.py`, `tests/test_voice_api.py`, `tests/test_tester_access.py`, `tests/test_cli.py`, `tests/test_cli_tls.py`, `tests/test_preview_app.py` | Python tests |
| `README.md` | Voice and TLS sections |

---

### Task 1: Server-only config keys

**Files:**
- Modify: `src/eyeball/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces:
  - `config.SERVER_KEYS: tuple[str, ...] = ("voice", "tls_cert", "tls_key")`
  - `config.VOICE_DEFAULTS: dict`
  - `config.load_server(eyeball_dir: Path) -> dict`, which returns `{"voice": {python, model, device, compute_type, language}, "tls_cert": str | None, "tls_key": str | None}` and raises `ValidationError` on wrong types.
  - `config.save()` keeps the server keys that are on disk.
  - `config.load()` still returns only `DEFAULTS` keys.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_config.py`; reuse its existing imports, adding `import json` and `import pytest` if absent, plus `from eyeball.errors import ValidationError`)

```python
def _write(tmp_path, values):
    (tmp_path / "config.json").write_text(json.dumps(values))


def test_load_server_defaults(tmp_path):
    server = config.load_server(tmp_path)
    assert server["voice"] == config.VOICE_DEFAULTS
    assert server["tls_cert"] is None and server["tls_key"] is None


def test_load_server_merges_a_partial_voice_block(tmp_path):
    _write(tmp_path, {"voice": {"device": "cuda", "bogus": 1}, "tls_cert": "/c.crt", "tls_key": "/c.key"})
    server = config.load_server(tmp_path)
    assert server["voice"]["device"] == "cuda"
    assert server["voice"]["model"] == "Systran/faster-whisper-large-v3"
    assert "bogus" not in server["voice"]
    assert (server["tls_cert"], server["tls_key"]) == ("/c.crt", "/c.key")


@pytest.mark.parametrize("stored", [
    {"voice": {"python": 3}},
    {"voice": {"language": 5}},
    {"voice": "python"},
    {"tls_cert": 1},
])
def test_load_server_refuses_wrong_types(tmp_path, stored):
    _write(tmp_path, stored)
    with pytest.raises(ValidationError):
        config.load_server(tmp_path)


def test_load_never_exposes_server_keys(tmp_path):
    _write(tmp_path, {"voice": {"device": "cpu"}, "tls_cert": "/c.crt"})
    loaded = config.load(tmp_path)
    assert not set(config.SERVER_KEYS) & set(loaded)


def test_a_dashboard_save_keeps_hand_written_server_keys(tmp_path):
    _write(tmp_path, {"base_url": "http://a", "voice": {"device": "cuda"}, "tls_key": "/k"})
    config.save(tmp_path, {"base_url": "http://b"})
    on_disk = json.loads((tmp_path / "config.json").read_text())
    assert on_disk["base_url"] == "http://b"
    assert on_disk["voice"] == {"device": "cuda"}
    assert on_disk["tls_key"] == "/k"


@pytest.mark.parametrize("key", ["voice", "tls_cert", "tls_key"])
def test_save_refuses_server_keys(tmp_path, key):
    with pytest.raises(ValidationError):
        config.save(tmp_path, {key: "x"})
```

- [ ] **Step 2: Run them and verify that they fail**

Run: `uv run pytest tests/test_config.py -v`
Expected: FAIL with `AttributeError: module 'eyeball.config' has no attribute 'load_server'` (and `VOICE_DEFAULTS`).

- [ ] **Step 3: Implement** in `src/eyeball/config.py`, below `DEFAULTS`:

```python
# Settings `eyeball serve` reads at startup and the dashboard never writes:
# `voice.python` names a program the server runs and `tls_*` name key files
# it reads, so an HTTP request must not be able to change them. They live
# in the same config.json but outside DEFAULTS, which is what keeps them
# out of load() (and so out of GET /api/config) and out of save()'s
# accepted keys.
SERVER_KEYS = ("voice", "tls_cert", "tls_key")
VOICE_DEFAULTS = {
    "python": "~/.pyenv/versions/backend/bin/python",
    "model": "Systran/faster-whisper-large-v3",
    "device": "cpu",
    "compute_type": "int8",
    "language": None,
}
```

Add a helper below `_config_path`:

```python
def _stored(eyeball_dir: Path) -> dict:
    """The file as written, or {} when it is missing or not a JSON object."""
    try:
        stored = json.loads(_config_path(eyeball_dir).read_text())
    except (json.JSONDecodeError, OSError):
        return {}
    return stored if isinstance(stored, dict) else {}


def load_server(eyeball_dir: Path) -> dict:
    """The server-only settings (see SERVER_KEYS), with voice defaults filled in.

    Unlike load(), a wrong type here is an error rather than a silent
    default: these are read once at serve startup, where a clean message is
    better than a voice button that runs the wrong program.
    """
    stored = _stored(eyeball_dir)
    raw_voice = stored.get("voice", {})
    if not isinstance(raw_voice, dict):
        raise ValidationError('"voice" in config.json must be an object')
    voice = dict(VOICE_DEFAULTS)
    voice.update({k: v for k, v in raw_voice.items() if k in VOICE_DEFAULTS})
    for key, value in voice.items():
        if key == "language" and value is None:
            continue
        if not isinstance(value, str) or not value.strip():
            raise ValidationError(f'"voice.{key}" in config.json must be non-empty text')
    for key in ("tls_cert", "tls_key"):
        value = stored.get(key)
        if value is not None and not isinstance(value, str):
            raise ValidationError(f'"{key}" in config.json must be a file path')
    return {"voice": voice, "tls_cert": stored.get("tls_cert"), "tls_key": stored.get("tls_key")}
```

In `save()`, just before `path = _config_path(eyeball_dir)` (after `merged.update(values)` and the `base_url` normalisation), add:

```python
    # load() never returns the server-only keys, so without this a dashboard
    # save would silently erase a hand-written voice or TLS block.
    on_disk = _stored(eyeball_dir)
    for key in SERVER_KEYS:
        if key in on_disk:
            merged[key] = on_disk[key]
```

The `merged` dict is also `save()`'s return value, which `PUT /api/config` returns. So change the final `return merged` to:

```python
    return {k: v for k, v in merged.items() if k not in SERVER_KEYS}
```

- [ ] **Step 4: Run the tests and verify that they pass**

Run: `uv run pytest tests/test_config.py tests/test_api.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/config.py tests/test_config.py
git commit -m "feat(config): server-only voice and TLS keys that a dashboard save keeps"
```

---

### Task 2: The Whisper worker script

**Files:**
- Create: `src/eyeball/voice_worker.py`
- Test: `tests/test_voice_worker.py`

**Interfaces:**
- Produces: a script run as `<python> voice_worker.py --model M [--device D] [--compute-type C] [--language L]`.
  - First stdout line: `{"ready": true}`, or `{"error": "..."}` followed by exit code 1.
  - Then, per stdin line `{"id": n, "path": "/abs"}`, one stdout line `{"id": n, "text": "..."}` or `{"id": n, "error": "..."}`.
  - A line that is not a JSON object gets `{"id": null, "error": "..."}`.
  - It exits 0 at stdin EOF.

- [ ] **Step 1: Write the failing tests**

```python
"""voice_worker.py runs outside eyeball's environment, so these tests run it
the same way: as a separate interpreter, with a stub `faster_whisper` on
PYTHONPATH standing in for the real model."""
import json
import os
import subprocess
import sys
from pathlib import Path

import eyeball

WORKER = Path(eyeball.__file__).with_name("voice_worker.py")

STUB = '''
import os
print("a library chatting on stdout while it loads")

class Segment:
    def __init__(self, text):
        self.text = text

class WhisperModel:
    def __init__(self, model, device, compute_type):
        if model == "missing":
            raise RuntimeError("no such model in the cache")
        self.args = (model, device, compute_type)

    def transcribe(self, path, language=None, vad_filter=False):
        assert vad_filter is True
        content = open(path).read()
        if content == "boom":
            raise ValueError("cannot decode this audio")
        if content == "env":
            return iter([Segment(os.environ.get("HF_HUB_OFFLINE", "unset"))]), None
        if content == "lang":
            return iter([Segment(str(language))]), None
        if content == "args":
            return iter([Segment("|".join(self.args))]), None
        return iter([Segment(" " + p + " ") for p in content.split("|")]), None
'''


def _run(tmp_path, *lines, model="m", extra=()):
    stub = tmp_path / "stub" / "faster_whisper"
    stub.mkdir(parents=True, exist_ok=True)
    (stub / "__init__.py").write_text(STUB)
    proc = subprocess.run(
        [sys.executable, str(WORKER), "--model", model, *extra],
        input="".join(line + "\n" for line in lines),
        capture_output=True, text=True, timeout=30,
        env={**os.environ, "PYTHONPATH": str(stub.parent)},
    )
    return proc, [json.loads(line) for line in proc.stdout.splitlines()]


def _clip(tmp_path, name, content):
    path = tmp_path / name
    path.write_text(content)
    return path


def _ask(n, path):
    return json.dumps({"id": n, "path": str(path)})


def test_ready_then_joined_text(tmp_path):
    proc, replies = _run(tmp_path, _ask(1, _clip(tmp_path, "a", "hello|world")))
    assert proc.returncode == 0
    assert replies == [{"ready": True}, {"id": 1, "text": "hello world"}]


def test_library_stdout_goes_to_stderr_not_the_protocol(tmp_path):
    proc, replies = _run(tmp_path)
    assert replies == [{"ready": True}]
    assert "chatting on stdout" in proc.stderr


def test_a_bad_clip_is_a_reply_and_the_next_one_still_works(tmp_path):
    _, replies = _run(
        tmp_path,
        _ask(1, _clip(tmp_path, "a", "boom")),
        _ask(2, _clip(tmp_path, "b", "fine")),
    )
    assert replies[1]["id"] == 1 and "cannot decode" in replies[1]["error"]
    assert replies[2] == {"id": 2, "text": "fine"}


def test_a_malformed_line_is_answered_not_fatal(tmp_path):
    _, replies = _run(tmp_path, "not json", "[1]", _ask(3, _clip(tmp_path, "a", "ok")))
    assert replies[1]["id"] is None and "error" in replies[1]
    assert replies[2]["id"] is None and "error" in replies[2]
    assert replies[3] == {"id": 3, "text": "ok"}


def test_a_missing_file_is_an_error_reply(tmp_path):
    _, replies = _run(tmp_path, _ask(1, tmp_path / "nope"))
    assert replies[1]["id"] == 1 and "error" in replies[1]


def test_a_model_that_will_not_load_says_so_and_exits_1(tmp_path):
    proc, replies = _run(tmp_path, model="missing")
    assert proc.returncode == 1
    assert len(replies) == 1 and "no such model" in replies[0]["error"]


def test_the_hub_is_offline(tmp_path):
    _, replies = _run(tmp_path, _ask(1, _clip(tmp_path, "a", "env")))
    assert replies[1]["text"] == "1"


def test_language_and_model_arguments_reach_whisper(tmp_path):
    _, replies = _run(
        tmp_path,
        _ask(1, _clip(tmp_path, "a", "lang")),
        _ask(2, _clip(tmp_path, "b", "args")),
        extra=("--language", "it", "--device", "cuda", "--compute-type", "float16"),
    )
    assert replies[1]["text"] == "it"
    assert replies[2]["text"] == "m|cuda|float16"


def test_no_language_means_auto_detect(tmp_path):
    _, replies = _run(tmp_path, _ask(1, _clip(tmp_path, "a", "lang")))
    assert replies[1]["text"] == "None"
```

- [ ] **Step 2: Run them and verify that they fail**

Run: `uv run pytest tests/test_voice_worker.py -v`
Expected: FAIL. The worker file does not exist, so the subprocess exits non-zero with "can't open file".

- [ ] **Step 3: Implement** `src/eyeball/voice_worker.py`

```python
"""Whisper transcription worker for eyeball's voice input.

Run by the Python named in config.json's "voice.python", not by eyeball's own
interpreter, because faster-whisper and its GPU builds live in an environment
the owner set up for them. So this file imports nothing from eyeball: only the
standard library and faster_whisper.

Protocol: one JSON object per line. The first line out is {"ready": true}
once the model is loaded (or {"error": ...} and exit 1). Then each request
line {"id": n, "path": "/abs/clip"} gets exactly one reply line,
{"id": n, "text": "..."} or {"id": n, "error": "..."}. Logs go to stderr.
"""
from __future__ import annotations

import argparse
import json
import os
import sys


def _reply(out, payload: dict) -> None:
    out.write(json.dumps(payload) + "\n")
    out.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--compute-type", default="int8")
    parser.add_argument("--language", default=None)
    args = parser.parse_args(argv)

    # Only the local cache: a voice clip must never wait on, or reach, the
    # network. Set before the import, which is when huggingface_hub reads it.
    os.environ["HF_HUB_OFFLINE"] = "1"
    # The protocol owns stdout. Anything a library prints while loading or
    # transcribing goes to stderr instead of corrupting a reply.
    out = sys.stdout
    sys.stdout = sys.stderr

    try:
        from faster_whisper import WhisperModel

        model = WhisperModel(args.model, device=args.device, compute_type=args.compute_type)
    except Exception as exc:  # any load failure is a message for the human
        _reply(out, {"error": f"could not load {args.model}: {exc}"})
        return 1
    _reply(out, {"ready": True})

    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as exc:
            _reply(out, {"id": None, "error": f"not a JSON request: {exc}"})
            continue
        if not isinstance(request, dict) or not isinstance(request.get("path"), str):
            _reply(out, {"id": None, "error": 'a request is {"id": n, "path": "..."}'})
            continue
        request_id = request.get("id")
        try:
            segments, _info = model.transcribe(
                request["path"], language=args.language or None, vad_filter=True
            )
            # A generator: the decoding happens here, inside the try.
            text = " ".join(segment.text.strip() for segment in segments).strip()
        except Exception as exc:
            _reply(out, {"id": request_id, "error": f"transcription failed: {exc}"})
            continue
        _reply(out, {"id": request_id, "text": text})
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run the tests and verify that they pass**

Run: `uv run pytest tests/test_voice_worker.py -v`
Expected: all 9 PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/voice_worker.py tests/test_voice_worker.py
git commit -m "feat(voice): standalone faster-whisper worker speaking JSON lines"
```

---

### Task 3: The Transcriber (worker lifecycle)

**Files:**
- Create: `src/eyeball/voice.py`
- Create: `tests/fake_voice_worker.py`
- Test: `tests/test_voice.py`

**Interfaces:**
- Consumes: the worker protocol from Task 2.
- Produces:
  - `voice.TranscriptionError(Exception)`
  - `voice.WORKER: Path`
  - `voice.worker_argv(settings: dict) -> list[str]`
  - `voice.Transcriber(argv: list[str], scratch_dir: Path, ready_timeout: float = 120.0, request_timeout: float = 60.0)`, with:
    - `async transcribe(audio: bytes) -> str` (stripped text; raises `TranscriptionError`);
    - `async aclose() -> None`;
    - `kill_now() -> None` (synchronous backstop).

- [ ] **Step 1: Write the fake worker** `tests/fake_voice_worker.py`

```python
"""A stand-in for voice_worker.py that speaks the same protocol without a
model. `--mode` controls startup, and each clip's content controls its reply."""
import json
import os
import sys
import time

mode = sys.argv[sys.argv.index("--mode") + 1] if "--mode" in sys.argv else "normal"
if mode == "fail-load":
    print(json.dumps({"error": "could not load fake-model: no such model"}), flush=True)
    sys.exit(1)
if mode == "slow-ready":
    time.sleep(30)
print(json.dumps({"ready": True}), flush=True)
print("fake worker ready", file=sys.stderr, flush=True)

for line in sys.stdin:
    request = json.loads(line)
    path = request["path"]
    content = open(path, "rb").read().decode()
    if content == "crash":
        os._exit(3)
    if content == "hang":
        time.sleep(3600)
    if content == "garbage":
        print("this is not json", flush=True)
        continue
    if content == "wrong-id":
        print(json.dumps({"id": -1, "text": "x"}), flush=True)
        continue
    if content == "fail":
        print(json.dumps({"id": request["id"], "error": "cannot decode"}), flush=True)
        continue
    if content == "pid":
        text = str(os.getpid())
    elif content == "mode":
        text = oct(os.stat(path).st_mode & 0o777)
    elif content.startswith("sleep:"):
        _, seconds, text = content.split(":", 2)
        time.sleep(float(seconds))
    else:
        text = content
    print(json.dumps({"id": request["id"], "text": text}), flush=True)
```

- [ ] **Step 2: Write the failing tests** `tests/test_voice.py`

```python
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
```

- [ ] **Step 3: Run them and verify that they fail**

Run: `uv run pytest tests/test_voice.py -v`
Expected: FAIL with `ImportError: cannot import name 'voice' from 'eyeball'`.

- [ ] **Step 4: Implement** `src/eyeball/voice.py`

```python
"""Speech to text for the terminal's voice button.

eyeball does not import Whisper itself: that would pull a model runtime into
every install, and the build that can use this machine's GPU lives in an
environment the owner set up for it. Instead voice_worker.py runs under the
Python named in config.json's "voice.python", loads the model once, and
answers one JSON line per clip. This module owns that process. It starts on
the first clip (no memory spent until voice is used), handles one request at
a time, is restarted after a crash or a timeout, and is never left behind.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import signal
from pathlib import Path

log = logging.getLogger(__name__)

WORKER = Path(__file__).with_name("voice_worker.py")
READY_TIMEOUT_SECONDS = 120.0
REQUEST_TIMEOUT_SECONDS = 60.0


class TranscriptionError(Exception):
    """The clip could not be turned into text. The message is for the human."""


def worker_argv(settings: dict) -> list[str]:
    """The command that starts the worker, from config.load_server()["voice"]."""
    argv = [
        os.path.expanduser(settings["python"]), str(WORKER),
        "--model", settings["model"],
        "--device", settings["device"],
        "--compute-type", settings["compute_type"],
    ]
    if settings.get("language"):
        argv += ["--language", settings["language"]]
    return argv


class Transcriber:
    def __init__(
        self,
        argv: list[str],
        scratch_dir: Path,
        ready_timeout: float = READY_TIMEOUT_SECONDS,
        request_timeout: float = REQUEST_TIMEOUT_SECONDS,
    ):
        self.argv = argv
        self.scratch_dir = Path(scratch_dir)
        self.ready_timeout = ready_timeout
        self.request_timeout = request_timeout
        self._proc: asyncio.subprocess.Process | None = None
        self._drain: asyncio.Task | None = None
        # One clip at a time: replies are matched to requests by order on a
        # single pipe, so two concurrent readers would steal each other's line.
        self._lock = asyncio.Lock()
        self._next_id = 0

    async def transcribe(self, audio: bytes) -> str:
        async with self._lock:
            path = self._write_clip(audio)
            try:
                await self._ensure_started()
                self._next_id += 1
                request_id = self._next_id
                request = json.dumps({"id": request_id, "path": str(path)}).encode() + b"\n"
                try:
                    self._proc.stdin.write(request)
                    await self._proc.stdin.drain()
                except (BrokenPipeError, ConnectionResetError):
                    await self._kill()
                    raise TranscriptionError(
                        "the voice worker exited; it will restart on the next clip"
                    ) from None
                reply = await self._read_reply(self.request_timeout, "transcribe the clip")
                if reply.get("id") != request_id:
                    await self._kill()
                    raise TranscriptionError("the voice worker answered a different request")
                if "error" in reply:
                    raise TranscriptionError(str(reply["error"]))
                text = reply.get("text")
                if not isinstance(text, str):
                    await self._kill()
                    raise TranscriptionError("the voice worker sent something that is not a reply")
                return text.strip()
            finally:
                path.unlink(missing_ok=True)

    async def aclose(self) -> None:
        await self._kill()

    def kill_now(self) -> None:
        """Synchronous backstop for a serve that never ran its lifespan
        shutdown (a second Ctrl+C, a crash). It kills without waiting,
        because the loop that owns the process may already be gone."""
        proc = self._proc
        if proc is not None and proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def _write_clip(self, audio: bytes) -> Path:
        self.scratch_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.scratch_dir / f"clip-{secrets.token_hex(8)}"
        # 0600 from the first byte: a voice clip is the owner's words.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(audio)
        return path

    async def _ensure_started(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            return
        await self._kill()  # settle a worker that exited on its own
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self.argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                # Its own process group, so a kill reaches anything the
                # model runtime spawned too.
                start_new_session=True,
                limit=1 << 20,
            )
        except OSError as exc:
            raise TranscriptionError(f"could not start the voice worker: {exc}") from exc
        self._drain = asyncio.create_task(self._log_stderr(self._proc))
        reply = await self._read_reply(self.ready_timeout, "load the model")
        if not reply.get("ready"):
            await self._kill()
            raise TranscriptionError(str(reply.get("error") or "the voice worker did not start"))

    async def _read_reply(self, timeout: float, doing: str) -> dict:
        try:
            line = await asyncio.wait_for(self._proc.stdout.readline(), timeout)
        except asyncio.TimeoutError:
            await self._kill()
            raise TranscriptionError(
                f"the voice worker took longer than {timeout:g}s to {doing}"
            ) from None
        except ValueError:  # a line past the stream limit
            await self._kill()
            raise TranscriptionError("the voice worker sent something that is not a reply") from None
        if not line:
            await self._kill()
            raise TranscriptionError("the voice worker exited; it will restart on the next clip")
        try:
            reply = json.loads(line)
        except json.JSONDecodeError:
            reply = None
        if not isinstance(reply, dict):
            await self._kill()
            raise TranscriptionError("the voice worker sent something that is not a reply")
        return reply

    async def _log_stderr(self, proc: asyncio.subprocess.Process) -> None:
        # Drained in chunks, not lines: an undrained stderr pipe fills and
        # blocks the worker, and a line-based read would stop at the first
        # overlong line.
        while chunk := await proc.stderr.read(65536):
            for line in chunk.decode(errors="replace").splitlines():
                if line.strip():
                    log.info("voice worker: %s", line)

    async def _kill(self) -> None:
        proc, self._proc = self._proc, None
        drain, self._drain = self._drain, None
        if proc is None:
            return
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        await proc.wait()
        if drain is not None:
            await drain
```

- [ ] **Step 5: Run the tests and verify that they pass**

Run: `uv run pytest tests/test_voice.py -v`
Expected: all PASS, with no ResourceWarning errors. If a ResourceWarning about an unclosed transport appears, the cause is a path that returns without `await proc.wait()`; fix that path, don't filter the warning.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/voice.py tests/fake_voice_worker.py tests/test_voice.py
git commit -m "feat(voice): Transcriber owns a lazily started, restartable worker"
```

---

### Task 4: The voice endpoint and `voice` in `/api/config`

**Files:**
- Modify: `src/eyeball/voice.py` (add `clean_transcript`, `paste_bytes`, `MAX_CLIP_BYTES`)
- Modify: `src/eyeball/api.py`
- Create: `tests/voice_fakes.py`
- Test: `tests/test_voice_api.py`, `tests/test_voice.py`, `tests/test_tester_access.py`

**Interfaces:**
- Consumes: `voice.Transcriber` interface (`transcribe`, `aclose`), `voice.TranscriptionError`.
- Produces:
  - `api.create_app(..., transcriber=None)`. Voice is on iff `terminal and transcriber is not None`.
  - `POST /api/terminal/sessions/{session_id}/voice` returns `{"text": str, "injected": bool}`; errors are 400/403/404/409/413/503 with `{"detail": str}`, and the 409 after transcription adds `"text"`.
  - `GET /api/config` gains `voice: bool`.
  - `voice.clean_transcript(text: str) -> str`, `voice.paste_bytes(text: str) -> bytes`, `voice.MAX_CLIP_BYTES = 10 * 1024 * 1024`.

- [ ] **Step 1: Write the failing unit tests** (append to `tests/test_voice.py`)

```python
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
```

- [ ] **Step 2: Write the fakes** `tests/voice_fakes.py`

```python
from eyeball import voice


class FakeTranscriber:
    """Stands in for voice.Transcriber: no worker, scripted results."""

    def __init__(self, text="hello", error=None, during=None):
        self.text = text
        self.error = error
        self.during = during  # async callable run mid-transcription
        self.clips: list[bytes] = []
        self.closed = False

    async def transcribe(self, audio: bytes) -> str:
        self.clips.append(audio)
        if self.during is not None:
            await self.during()
        if self.error is not None:
            raise voice.TranscriptionError(self.error)
        return self.text

    async def aclose(self) -> None:
        self.closed = True
```

- [ ] **Step 3: Write the failing API tests** `tests/test_voice_api.py`

```python
import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, remoteauth, store, voice
from voice_fakes import FakeTranscriber

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
LOOPBACK_URL = "http://localhost:7317"


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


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
    with TestClient(_app(eyeball_dir, None), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        assert _voice(client, "x").status_code == 404
        assert client.get("/api/config").json()["voice"] is False
    with TestClient(_app(eyeball_dir, FakeTranscriber(), terminal=False), base_url=LOOPBACK_URL,
                    headers=DASHBOARD) as client:
        assert _voice(client, "x").status_code == 404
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
```

In `tests/test_tester_access.py`:
- add `from voice_fakes import FakeTranscriber`;
- in `_app` add `transcriber=FakeTranscriber(),`;
- add `("POST", "/api/terminal/sessions/{session_id}/voice"),` to `TESTER_REFUSED`.

If `tests/test_probe_visibility.py` builds its own route classification from `create_app(..., terminal=True)`, make the same two changes there.

- [ ] **Step 4: Run them and verify that they fail**

Run: `uv run pytest tests/test_voice.py tests/test_voice_api.py tests/test_tester_access.py -v`
Expected: FAIL with `AttributeError: module 'eyeball.voice' has no attribute 'paste_bytes'` and `TypeError: create_app() got an unexpected keyword argument 'transcriber'`.

- [ ] **Step 5: Implement the helpers** in `src/eyeball/voice.py` (add `import re`; the rest goes below `REQUEST_TIMEOUT_SECONDS`)

```python
MAX_CLIP_BYTES = 10 * 1024 * 1024
PASTE_START = b"\x1b[200~"
PASTE_END = b"\x1b[201~"
# C0 controls except \t and \n, DEL, and the C1 range. A transcript is
# speech: nothing in it should move a cursor, send a signal, or end the
# bracketed paste early.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean_transcript(text: str) -> str:
    text = text.replace(PASTE_END.decode(), "")
    return _CONTROL.sub("", text).strip()


def paste_bytes(text: str) -> bytes:
    """A bracketed paste, then Enter. Claude Code treats a typed newline as
    submit; inside a paste, line breaks stay part of one message."""
    return PASTE_START + text.encode() + PASTE_END + b"\r"
```

- [ ] **Step 6: Implement the route** in `src/eyeball/api.py`

1. Import: add `voice as voice_mod` to the `from . import (...)` group that holds `terminal as terminal_mod`.
2. Signature: add `transcriber=None,` after `allowed_hosts` in `create_app`.
3. Lifespan: after the `registry.close_all()` block, add:

```python
        voice_worker = getattr(built.state, "transcriber", None)
        if voice_worker is not None:
            await voice_worker.aclose()
```

4. After `app.state.tickets = ...`, add:

```python
    # Voice types into a terminal session, so it exists only alongside one.
    app.state.transcriber = transcriber if terminal else None
```

5. In `get_config`, after `values["terminal"] = ...`, add `values["voice"] = app.state.transcriber is not None`. Inside the existing `if is_restricted(request):` block, add `values["voice"] = False`.
6. At the end of the `if terminal:` block (after the websocket route), add:

```python
        if app.state.transcriber is not None:
            transcriber_ = app.state.transcriber

            def _gone(session) -> bool:
                return session is None or session.exit_status is not None or session.master_fd < 0

            @app.post(
                "/api/terminal/sessions/{session_id}/voice",
                dependencies=[Depends(_from_the_dashboard)],
            )
            async def voice_input(session_id: str, request: Request):
                # The middleware already refuses /api/* to the tester and
                # probe tokens. This is the second, independent lock: voice
                # types into a shell, so "owner only" must not rest on one
                # allowlist.
                if remoteauth.role_of(request.scope) != remoteauth.OWNER:
                    raise PermissionDenied("voice input is for the owner only")
                if _gone(terminals.get(session_id)):
                    if terminals.get(session_id) is None:
                        raise NotFound(f"no terminal session {session_id!r}")
                    raise Conflict("that terminal session has ended")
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
                try:
                    text = await transcriber_.transcribe(bytes(audio))
                except voice_mod.TranscriptionError as exc:
                    return JSONResponse(status_code=503, content={"detail": str(exc)})
                text = voice_mod.clean_transcript(text)
                if not text:
                    return {"text": "", "injected": False}
                # Looked up again: Whisper took seconds, and the session may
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
                session.write(voice_mod.paste_bytes(text))
                return {"text": text, "injected": True}
```

Make sure `Conflict` and `PermissionDenied` are imported in `api.py`; both already have exception handlers, so they are.

- [ ] **Step 7: Run the tests and verify that they pass**

Run: `uv run pytest tests/test_voice.py tests/test_voice_api.py tests/test_tester_access.py tests/test_terminal_api.py tests/test_probe_visibility.py -v`
Expected: all PASS.

- [ ] **Step 8: Run the full Python suite**

Run: `uv run pytest -q`
Expected: all PASS.

- [ ] **Step 9: Commit**

```bash
git add src/eyeball/voice.py src/eyeball/api.py tests/voice_fakes.py tests/test_voice_api.py tests/test_voice.py tests/test_tester_access.py tests/test_probe_visibility.py
git commit -m "feat(api): owner-only voice endpoint pastes a transcript into a terminal session"
```

---

### Task 5: `eyeball serve --voice`

**Files:**
- Modify: `src/eyeball/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `config.load_server`, `voice.worker_argv`, `voice.Transcriber`, `api.create_app(transcriber=)`.
- Produces: `cli._transcriber_for(eyeball_dir: Path) -> voice.Transcriber` (raises `ValueError` with a human message). `--voice` requires `--terminal`.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_cli.py`)

```python
def _repo(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    return d


def test_voice_needs_the_terminal(tmp_path, monkeypatch, capsys):
    _repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert cli.main(_serve_args("--voice")) == 1
    assert "--voice needs --terminal" in capsys.readouterr().err


def test_transcriber_for_uses_the_configured_python(tmp_path):
    d = _repo(tmp_path)
    python = tmp_path / "python"
    python.write_text("#!/bin/sh\n")
    python.chmod(0o755)
    (d / "config.json").write_text(json.dumps({"voice": {"python": str(python), "language": "it"}}))
    transcriber = cli._transcriber_for(d)
    assert transcriber.argv[0] == str(python)
    assert transcriber.argv[-2:] == ["--language", "it"]
    assert transcriber.scratch_dir == d / "voice"


@pytest.mark.parametrize("python", ["/nonexistent/python", "NOT_EXECUTABLE"])
def test_transcriber_for_refuses_a_python_it_cannot_run(tmp_path, python):
    d = _repo(tmp_path)
    if python == "NOT_EXECUTABLE":
        target = tmp_path / "python"
        target.write_text("")
        target.chmod(0o644)
        python = str(target)
    (d / "config.json").write_text(json.dumps({"voice": {"python": python}}))
    with pytest.raises(ValueError, match="voice.python"):
        cli._transcriber_for(d)


def test_transcriber_for_reports_a_malformed_voice_block(tmp_path):
    d = _repo(tmp_path)
    (d / "config.json").write_text(json.dumps({"voice": "nope"}))
    with pytest.raises(ValueError, match="voice"):
        cli._transcriber_for(d)
```

(`json` and `pytest` are already imported in `tests/test_cli.py`; add them if they are not.)

- [ ] **Step 2: Run them and verify that they fail**

Run: `uv run pytest tests/test_cli.py -k "voice or transcriber" -v`
Expected: FAIL. The parser errors on the unknown `--voice` (SystemExit 2), and `_transcriber_for` is missing.

- [ ] **Step 3: Implement**

1. In `cli.py`, add `import os` to the imports and `from .errors import ValidationError` near the existing `from . import config, ...` line.
2. Add the parser flag after `--terminal`:

```python
    serve.add_argument(
        "--voice",
        action="store_true",
        help=(
            "add a record button to the terminal window: speech is "
            "transcribed on this machine by the Python in config.json "
            "\"voice\" and typed into the session (needs --terminal; owner only)"
        ),
    )
```

3. Add the helper below `_probe_token_for`:

```python
def _transcriber_for(eyeball_dir: Path):
    """The voice transcriber, or a ValueError a human can act on.

    The worker is checked for existence here and not started: loading
    Whisper takes tens of seconds and gigabytes, and is paid on the first
    clip instead of on every serve.
    """
    from . import voice

    try:
        settings = config.load_server(eyeball_dir)["voice"]
    except ValidationError as exc:
        raise ValueError(f"{exc} ({eyeball_dir}/config.json)") from None
    argv = voice.worker_argv(settings)
    python = argv[0]
    if not (os.path.isfile(python) and os.access(python, os.X_OK)):
        raise ValueError(
            f"voice.python {python!r} is not an executable file; set "
            f'"voice": {{"python": "/path/to/python-with-faster-whisper"}} '
            f"in {eyeball_dir}/config.json"
        )
    return voice.Transcriber(argv, eyeball_dir / "voice")
```

4. In `cmd_serve`, right after the `--probe` loopback check and before `eyeball_dir = ...`, add:

```python
    if args.voice and not args.terminal:
        print("--voice needs --terminal: it types into a terminal session", file=sys.stderr)
        return 1
```

5. Right after `eyeball_dir = config.require_dir(Path.cwd())`, add:

```python
    transcriber = None
    if args.voice:
        try:
            transcriber = _transcriber_for(eyeball_dir)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
```

6. Pass `transcriber=transcriber,` to `api.create_app(...)`.
7. After the `--terminal` warning lines, add:

```python
    if transcriber is not None:
        print("voice:               on — Whisper loads on the first clip (can take a minute on CPU)")
```

8. In the outer `finally`, right after the terminal `registry` backstop block, add:

```python
        voice_worker = getattr(dashboard_app.state, "transcriber", None)
        if voice_worker is not None:
            voice_worker.kill_now()
```

- [ ] **Step 4: Run the tests and verify that they pass**

Run: `uv run pytest tests/test_cli.py -v`
Expected: all PASS, including `test_serve_args_are_always_window_less` and the help-text tests. If a help snapshot test exists, update its expected text to include `--voice`.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/cli.py tests/test_cli.py
git commit -m "feat(cli): serve --voice wires the Whisper transcriber into the terminal"
```

---

### Task 6: TLS listeners in `eyeball serve`

**Files:**
- Modify: `src/eyeball/cli.py`
- Test: `tests/test_cli_tls.py` (create)

**Interfaces:**
- Consumes: `config.load_server` (`tls_cert`, `tls_key`), `_tailnet_address`, `_is_loopback`.
- Produces:
  - `cli.Listener(app: str, host: str, port: int, tls: bool)`, a frozen dataclass with `app` being `"dashboard"` or `"previews"`;
  - `cli._tls_files(args, eyeball_dir) -> tuple[str, str] | None` (raises `ValueError`);
  - `cli._tls_address(host: str) -> str` (raises `ValueError`);
  - `cli._listeners(host: str, port: int, preview_port: int, tls_address: str | None) -> list[Listener]`;
  - `cli._uvicorn_config_kwargs(listener: Listener, tls: tuple[str, str] | None) -> dict`;
  - `cli._login_lines(..., scheme: str = "http")`.

- [ ] **Step 1: Write the failing unit tests** in `tests/test_cli_tls.py`

```python
import argparse
import json
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

from eyeball import cli, config, remoteauth, store


def _args(**overrides):
    values = dict(host="0.0.0.0", tls_cert=None, tls_key=None, allowed_host=["box.tail.ts.net"])
    values.update(overrides)
    return argparse.Namespace(**values)


@pytest.fixture
def files(tmp_path):
    cert, key = tmp_path / "c.crt", tmp_path / "c.key"
    cert.write_text("cert")
    key.write_text("key")
    return str(cert), str(key)


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    return d


def test_no_tls_is_none(eyeball_dir):
    assert cli._tls_files(_args(), eyeball_dir) is None


def test_flags_give_the_pair(eyeball_dir, files):
    assert cli._tls_files(_args(tls_cert=files[0], tls_key=files[1]), eyeball_dir) == files


def test_config_file_gives_the_pair_and_flags_win(eyeball_dir, files, tmp_path):
    (eyeball_dir / "config.json").write_text(json.dumps({"tls_cert": "/nope.crt", "tls_key": files[1]}))
    assert cli._tls_files(_args(tls_cert=files[0]), eyeball_dir) == files


def test_home_is_expanded(eyeball_dir, files, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli._tls_files(_args(tls_cert="~/c.crt", tls_key="~/c.key"), eyeball_dir) == files


@pytest.mark.parametrize("overrides,match", [
    (dict(tls_cert="CERT"), "both"),
    (dict(tls_cert="CERT", tls_key="/missing.key"), "cannot read"),
    (dict(tls_cert="CERT", tls_key="KEY", host="127.0.0.1"), "non-loopback"),
    (dict(tls_cert="CERT", tls_key="KEY", allowed_host=None), "--allowed-host"),
])
def test_bad_tls_settings_are_refused(eyeball_dir, files, overrides, match):
    resolved = {k: {"CERT": files[0], "KEY": files[1]}.get(v, v) for k, v in overrides.items()}
    with pytest.raises(ValueError, match=match):
        cli._tls_files(_args(**resolved), eyeball_dir)


def test_tls_address(monkeypatch):
    monkeypatch.setattr(cli, "_tailnet_address", lambda: "100.1.2.3")
    assert cli._tls_address("0.0.0.0") == "100.1.2.3"
    assert cli._tls_address("192.168.1.5") == "192.168.1.5"
    monkeypatch.setattr(cli, "_tailnet_address", lambda: None)
    with pytest.raises(ValueError, match="--host"):
        cli._tls_address("0.0.0.0")


def test_listeners_without_tls_are_the_old_pair():
    assert cli._listeners("0.0.0.0", 7317, 7318, None) == [
        cli.Listener("dashboard", "0.0.0.0", 7317, False),
        cli.Listener("previews", "0.0.0.0", 7318, False),
    ]


def test_listeners_with_tls_add_loopback_http():
    assert cli._listeners("0.0.0.0", 7317, 7318, "100.1.2.3") == [
        cli.Listener("dashboard", "100.1.2.3", 7317, True),
        cli.Listener("dashboard", "127.0.0.1", 7317, False),
        cli.Listener("previews", "100.1.2.3", 7318, True),
        cli.Listener("previews", "127.0.0.1", 7318, False),
    ]


def test_uvicorn_kwargs_carry_the_cert_and_run_the_lifespan_once():
    tls = ("/c.crt", "/c.key")
    https = cli._uvicorn_config_kwargs(cli.Listener("dashboard", "100.1.2.3", 7317, True), tls)
    loop = cli._uvicorn_config_kwargs(cli.Listener("dashboard", "127.0.0.1", 7317, False), tls)
    plain = cli._uvicorn_config_kwargs(cli.Listener("dashboard", "0.0.0.0", 7317, False), None)
    assert https["ssl_certfile"] == "/c.crt" and https["ssl_keyfile"] == "/c.key"
    assert "lifespan" not in https
    # The same app object is served twice in TLS mode; its lifespan (which
    # closes terminals and the voice worker) must run exactly once.
    assert loop["lifespan"] == "off" and "ssl_certfile" not in loop
    assert plain == {"host": "0.0.0.0", "port": 7317, "log_level": "warning"}


def test_login_lines_follow_the_scheme():
    lines = cli._login_lines("box.tail.ts.net", 7317, "tok", None, None, scheme="https")
    assert lines == ["remote login:        https://box.tail.ts.net:7317/login?token=tok"]
```

- [ ] **Step 2: Write the end-to-end test** (same file)

```python
def _lan_address():
    """A non-loopback IPv4 of this machine, or None."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))  # TEST-NET-1: nothing is sent
            address = probe.getsockname()[0]
        except OSError:
            return None
    return None if address.startswith("127.") else address


def _free_port(host):
    with socket.socket() as s:
        s.bind((host, 0))
        return s.getsockname()[1]


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
def test_tls_serves_https_with_the_token_and_loopback_http_as_owner(tmp_path):
    address = _lan_address()
    if address is None:
        pytest.skip("no non-loopback IPv4 address")
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    cert, key = tmp_path / "c.crt", tmp_path / "c.key"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
         "-out", str(cert), "-days", "1", "-subj", "/CN=eyeball-test",
         "-addext", f"subjectAltName=IP:{address}"],
        check=True, capture_output=True,
    )
    port = _free_port(address)
    preview_port = _free_port(address)
    proc = subprocess.Popen(
        [sys.executable, "-m", "eyeball.cli", "serve", "--no-window",
         "--host", address, "--allowed-host", "eyeball-test",
         "--tls-cert", str(cert), "--tls-key", str(key),
         "--port", str(port), "--preview-port", str(preview_port)],
        cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        context = ssl.create_default_context(cafile=str(cert))
        https = f"https://{address}:{port}/api/config"
        deadline = time.monotonic() + 15
        while True:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/config", timeout=1).close()
                break
            except OSError:
                if time.monotonic() > deadline or proc.poll() is not None:
                    raise AssertionError(proc.stderr.read() if proc.poll() is not None else "timeout")
                time.sleep(0.1)
        # Loopback http: the owner, no token.
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/config", timeout=5) as r:
            assert json.loads(r.read())["role"] == "owner"
        # https from a non-loopback address: the token is required.
        no_redirect = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context),
            type("NoRedirect", (urllib.request.HTTPRedirectHandler,),
                 {"redirect_request": lambda *a, **k: None}),
        )
        with pytest.raises(urllib.error.HTTPError) as refused:
            no_redirect.open(https, timeout=5)
        assert refused.value.code == 303
        token = (d / "remote_token").read_text().strip()
        request = urllib.request.Request(https, headers={"cookie": f"{remoteauth.COOKIE}={token}"})
        with urllib.request.urlopen(request, context=context, timeout=5) as r:
            assert json.loads(r.read())["role"] == "owner"
        # Previews answer over https too.
        with pytest.raises(urllib.error.HTTPError) as missing:
            urllib.request.urlopen(
                urllib.request.Request(f"https://{address}:{preview_port}/p/999/1",
                                       headers={"cookie": f"{remoteauth.COOKIE}={token}"}),
                context=context, timeout=5)
        assert missing.value.code == 404
    finally:
        proc.terminate()
        proc.communicate(timeout=15)
```

- [ ] **Step 3: Run them and verify that they fail**

Run: `uv run pytest tests/test_cli_tls.py -v`
Expected: FAIL with `AttributeError: module 'eyeball.cli' has no attribute '_tls_files'` (and `Listener`, and so on).

- [ ] **Step 4: Implement the pure helpers** in `cli.py`

1. Add `from dataclasses import dataclass` to the imports.
2. Add the parser flags after `--probe`:

```python
    serve.add_argument(
        "--tls-cert", default=None, metavar="PATH",
        help=(
            "serve https with this certificate (e.g. from `tailscale cert`) on "
            "the tailnet address, keeping plain http on 127.0.0.1 only; needs "
            "--tls-key and --allowed-host <the certificate's name> "
            "(default: \"tls_cert\" in .eyeball/config.json)"
        ),
    )
    serve.add_argument(
        "--tls-key", default=None, metavar="PATH",
        help="the certificate's private key (default: \"tls_key\" in .eyeball/config.json)",
    )
```

3. Add below `_login_lines`:

```python
@dataclass(frozen=True)
class Listener:
    app: str  # "dashboard" or "previews"
    host: str
    port: int
    tls: bool


def _tls_files(args: argparse.Namespace, eyeball_dir: Path) -> tuple[str, str] | None:
    """The certificate and key to serve https with, or None for plain http.

    Every refusal happens here, before serve touches a socket or a file.
    """
    try:
        server = config.load_server(eyeball_dir)
    except ValidationError as exc:
        raise ValueError(f"{exc} ({eyeball_dir}/config.json)") from None
    cert = args.tls_cert or server["tls_cert"]
    key = args.tls_key or server["tls_key"]
    if not cert and not key:
        return None
    if not (cert and key):
        raise ValueError(
            "TLS needs both --tls-cert and --tls-key "
            '(or "tls_cert" and "tls_key" in config.json)'
        )
    cert, key = os.path.expanduser(cert), os.path.expanduser(key)
    for label, path in (("certificate", cert), ("key", key)):
        if not (os.path.isfile(path) and os.access(path, os.R_OK)):
            raise ValueError(f"cannot read the TLS {label} {path}")
    if _is_loopback(args.host):
        raise ValueError(
            "TLS needs a non-loopback --host: loopback stays plain http, "
            "and a phone cannot reach it"
        )
    if not args.allowed_host:
        raise ValueError(
            "TLS needs --allowed-host <the name on the certificate>, "
            "e.g. --allowed-host box.tailnet.ts.net"
        )
    return cert, key


def _tls_address(host: str) -> str:
    """Where https listens. A wildcard becomes the tailnet address: in TLS
    mode nothing binds 0.0.0.0, because 127.0.0.1 keeps a plain http
    listener of its own on the same port."""
    if host in ("0.0.0.0", "::", "[::]"):
        address = _tailnet_address()
        if address is None:
            raise ValueError(
                "TLS needs a specific address: pass --host <ip> "
                "(this machine does not appear to be on Tailscale)"
            )
        return address
    return host


def _listeners(
    host: str, port: int, preview_port: int, tls_address: str | None
) -> list[Listener]:
    """Every socket serve binds.

    With TLS, each port is served twice: https on the TLS address for the
    phone, and plain http on 127.0.0.1 for the three local flows that dial
    loopback (the screener's browser, ensure_service, the owned window).
    The certificate does not cover 127.0.0.1, and a loopback client is the
    owner without a token, so those flows must keep exactly what they have.
    """
    if tls_address is None:
        return [Listener("dashboard", host, port, False),
                Listener("previews", host, preview_port, False)]
    return [
        Listener("dashboard", tls_address, port, True),
        Listener("dashboard", "127.0.0.1", port, False),
        Listener("previews", tls_address, preview_port, True),
        Listener("previews", "127.0.0.1", preview_port, False),
    ]


def _uvicorn_config_kwargs(listener: Listener, tls: tuple[str, str] | None) -> dict:
    kwargs = {"host": listener.host, "port": listener.port, "log_level": "warning"}
    if listener.tls:
        kwargs["ssl_certfile"], kwargs["ssl_keyfile"] = tls
    elif tls is not None:
        # The https listener serves the same app object and runs its
        # lifespan. A second run would close terminals and the voice
        # worker twice, concurrently.
        kwargs["lifespan"] = "off"
    return kwargs
```

4. Change `_login_lines` to take `scheme: str = "http"` as its last parameter, and use `f"{scheme}://..."` in all three lines.

- [ ] **Step 5: Wire it into `cmd_serve`**

1. Right after the `transcriber` block from Task 5, add:

```python
    try:
        tls = _tls_files(args, eyeball_dir)
        tls_address = _tls_address(args.host) if tls else None
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
```

2. In the `_choose_ports(... explicit=(...))` expression, add `or tls is not None`, with a comment: `# the phone and the tailnet ACL name exact ports`.
3. Replace the two `uvicorn.Server(uvicorn.Config(...))` constructions (`dashboard = ...` and `previews = ...`) with the following. Keep the existing `create_preview_app(...)` arguments and the `should_stop` comment:

```python
    preview_asgi = preview_app.create_preview_app(
        eyeball_dir,
        dashboard_port=port,
        remote_token=remote_token,
        tester_token=tester_token,
        probe_token=probe_token,
    )
    apps = {"dashboard": dashboard_app, "previews": preview_asgi}
    servers = [
        (listener, uvicorn.Server(uvicorn.Config(
            apps[listener.app], **_uvicorn_config_kwargs(listener, tls))))
        for listener in _listeners(args.host, port, preview_port, tls_address)
    ]
    dashboards = [server for listener, server in servers if listener.app == "dashboard"]
    dashboard_app.state.should_stop = lambda: any(s.should_exit for s in dashboards)
```

4. Change the URL printing:

```python
    scheme = "https" if tls else "http"
    shown_host = allowed_hosts[0] if tls else _shown_host(args.host, allowed_hosts)
    print(f"Eyeball dashboard on {scheme}://{shown_host}:{port}")
    print(f"Previews served on   {scheme}://{shown_host}:{preview_port}")
    for line in _login_lines(shown_host, port, remote_token, tester_token, probe_token, scheme=scheme):
        print(line)
    if tls:
        print(f"note:                https on {tls_address}, plain http on 127.0.0.1 only — "
              "nothing listens on other addresses")
```

   Change the `elif allowed_hosts:` warning branch to `elif allowed_hosts and not tls:`.

5. Rewrite `run_both` as `run_all`, generalised from the fixed pair to `servers`. The structure and comments stay the same; only the bookkeeping changes:

```python
    async def run_all() -> None:
        server_tasks = {
            asyncio.create_task(_serve_catching_exit(server)): server
            for _, server in servers
        }
        tasks = set(server_tasks)

        window_task = None
        if window is not None:
            # In TLS mode nothing binds args.host itself; the loopback
            # listener is the window's way in, as the owner.
            window_host = "127.0.0.1" if tls else args.host
            reason = window.launch(f"http://{window_host}:{port}")
            if reason is None:
                screener.cdp_endpoint = window.cdp_endpoint
                window_task = asyncio.create_task(window.wait())
                tasks.add(window_task)
            else:
                print(f"({reason} — open the dashboard URL yourself)")

        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)

        if window_task is not None and window_task in done:
            print("browser window closed — shutting down")
            for server in server_tasks.values():
                server.should_exit = True
        else:
            for task in pending:
                if task is window_task:
                    continue
                server_tasks[task].should_exit = True
            if window_task is not None and window_task in pending:
                window.close()

        if pending:
            more_done, _ = await asyncio.wait(pending)
            done |= more_done

        try:
            for task in server_tasks:
                result = task.result()
                if isinstance(result, SystemExit):
                    raise result
        finally:
            if window_task is not None and not window_task.cancelled():
                window_task.exception()
            await screener.aclose()
```

   Carry over every existing comment block from `run_both` into the matching spot. In `_absorb_signal`'s comment, change "With two servers, that nests" to "With several servers, that nests the same way, one level per server". Change `asyncio.run(run_both())` to `asyncio.run(run_all())`.

- [ ] **Step 6: Run the tests and verify that they pass**

Run: `uv run pytest tests/test_cli_tls.py tests/test_cli.py -v`
Expected: all PASS. The end-to-end test either passes or skips on a machine with no LAN address or no openssl. The existing signal and bind-failure tests in `test_cli.py` must still pass unchanged; they are the guard on the `run_all` rewrite.

- [ ] **Step 7: Commit**

```bash
git add src/eyeball/cli.py tests/test_cli_tls.py
git commit -m "feat(cli): --tls-cert/--tls-key serve https on the tailnet address beside loopback http"
```

---

### Task 7: Previews framed over https

**Files:**
- Modify: `src/eyeball/preview_app.py` (`build_csp`)
- Modify: `web/src/lib/queue.ts`, `web/src/App.tsx`, `web/src/components/HeaderDocs.tsx`
- Test: `tests/test_preview_app.py`, `web/src/lib/queue.test.ts`

**Interfaces:**
- Produces:
  - `frameSrc(task, config, hostname, version?, protocol = 'http:')`
  - `docSrc(config, hostname, id, protocol = 'http:')`
  - `protocol` is `window.location.protocol` at every call site.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_preview_app.py`:

```python
def test_frame_ancestors_include_the_https_dashboard(client, task):
    csp = client.get(
        f"/p/{task['id']}", headers={"host": "box.tail.ts.net:7318"}
    ).headers["content-security-policy"]
    ancestors = csp.split("frame-ancestors ")[1].split()
    assert "https://box.tail.ts.net:7317" in ancestors
    assert "http://box.tail.ts.net:7317" in ancestors
```

Append inside `describe('frameSrc', ...)` in `web/src/lib/queue.test.ts`:

```ts
  it('follows the page protocol so an https dashboard frames https previews', () => {
    expect(frameSrc(withPreviews(4, [1, 2]), cfg, 'box.tail.ts.net', null, 'https:'))
      .toBe('https://box.tail.ts.net:7318/p/4/2')
  })
```

Add next to the existing `docSrc` tests (search the file for `docSrc(`):

```ts
  it('builds an https doc URL on an https page', () => {
    expect(docSrc(cfg, 'box.tail.ts.net', 'abc', 'https:')).toBe('https://box.tail.ts.net:7318/doc/abc')
  })
```

(`cfg` and `withPreviews` are the helpers already defined in that test file; check that `cfg.preview_port` is 7318, and if it differs, use its value.)

- [ ] **Step 2: Run them and verify that they fail**

Run: `uv run pytest tests/test_preview_app.py -v` and `cd web && npx vitest run src/lib/queue.test.ts`
Expected: the Python test fails (no https origin); the TS tests fail with `http://` instead of `https://`.

- [ ] **Step 3: Implement**

In `preview_app.build_csp`, replace the `hostname` block with:

```python
    hostname = hostname_of(host_header)
    if hostname is not None:
        # Both schemes: in TLS mode the dashboard is https on the tailnet
        # name, while loopback stays http (see cli._listeners).
        own = [f"http://{hostname}:{dashboard_port}", f"https://{hostname}:{dashboard_port}"]
        ancestors = [o for o in own if o not in ancestors] + ancestors
```

Add a sentence to its docstring: "An https dashboard (TLS mode) frames over https, so the request's hostname is listed under both schemes."

In `web/src/lib/queue.ts`:

```ts
export function frameSrc(
  task: Task,
  config: Config,
  hostname: string,
  version?: number | null,
  protocol: string = 'http:',
): string {
  if (hasPreview(task)) {
    const v = version ?? latestVersion(task)
    return `${protocol}//${hostname}:${config.preview_port}/p/${task.id}/${v}`
  }
  return config.base_url.replace(/\/$/, '') + task.path
}

/** The preview-origin URL for a rendered doc. `hostname` is explicit for
 * the same ::1-vs-127.0.0.1 reason `frameSrc` documents above, and
 * `protocol` is the page's own: an https page cannot frame http. */
export function docSrc(config: Config, hostname: string, id: string, protocol: string = 'http:'): string {
  return `${protocol}//${hostname}:${config.preview_port}/doc/${id}`
}
```

At the three `frameSrc(selected, config, window.location.hostname, selectedVersion)` call sites in `App.tsx`, append `, window.location.protocol`. In `HeaderDocs.tsx`, change `docSrc(config, window.location.hostname, open.id)` to `docSrc(config, window.location.hostname, open.id, window.location.protocol)`.

- [ ] **Step 4: Run the tests and verify that they pass**

Run: `uv run pytest tests/test_preview_app.py -v && cd web && npm test && npx tsc -b && npm run lint`
Expected: all PASS, no type or lint errors.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/preview_app.py tests/test_preview_app.py web/src/lib/queue.ts web/src/lib/queue.test.ts web/src/App.tsx web/src/components/HeaderDocs.tsx
git commit -m "feat(previews): frames follow the page protocol; CSP admits the https dashboard"
```

---

### Task 8: The voice button

**Files:**
- Create: `web/src/lib/voice.ts`, `web/src/lib/voice.test.ts`
- Create: `web/src/components/VoiceButton.tsx`, `web/src/components/VoiceButton.test.tsx`
- Modify: `web/src/types.ts`, `web/src/components/TerminalPanel.tsx`, `web/src/App.tsx`, `web/src/styles.css`

**Interfaces:**
- Consumes: `POST /api/terminal/sessions/{id}/voice` from Task 4; `Config.voice`.
- Produces:
  - `sendVoice(sessionId: string, clip: Blob): Promise<VoiceResult>`
  - `class VoiceError extends Error { transcript: string | null }`
  - `voiceBlocker(win): string | null`
  - `formatElapsed(ms: number): string`
  - `MAX_RECORDING_MS`
  - `<VoiceButton sessionId={string | null} />`
  - `<TerminalPanel fontSize voice />`

- [ ] **Step 1: Write the failing lib tests** `web/src/lib/voice.test.ts`

```ts
import { afterEach, describe, expect, it, vi } from 'vitest'
import { formatElapsed, sendVoice, VoiceError, voiceBlocker } from './voice'

afterEach(() => vi.restoreAllMocks())

const RecorderStub = class {}

describe('voiceBlocker', () => {
  it('needs a secure context', () => {
    expect(voiceBlocker({ isSecureContext: false, navigator: { mediaDevices: { getUserMedia: () => {} } }, MediaRecorder: RecorderStub }))
      .toBe('voice needs HTTPS — see README')
  })
  it('needs getUserMedia and MediaRecorder', () => {
    expect(voiceBlocker({ isSecureContext: true, navigator: {}, MediaRecorder: RecorderStub }))
      .toBe('this browser cannot record audio')
    expect(voiceBlocker({ isSecureContext: true, navigator: { mediaDevices: { getUserMedia: () => {} } } }))
      .toBe('this browser cannot record audio')
  })
  it('is null when recording can work', () => {
    expect(voiceBlocker({ isSecureContext: true, navigator: { mediaDevices: { getUserMedia: () => {} } }, MediaRecorder: RecorderStub }))
      .toBeNull()
  })
})

describe('formatElapsed', () => {
  it('reads as minutes and seconds', () => {
    expect(formatElapsed(0)).toBe('0:00')
    expect(formatElapsed(65_400)).toBe('1:05')
  })
})

describe('sendVoice', () => {
  it('POSTs the clip with the dashboard header to the session route', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ text: 'hi', injected: true }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    const clip = new Blob(['x'], { type: 'audio/webm' })
    await expect(sendVoice('abc', clip)).resolves.toEqual({ text: 'hi', injected: true })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/terminal/sessions/abc/voice')
    expect(init.method).toBe('POST')
    expect(init.headers['x-eyeball-dashboard']).toBe('1')
    expect(init.body).toBe(clip)
  })
  it('carries the server detail and any transcript on failure', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ detail: 'the terminal session ended', text: 'my words' }), { status: 409 })))
    const error = await sendVoice('abc', new Blob(['x'])).catch(e => e)
    expect(error).toBeInstanceOf(VoiceError)
    expect(error.message).toBe('the terminal session ended')
    expect(error.transcript).toBe('my words')
  })
})
```

- [ ] **Step 2: Run them and verify that they fail**

Run: `cd web && npx vitest run src/lib/voice.test.ts`
Expected: FAIL, because `./voice` cannot be resolved.

- [ ] **Step 3: Implement** `web/src/lib/voice.ts`

```ts
/** Talking to Claude instead of typing on a phone: the clip goes to the
 * server, which transcribes it with Whisper on the machine and pastes the
 * text into the terminal session (see the voice-input spec). */

export const MAX_RECORDING_MS = 5 * 60 * 1000

export interface VoiceResult {
  text: string
  injected: boolean
}

export class VoiceError extends Error {
  /** What was heard, when the server transcribed it but could not send it. */
  readonly transcript: string | null
  constructor(message: string, transcript: string | null) {
    super(message)
    this.transcript = transcript
  }
}

export async function sendVoice(sessionId: string, clip: Blob): Promise<VoiceResult> {
  const response = await fetch(`/api/terminal/sessions/${sessionId}/voice`, {
    method: 'POST',
    headers: {
      'x-eyeball-dashboard': '1',
      'content-type': clip.type || 'application/octet-stream',
    },
    body: clip,
  })
  const body = await response.json().catch(() => ({ detail: response.statusText }))
  if (!response.ok) {
    throw new VoiceError(body.detail ?? 'voice input failed', typeof body.text === 'string' ? body.text : null)
  }
  return body as VoiceResult
}

export interface RecordingEnvironment {
  isSecureContext: boolean
  navigator: { mediaDevices?: { getUserMedia?: unknown } }
  MediaRecorder?: unknown
}

/** Why recording cannot work here, or null. Browsers expose the microphone
 * only to secure origins: https, or localhost. */
export function voiceBlocker(env: RecordingEnvironment): string | null {
  if (!env.isSecureContext) return 'voice needs HTTPS — see README'
  if (!env.navigator.mediaDevices?.getUserMedia || !env.MediaRecorder) {
    return 'this browser cannot record audio'
  }
  return null
}

export function formatElapsed(ms: number): string {
  const seconds = Math.floor(ms / 1000)
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}
```

- [ ] **Step 4: Write the failing component tests** `web/src/components/VoiceButton.test.tsx`

```tsx
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { VoiceButton } from './VoiceButton'

class FakeRecorder {
  static last: FakeRecorder | null = null
  mimeType = 'audio/webm'
  ondataavailable: ((e: { data: Blob }) => void) | null = null
  onstop: (() => void) | null = null
  constructor(readonly stream: MediaStream) { FakeRecorder.last = this }
  start() {}
  stop() {
    this.ondataavailable?.({ data: new Blob(['clip'], { type: 'audio/webm' }) })
    this.onstop?.()
  }
}

let track: { stop: ReturnType<typeof vi.fn> }
let fetchMock: ReturnType<typeof vi.fn>

beforeEach(() => {
  track = { stop: vi.fn() }
  Object.defineProperty(window, 'isSecureContext', { value: true, configurable: true })
  Object.defineProperty(navigator, 'mediaDevices', {
    value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [track] }) },
    configurable: true,
  })
  vi.stubGlobal('MediaRecorder', FakeRecorder)
  fetchMock = vi.fn().mockResolvedValue(
    new Response(JSON.stringify({ text: 'run the tests', injected: true }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

async function record(sessionId = 'abc') {
  const view = render(<VoiceButton sessionId={sessionId} />)
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'record a voice message' })) })
  return view
}

describe('VoiceButton', () => {
  it('is disabled with the reason on an insecure page', () => {
    Object.defineProperty(window, 'isSecureContext', { value: false, configurable: true })
    render(<VoiceButton sessionId="abc" />)
    const button = screen.getByRole('button')
    expect(button).toHaveProperty('disabled', true)
    expect(button.getAttribute('title')).toBe('voice needs HTTPS — see README')
  })

  it('records, sends to the session and shows what was sent', async () => {
    await record()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'stop recording and send' })) })
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('sent: run the tests'))
    expect(fetchMock.mock.calls[0][0]).toBe('/api/terminal/sessions/abc/voice')
    expect(track.stop).toHaveBeenCalled()
  })

  it('sends to the session that was active when recording started', async () => {
    const view = await record('abc')
    view.rerender(<VoiceButton sessionId="def" />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'stop recording and send' })) })
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    expect(fetchMock.mock.calls[0][0]).toBe('/api/terminal/sessions/abc/voice')
  })

  it('says nothing was heard for an empty transcript', async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ text: '', injected: false }), { status: 200 }))
    await record()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'stop recording and send' })) })
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('nothing heard'))
  })

  it('keeps the words when the session ended meanwhile', async () => {
    fetchMock.mockResolvedValue(new Response(
      JSON.stringify({ detail: 'the terminal session ended while you were talking; nothing was sent', text: 'my words' }),
      { status: 409 }))
    await record()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'stop recording and send' })) })
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('you said: my words'))
  })

  it('reports a refused microphone instead of getting stuck', async () => {
    ;(navigator.mediaDevices.getUserMedia as ReturnType<typeof vi.fn>).mockRejectedValue(new Error('denied'))
    await record()
    expect(screen.getByRole('status').textContent).toBe('microphone permission was refused')
    expect(screen.getByRole('button', { name: 'record a voice message' })).toBeTruthy()
  })

  it('releases the microphone when unmounted mid-recording', async () => {
    const view = await record()
    view.unmount()
    expect(track.stop).toHaveBeenCalled()
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
```

- [ ] **Step 5: Run them and verify that they fail**

Run: `cd web && npx vitest run src/components/VoiceButton.test.tsx`
Expected: FAIL, because `./VoiceButton` cannot be resolved.

- [ ] **Step 6: Implement** `web/src/components/VoiceButton.tsx`

```tsx
import { useCallback, useEffect, useRef, useState } from 'react'
import { formatElapsed, MAX_RECORDING_MS, sendVoice, VoiceError, voiceBlocker } from '../lib/voice'

type Phase =
  | { kind: 'idle' }
  | { kind: 'recording'; startedAt: number }
  | { kind: 'sending' }
  | { kind: 'done'; message: string }
  | { kind: 'error'; message: string }

/** Tap to record, tap again to send. The server transcribes the clip and
 * types it into the session that was active when recording STARTED, so
 * switching tabs while talking cannot redirect the words. */
export function VoiceButton({ sessionId }: { sessionId: string | null }) {
  const [phase, setPhase] = useState<Phase>({ kind: 'idle' })
  const [now, setNow] = useState(() => Date.now())
  const recorder = useRef<MediaRecorder | null>(null)
  const stream = useRef<MediaStream | null>(null)
  const unmounted = useRef(false)
  const blocker = voiceBlocker({
    isSecureContext: window.isSecureContext,
    navigator,
    MediaRecorder: typeof MediaRecorder === 'undefined' ? undefined : MediaRecorder,
  })

  const release = () => {
    stream.current?.getTracks().forEach(track => track.stop())
    stream.current = null
  }

  const send = useCallback(async (clip: Blob, target: string) => {
    try {
      const result = await sendVoice(target, clip)
      if (!unmounted.current) {
        setPhase({ kind: 'done', message: result.injected ? `sent: ${result.text}` : 'nothing heard' })
      }
    } catch (e) {
      if (unmounted.current) return
      const message = e instanceof VoiceError && e.transcript
        ? `${e.message} — you said: ${e.transcript}`
        : e instanceof Error ? e.message : 'voice input failed'
      setPhase({ kind: 'error', message })
    }
  }, [])

  const start = async () => {
    if (!sessionId) return
    const target = sessionId
    let media: MediaStream
    try {
      media = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch {
      setPhase({ kind: 'error', message: 'microphone permission was refused' })
      return
    }
    stream.current = media
    const chunks: Blob[] = []
    const rec = new MediaRecorder(media)
    rec.ondataavailable = event => { if (event.data.size > 0) chunks.push(event.data) }
    rec.onstop = () => {
      // Stopping the tracks is what turns off the phone's recording indicator.
      release()
      if (unmounted.current) return
      void send(new Blob(chunks, { type: rec.mimeType }), target)
    }
    rec.start()
    recorder.current = rec
    const startedAt = Date.now()
    setNow(startedAt)
    setPhase({ kind: 'recording', startedAt })
  }

  const stop = useCallback(() => {
    const rec = recorder.current
    recorder.current = null
    setPhase({ kind: 'sending' })
    rec?.stop()
  }, [])

  useEffect(() => {
    if (phase.kind !== 'recording') return
    const timer = setInterval(() => {
      const t = Date.now()
      setNow(t)
      if (t - phase.startedAt >= MAX_RECORDING_MS) stop()
    }, 250)
    return () => clearInterval(timer)
  }, [phase, stop])

  useEffect(() => {
    if (phase.kind !== 'done') return
    const timer = setTimeout(() => setPhase({ kind: 'idle' }), 4000)
    return () => clearTimeout(timer)
  }, [phase])

  useEffect(() => {
    unmounted.current = false
    return () => {
      unmounted.current = true
      recorder.current = null
      release()
    }
  }, [])

  if (blocker) {
    return <button className="terminal-tab terminal-mic" disabled title={blocker} aria-label="voice unavailable">🎤</button>
  }
  const recording = phase.kind === 'recording'
  return (
    <>
      <button
        className={recording ? 'terminal-tab terminal-mic is-recording' : 'terminal-tab terminal-mic'}
        disabled={phase.kind === 'sending' || (!recording && !sessionId)}
        aria-label={recording ? 'stop recording and send' : 'record a voice message'}
        onClick={recording ? stop : () => { void start() }}
      >
        {recording ? `■ ${formatElapsed(now - phase.startedAt)}` : phase.kind === 'sending' ? '…' : '🎤'}
      </button>
      {(phase.kind === 'done' || phase.kind === 'error') && (
        <span role="status" aria-live="polite" className={`terminal-voice-status is-${phase.kind}`}>
          {phase.message}
        </span>
      )}
    </>
  )
}
```

Note: the test for insecure pages queries `getByRole('button')` and checks `title`. The `aria-label="voice unavailable"` does not change that.

- [ ] **Step 7: Wire it in**

1. `web/src/types.ts`: in `Config`, after `terminal: boolean`, add:

```ts
  /** The terminal's voice button is on (owner only); absent from older servers. */
  voice?: boolean
```

2. `TerminalPanel.tsx`:
   - add `import { VoiceButton } from './VoiceButton'`;
   - change the signature to `export function TerminalPanel({ fontSize, voice = false }: { fontSize: number; voice?: boolean })`;
   - right after the `+` button, still inside `.terminal-bar`, add `{voice && <VoiceButton sessionId={activeId} />}`.
3. `App.tsx`: change to `return <TerminalPanel fontSize={Math.round(13 * scale)} voice={config?.voice === true} />`.
4. `styles.css`, after `.terminal-error`:

```css
.terminal-mic.is-recording { background: var(--fail); color: #fff; font-variant-numeric: tabular-nums; }
.terminal-voice-status {
  margin-left: auto; min-width: 0; font-size: 12px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.terminal-voice-status.is-error { color: var(--fail); white-space: normal; }
```

   If `--fail` is not the variable `.terminal-error` uses, use whatever that rule uses.

- [ ] **Step 8: Run the tests, types and lint**

Run: `cd web && npm test && npx tsc -b && npm run lint`
Expected: all PASS.

- [ ] **Step 9: Rebuild the served bundle**, if this repo commits the build output to `src/eyeball/static/`. Check `git log --stat -3 -- src/eyeball/static` and `web/package.json` scripts; if earlier web changes committed `static/`, run the same build command they used (e.g. `npm run build`) and include the output.

- [ ] **Step 10: Commit**

```bash
git add web/src/lib/voice.ts web/src/lib/voice.test.ts web/src/components/VoiceButton.tsx web/src/components/VoiceButton.test.tsx web/src/types.ts web/src/components/TerminalPanel.tsx web/src/App.tsx web/src/styles.css
# plus src/eyeball/static if Step 9 applied
git commit -m "feat(web): voice button in the terminal window records and sends a clip"
```

---

### Task 9: The mobile app learns https

**Precondition:** the owner's uncommitted edits to `mobile/src/api.ts`, `mobile/src/types.ts`, `mobile/src/CheckPane.tsx`, `mobile/src/QueueContext.tsx`, `mobile/src/openLink*.ts` and `README.md` are committed or stashed by the owner. Check with `git status --short`. If they are still there, stop and ask; do not stash them yourself.

**Files:**
- Modify: `mobile/src/types.ts`, `mobile/src/connection.ts`, `mobile/src/api.ts`, `mobile/app/connect.tsx`
- Test: `mobile/src/connection.test.ts`, `mobile/src/api.test.ts`

**Interfaces:**
- Produces:
  - `Connection.secure?: boolean`
  - `baseUrl` uses `https` when `secure === true`
  - `connect(conn): Promise<{ conn: Connection; list: TaskList }>`
  - `parseConnection` sets `secure` from a typed scheme

- [ ] **Step 1: Write the failing tests**

In `mobile/src/api.test.ts`:
- change the shared `const conn = { host: '10.0.0.2', port: 7317, token: 'tok' };` to add `secure: false`;
- change `await expect(connect(conn)).resolves.toEqual(LIST);` to `await expect(connect(conn)).resolves.toEqual({ conn, list: LIST });`;
- append:

```ts
describe('https', () => {
  it('builds https URLs for a secure connection', () => {
    expect(baseUrl({ ...conn, host: 'box.tail.ts.net', secure: true })).toBe('https://box.tail.ts.net:7317');
  });

  it('tries https first when the scheme is unknown, and remembers it', async () => {
    fetchMock
      .mockResolvedValueOnce(respond(200, '<html>dashboard</html>', 'https://box:7317/'))
      .mockResolvedValueOnce(respond(200, JSON.stringify(LIST), 'https://box:7317/api/tasks'));
    const result = await connect({ host: 'box', port: 7317, token: 'tok' });
    expect(fetchMock.mock.calls[0][0]).toBe('https://box:7317/login');
    expect(result.conn.secure).toBe(true);
  });

  it('falls back to http only when https is unreachable', async () => {
    fetchMock
      .mockRejectedValueOnce(new TypeError('Network request failed'))
      .mockResolvedValueOnce(respond(200, '<html>dashboard</html>', 'http://box:7317/'))
      .mockResolvedValueOnce(respond(200, JSON.stringify(LIST)));
    const result = await connect({ host: 'box', port: 7317, token: 'tok' });
    expect(fetchMock.mock.calls[1][0]).toBe('http://box:7317/login');
    expect(result.conn.secure).toBe(false);
  });

  it('never falls back after https rejected the token', async () => {
    fetchMock.mockResolvedValueOnce(respond(403, 'wrong token', 'https://box:7317/login'));
    expect(await kindOf(connect({ host: 'box', port: 7317, token: 'tok' }))).toBe('unauthorized');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
```

In `mobile/src/connection.test.ts`, append (match the file's existing import of `parseConnection`):

```ts
describe('scheme', () => {
  const base = { port: '', token: 't' };
  it('reads https:// as secure', () => {
    const parsed = parseConnection({ ...base, host: 'https://box.tail.ts.net' });
    expect(parsed.ok && parsed.conn.secure).toBe(true);
  });
  it('reads http:// as not secure', () => {
    const parsed = parseConnection({ ...base, host: 'http://10.0.0.2' });
    expect(parsed.ok && parsed.conn.secure).toBe(false);
  });
  it('leaves it unknown without a scheme', () => {
    const parsed = parseConnection({ ...base, host: '10.0.0.2' });
    expect(parsed.ok && parsed.conn.secure).toBeUndefined();
  });
});
```

- [ ] **Step 2: Run them and verify that they fail**

Run: `cd mobile && npx jest src/api.test.ts src/connection.test.ts`
Expected: FAIL. `baseUrl` is `http`, `connect` returns a bare list, and `secure` is undefined.

- [ ] **Step 3: Implement**

1. `mobile/src/types.ts`, in `Connection`:

```ts
  /** https (TLS mode) or http; undefined until a connect has found out. */
  secure?: boolean;
```

2. `mobile/src/connection.ts`, in `parseConnection`: read the scheme before stripping it, and set it on the result:

```ts
  const scheme = /^(https?):\/\//i.exec(input.host.trim())?.[1]?.toLowerCase();
  const secure = scheme === 'https' ? true : scheme === 'http' ? false : undefined;
```

   Return `{ ok: true, conn: { host, port, token, ...(secure === undefined ? {} : { secure }) } }`.

   In `loadConnection`, keep `secure` when it is a boolean:

```ts
      return { host: c.host, port: c.port, token: c.token, ...(typeof c.secure === 'boolean' ? { secure: c.secure } : {}) };
```

3. `mobile/src/api.ts`:

```ts
export function baseUrl(conn: Connection): string {
  const host = conn.host.includes(':') ? `[${conn.host}]` : conn.host;
  return `${conn.secure ? 'https' : 'http'}://${host}:${conn.port}`;
}
```

   Replace `connect`:

```ts
async function login(conn: Connection): Promise<TaskList> {
  const res = await send(conn, '/login', {
    method: 'POST',
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
    body: `token=${encodeURIComponent(conn.token)}`,
  });
  if (res.status === 403) throw new ApiError('unauthorized', 'Token rejected');
  return listTasks(conn);
}

/** Log in and prove it with the queue. With no scheme known yet, https is
 * tried first (a dashboard in TLS mode serves nothing else off-machine), and
 * http only when https was unreachable — never after a refusal, so a wrong
 * token is reported as one. Returns the connection that worked, so the
 * caller saves the scheme and later requests skip the probe. */
export async function connect(conn: Connection): Promise<{ conn: Connection; list: TaskList }> {
  if (conn.secure !== undefined) return { conn, list: await login(conn) };
  const secure = { ...conn, secure: true };
  try {
    return { conn: secure, list: await login(secure) };
  } catch (e) {
    if (!isApiError(e, 'unreachable')) throw e;
  }
  const plain = { ...conn, secure: false };
  return { conn: plain, list: await login(plain) };
}
```

4. `mobile/app/connect.tsx`: replace the two lines

```ts
      const list = await connect(parsed.conn);
      await adopt(parsed.conn, list);
```

   with

```ts
      const result = await connect(parsed.conn);
      await adopt(result.conn, result.list);
```

   Add a hint under the Host field, in the screen's existing hint/label style. If there is no hint style, use a `<Text style={label}>`:

```tsx
<Text style={label}>With TLS on, use the https://name from `eyeball serve` — an IP fails the certificate.</Text>
```

   Then grep `mobile/` for any other `connect(` caller and update it the same way.

- [ ] **Step 4: Run the tests, types and lint**

Run: `cd mobile && npx jest && npx tsc --noEmit && npx expo lint`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add mobile/src/types.ts mobile/src/connection.ts mobile/src/api.ts mobile/app/connect.tsx mobile/src/api.test.ts mobile/src/connection.test.ts
git commit -m "feat(mobile): connect over https, probing https first when no scheme is given"
```

---

### Task 10: README, real-model check, eyeball tasks

**Files:**
- Modify: `README.md`, `docs/superpowers/specs/2026-10-14-voice-input-design.md` (status line)

- [ ] **Step 1: Measure the real worker** with the cached model on CPU. This is the agent's manual check, and nothing is committed from it:

```bash
cd "$SCRATCHPAD" && ffmpeg -f lavfi -i "sine=frequency=440:duration=3" -c:a libopus clip.webm -y 2>/dev/null \
  || ~/.pyenv/versions/backend/bin/python -c "import av,sys; print('need ffmpeg or a recorded clip')"
printf '{"id":1,"path":"%s"}\n' "$PWD/clip.webm" | /usr/bin/time -v \
  ~/.pyenv/versions/backend/bin/python /media/dev/eyeball_tracker/src/eyeball/voice_worker.py \
  --model Systran/faster-whisper-large-v3 --device cpu --compute-type int8
```

Expected: `{"ready": true}`, then `{"id": 1, "text": ""}`. A pure tone is silence to the voice detector, so the text is empty; that is correct. Record the wall time for model load and for the clip. If a spoken clip is available (e.g. `espeak-ng -w say.wav "run the tests please"` when espeak-ng is installed), run it too and record its text and latency. Report the numbers in the final summary.

- [ ] **Step 2: README.** Add a "Voice input" subsection under "The terminal", and a "TLS" subsection under remote access. Cover:
  - setting it up: `sudo tailscale cert <machine>.<tailnet>.ts.net`, then `eyeball serve --host 0.0.0.0 --terminal --voice --allowed-host <machine>.<tailnet>.ts.net --tls-cert <name>.crt --tls-key <name>.key`, or the `tls_cert`/`tls_key` keys in config.json;
  - the `voice` config block with its defaults, and that `device`/`compute_type` switch to a GPU build of CTranslate2;
  - TLS mode: https on the tailnet address, plain http on `127.0.0.1` only, nothing on the LAN without Tailscale, ports never move;
  - certificate renewal every 90 days;
  - the mobile app: type `https://<name>` in Host;
  - limits: owner only, 10 MB / 5 minutes, hands-free paste-and-submit, audio never kept;
  - the known limit: a `base_url` (non-hosted) frame does not load inside an https dashboard; use Open ↗.

  Update the remote-access paragraph that says binding a specific IP is unsupported: TLS mode is the supported way to get a specific bind, because it keeps loopback.

- [ ] **Step 3: Mark the spec implemented.** Change its `Status:` line to `implemented (feat/voice-input)`.

- [ ] **Step 4: Full verification**

Run: `uv run pytest -q && (cd web && npm test && npx tsc -b && npm run lint) && (cd mobile && npx jest && npx tsc --noEmit)`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add README.md docs/superpowers/specs/2026-10-14-voice-input-design.md
git commit -m "docs: voice input and TLS mode"
```

- [ ] **Step 6: File eyeball tasks** with the eyeball skill (`Skill: eyeball`), owner-facing, for what an agent cannot see:
  1. Over `https://<name>:<port>` on the phone, the 🎤 button asks for mic permission, records with a running timer, and turns red while recording.
  2. A spoken sentence lands in Claude's input in the active terminal tab and is submitted; the status line shows `sent: …`.
  3. Over plain `http://` (non-localhost), the button is disabled, and its tooltip says HTTPS is needed.
  4. Closing the terminal window mid-recording turns off the phone's recording indicator.
  5. Previews and docs still render in the https dashboard.
  6. The mobile app connects with `https://<name>` after its update ships.

---

## Owner handoff (not agent steps)

- Commit or stash your pending `README.md` and `mobile/` edits before Task 9.
- `sudo tailscale cert <machine>.<tailnet>.ts.net`, once and then every 90 days.
- Ship the mobile app (an EAS update or build) **before** starting serve with TLS, or the app cannot connect.
- Allow the https ports in your tailnet ACL (same port numbers as today).
