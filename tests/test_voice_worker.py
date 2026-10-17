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

class Info:
    def __init__(self, language):
        self.language = language

class WhisperModel:
    def __init__(self, model, device, compute_type):
        if model == "native-noise":
            os.write(1, b"native noise\\n")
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
        if content.startswith("heard:"):
            # "heard:es": Whisper detects Spanish unless told the language.
            detected = language or content.split(":", 1)[1]
            def decode():
                yield Segment("text in " + detected)
            return decode(), Info(detected)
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


def test_native_writes_to_fd_1_do_not_reach_the_protocol(tmp_path):
    # CTranslate2 and onnxruntime write from C++, past sys.stdout.
    proc, replies = _run(tmp_path, model="native-noise")
    assert replies == [{"ready": True}]
    assert "native noise" in proc.stderr


LANGS = ("--expect-language", "it", "--fallback-language", "en")


def test_the_expected_language_is_kept(tmp_path):
    _, replies = _run(tmp_path, _ask(1, _clip(tmp_path, "a", "heard:it")), extra=LANGS)
    assert replies[1] == {"id": 1, "text": "text in it"}


def test_any_other_detection_is_redone_in_the_fallback_language(tmp_path):
    _, replies = _run(
        tmp_path,
        _ask(1, _clip(tmp_path, "a", "heard:es")),
        _ask(2, _clip(tmp_path, "b", "heard:en")),
        extra=LANGS,
    )
    assert replies[1] == {"id": 1, "text": "text in en"}
    assert replies[2] == {"id": 2, "text": "text in en"}


def test_a_fixed_language_wins_over_the_expected_one(tmp_path):
    _, replies = _run(
        tmp_path, _ask(1, _clip(tmp_path, "a", "heard:es")), extra=("--language", "fr", *LANGS)
    )
    assert replies[1] == {"id": 1, "text": "text in fr"}
