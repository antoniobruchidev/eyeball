from eyeball import voice


class FakeTranscribeClient:
    """Stands in for transcribe_client.TranscribeClient: no HTTP, scripted
    results. `status` is what current_status() reports; a scripted error
    leaves it at `error_status`, a clip that gets text sets it to ready."""

    def __init__(self, text="hello", error=None, during=None, status="ready",
                 error_status="unreachable", reason=None):
        self.url = "http://127.0.0.1:7390"
        self.text = text
        self.error = error
        self.during = during  # async callable run mid-transcription
        self.status = status
        self.error_status = error_status
        self.reason = reason
        self.clips: list[bytes] = []
        self.uploads: list[tuple[str, str]] = []  # (filename, content_type)
        self.status_asks = 0
        self.closed = False

    async def transcribe(self, audio: bytes, filename: str, content_type: str) -> str:
        self.clips.append(audio)
        self.uploads.append((filename, content_type))
        if self.during is not None:
            await self.during()
        if self.error is not None:
            self.status = self.error_status
            raise voice.TranscriptionError(self.error)
        self.status = "ready"
        return self.text

    async def current_status(self) -> str:
        self.status_asks += 1
        return self.status

    async def aclose(self) -> None:
        self.closed = True
