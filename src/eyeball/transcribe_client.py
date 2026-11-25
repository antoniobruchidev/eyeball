"""HTTP client for the local transcribe service.

Eyeball sends it a recorded clip and gets text back. It never loads a model
itself, and sends no language: transcribe decides that.
"""

import asyncio
import time

import httpx

from eyeball.voice import TranscriptionError

PROBE_TIMEOUT = 3.0
STATUS_MAX_AGE = 10.0

TOKEN_REFUSED = "transcribe refused eyeball's token; run eyeball voice-setup"
MODEL_FAILED = "transcribe could not load its model; see transcribe's log"


class TranscribeClient:
    def __init__(
        self,
        url: str,
        token: str,
        *,
        timeout: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.url = url.rstrip("/")
        self._token = token
        # transcribe is local: a proxy from the environment must never see
        # the clip or the bearer token.
        self._http = httpx.AsyncClient(
            timeout=timeout, transport=transport, trust_env=False
        )
        self.status = "unreachable"
        # A short, token-free sentence on why the status is not `ready`.
        self.reason: str | None = None
        self._probed_at: float | None = None
        self._last_failed = False
        self._probe_lock = asyncio.Lock()

    def _scrub(self, text: str) -> str:
        return text.replace(self._token, "***") if self._token else text

    def _fail(self, status: str, message: str) -> TranscriptionError:
        message = self._scrub(message)
        self.status = status
        self.reason = None if status == "ready" else message
        self._last_failed = True
        return TranscriptionError(message)

    async def transcribe(self, audio: bytes, filename: str, content_type: str) -> str:
        try:
            response = await self._http.post(
                f"{self.url}/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {self._token}"},
                files={"file": (filename, audio, content_type)},
                data={"response_format": "json"},
            )
        except httpx.ConnectTimeout:
            # Nothing answered at all: the same "not running" a probe reports.
            raise self._fail(
                "unreachable", f"transcribe is not running at {self.url}"
            ) from None
        except httpx.TimeoutException:
            raise self._fail("error", "transcribe took too long") from None
        except httpx.HTTPError:
            raise self._fail(
                "unreachable", f"transcribe is not running at {self.url}"
            ) from None
        except Exception:
            # A request that could not even be built (a URL httpx or the
            # socket layer refuses): never a crash, never the details.
            raise self._fail(
                "error", f"eyeball could not send the clip to transcribe at {self.url}"
            ) from None

        if response.status_code == 200:
            try:
                text = response.json()["text"]
            except (ValueError, KeyError, TypeError):
                text = None
            if not isinstance(text, str):
                raise self._fail("error", "transcribe sent something that is not a reply")
            self.status = "ready"
            self.reason = None
            self._last_failed = False
            return text.strip()

        error = {}
        try:
            body = response.json()
            if isinstance(body, dict) and isinstance(body.get("error"), dict):
                error = body["error"]
        except ValueError:
            pass
        code = error.get("code")
        status = response.status_code
        if status == 401:
            raise self._fail("error", TOKEN_REFUSED)
        if status == 413:
            raise self._fail("error", "that recording is too large for transcribe")
        if status == 503 and code == "model_loading":
            raise self._fail(
                "loading", "transcribe is still loading its model; try again in a moment"
            )
        if status == 503 and code == "queue_full":
            raise self._fail("ready", "transcribe is busy; try again in a moment")
        if status == 504:
            raise self._fail("ready", "transcribe took too long")
        message = error.get("message")
        raise self._fail(
            "error",
            message if isinstance(message, str) and message else f"transcribe answered {status}",
        )

    async def probe(self) -> str:
        reason: str | None = None
        try:
            response = await self._http.get(f"{self.url}/healthz", timeout=PROBE_TIMEOUT)
            body = response.json()
            if not isinstance(body, dict):
                raise ValueError
            if not body.get("ok"):
                status, reason = "error", MODEL_FAILED
            elif not body.get("loaded"):
                status = "loading"
                reason = "transcribe is still loading its model"
            else:
                status = "ready"
                # /healthz takes no token, so on its own it would turn a
                # refused token back to ready on the next look.
                if self._token and await self._token_refused():
                    status, reason = "error", TOKEN_REFUSED
        except httpx.HTTPError:
            status, reason = "unreachable", f"transcribe is not running at {self.url}"
        except Exception:  # a bad body, or a URL that cannot be requested
            status = "error"
            reason = f"eyeball could not use transcribe at {self.url}"
        self.status = status
        self.reason = reason
        self._probed_at = time.monotonic()
        self._last_failed = False
        return status

    async def _token_refused(self) -> bool:
        """True only on a plain refusal of the token; any other failure of
        this check leaves the health answer alone."""
        try:
            response = await self._http.get(
                f"{self.url}/v1/models",
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=PROBE_TIMEOUT,
            )
        except Exception:
            return False
        return response.status_code in (401, 403)

    async def current_status(self) -> str:
        """The last known status, re-probed when stale or after a failed clip."""
        async with self._probe_lock:
            stale = (
                self._probed_at is None
                or self._last_failed
                or time.monotonic() - self._probed_at > STATUS_MAX_AGE
            )
            if stale:
                await self.probe()
            return self.status

    async def aclose(self) -> None:
        await self._http.aclose()
