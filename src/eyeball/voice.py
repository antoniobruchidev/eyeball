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
import re
import secrets
import signal
from pathlib import Path

log = logging.getLogger(__name__)

WORKER = Path(__file__).with_name("voice_worker.py")
READY_TIMEOUT_SECONDS = 120.0
REQUEST_TIMEOUT_SECONDS = 60.0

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
    if settings.get("expect_language") and settings.get("fallback_language"):
        argv += ["--expect-language", settings["expect_language"],
                 "--fallback-language", settings["fallback_language"]]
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
                return await self._round_trip(path)
            except asyncio.CancelledError:
                # Cancelled mid-start or mid-request: the worker's reply (or
                # its ready line) would stay unread and be taken for the next
                # clip's answer. Kill it so the next clip starts clean.
                await asyncio.shield(self._kill())
                raise
            finally:
                path.unlink(missing_ok=True)

    async def _round_trip(self, path: Path) -> str:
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

    async def aclose(self) -> None:
        await self._kill()

    def kill_now(self) -> None:
        """Synchronous backstop for a serve that never ran its lifespan
        shutdown (a second Ctrl+C, a crash). It kills without waiting,
        because the loop that owns the process may already be gone."""
        proc = self._proc
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def _write_clip(self, audio: bytes) -> Path:
        self.scratch_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.scratch_dir / f"clip-{secrets.token_hex(8)}"
        # 0600 from the first byte: a voice clip is the owner's words.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(audio)
        except BaseException:
            # A partial clip (disk full) must not outlive the request.
            path.unlink(missing_ok=True)
            raise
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
        # Unconditionally: a worker that already exited may have left a
        # grandchild holding stderr open, and draining would wait on it forever.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await proc.wait()
        if drain is not None:
            await drain
