import pytest

from eyeball import voice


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
