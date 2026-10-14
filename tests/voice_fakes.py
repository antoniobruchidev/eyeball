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
