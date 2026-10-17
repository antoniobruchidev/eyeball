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
    # Without --language: when Whisper detects anything but --expect-language,
    # the clip is decoded again forced to --fallback-language.
    parser.add_argument("--expect-language", default=None)
    parser.add_argument("--fallback-language", default=None)
    args = parser.parse_args(argv)

    # Only the local cache: a voice clip must never wait on, or reach, the
    # network. Set before the import, which is when huggingface_hub reads it.
    os.environ["HF_HUB_OFFLINE"] = "1"
    # The protocol owns stdout. Anything a library prints while loading or
    # transcribing goes to stderr instead of corrupting a reply. Rerouting
    # sys.stdout only catches Python-level writes; CTranslate2 and onnxruntime
    # write from native code straight to fd 1. So keep a private copy of the
    # real stdout for the protocol and point fd 1 itself at stderr.
    out = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)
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
            segments, info = model.transcribe(
                request["path"], language=args.language or None, vad_filter=True
            )
            if (
                not args.language
                and args.expect_language
                and args.fallback_language
                and info.language != args.expect_language
            ):
                # Detection happens before any decoding, and the segments are
                # a lazy generator: dropping them unread costs nothing.
                segments, _info = model.transcribe(
                    request["path"], language=args.fallback_language, vad_filter=True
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
