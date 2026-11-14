import pytest

from eyeball import replies


def test_prose_code_prose():
    md = "I renamed it.\n\n```python\ndef f():\n    return 1\n```\n\nTests pass."
    assert replies.segments(md) == [
        {"kind": "speak", "text": "I renamed it."},
        {"kind": "code", "n": 1, "lang": "python", "text": "def f():\n    return 1"},
        {"kind": "speak", "text": "Tests pass."},
    ]


def test_two_code_blocks_in_a_row_are_two_stops():
    md = "Run:\n\n```bash\na\n```\n\n```bash\nb\n```"
    kinds = [(s["kind"], s.get("n")) for s in replies.segments(md)]
    assert kinds == [("speak", None), ("code", 1), ("code", 2)]


def test_a_table_is_its_own_stop_with_its_source():
    md = "Results:\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\nDone."
    segs = replies.segments(md)
    assert segs[1] == {"kind": "table", "n": 1, "text": "| a | b |\n|---|---|\n| 1 | 2 |"}
    assert segs[2] == {"kind": "speak", "text": "Done."}


def test_a_table_without_leading_pipes_is_still_a_table():
    md = "a | b\n--|--\n1 | 2"
    assert replies.segments(md)[0]["kind"] == "table"


def test_inline_code_is_read_with_separators_as_spaces():
    assert replies.segments("Call `load_server` and `run-all` now.") == [
        {"kind": "speak", "text": "Call load server and run all now.", "language": "en"}
    ]


def test_a_path_is_read_as_its_file_name():
    assert replies.segments("I edited `src/eyeball/config.py` and tests/test_config.py.") == [
        {"kind": "speak", "text": "I edited config dot py and test_config dot py."}
    ]


def test_links_keep_their_text_and_formatting_is_dropped():
    assert replies.segments("See **the [docs](https://x.y/z)** _now_.") == [
        {"kind": "speak", "text": "See the docs now.", "language": "en"}
    ]


def test_headings_and_list_items_become_sentences_in_order():
    md = "## Summary\n\n- renamed the function\n- updated callers\n\nAll good."
    assert replies.segments(md) == [
        {"kind": "speak", "text": "Summary."},
        {"kind": "speak", "text": "renamed the function."},
        {"kind": "speak", "text": "updated callers."},
        {"kind": "speak", "text": "All good."},
    ]


def test_a_fence_inside_a_list_item_is_still_a_code_stop():
    md = "1. Run this:\n\n   ```bash\n   uv run pytest\n   ```\n\n2. Then commit."
    kinds = [s["kind"] for s in replies.segments(md)]
    assert kinds == ["speak", "code", "speak"]


def test_a_tilde_fence_and_an_indented_block_are_code():
    md = "~~~\nx = 1\n~~~\n\nThen:\n\n    y = 2\n"
    segs = replies.segments(md)
    assert segs[0] == {"kind": "code", "n": 1, "lang": "", "text": "x = 1"}
    assert segs[2] == {"kind": "code", "n": 2, "lang": "", "text": "y = 2"}


def test_only_a_code_block():
    assert replies.segments("```\nls\n```") == [{"kind": "code", "n": 1, "lang": "", "text": "ls"}]


@pytest.mark.parametrize("md", ["", "   \n\n  "])
def test_empty_input_has_no_segments(md):
    assert replies.segments(md) == []


def test_html_tags_are_dropped_and_comparisons_kept():
    assert replies.segments("Hello <b>world</b>.") == [{"kind": "speak", "text": "Hello world."}]
    assert replies.segments("Use a < b when x > 2.") == [{"kind": "speak", "text": "Use a < b when x > 2."}]


def test_known_html_tags_with_attributes_are_dropped():
    md = 'Hello <b>world</b> and <span class="x">this</span>.<br/>'
    assert replies.segments(md) == [{"kind": "speak", "text": "Hello world and this.", "language": "en"}]


@pytest.mark.parametrize("md", [
    "if a<b and c>d",
    "Use List<String> here.",
    "Set <y> to 3.",
])
def test_angle_brackets_that_are_not_known_tags_stay_as_text(md):
    assert replies.segments(md) == [{"kind": "speak", "text": md}]


def test_a_long_bullet_list_is_one_segment_per_item():
    items = [f"item number {i} is done" for i in range(50)]
    segs = replies.segments("\n".join(f"- {t}" for t in items))
    assert len(segs) == 50
    assert [s["text"] for s in segs] == [t + "." for t in items]


def test_nested_list_items_stay_with_their_top_level_item():
    segs = replies.segments("- parent\n  - child one\n  - child two\n- second")
    assert [s["text"] for s in segs] == ["parent. child one. child two.", "second."]


def test_a_long_paragraph_splits_at_sentence_ends():
    sentence = "This sentence is exactly fifty characters long ok."
    md = " ".join([sentence] * 100)
    segs = replies.segments(md)
    assert len(segs) > 1
    assert all(len(s["text"]) <= 1500 for s in segs)
    assert " ".join(s["text"] for s in segs) == md
    assert all(s["text"].endswith("ok.") for s in segs)


def test_one_enormous_sentence_hard_splits_at_a_space():
    md = " ".join(["word"] * 1000)
    segs = replies.segments(md)
    assert all(len(s["text"]) <= 1500 for s in segs)
    assert " ".join(s["text"] for s in segs) == md


@pytest.mark.parametrize("text,spoken", [
    ("Open /home/user/app/main.py now.", "Open main dot py now."),
    ("Open ~/proj/x.py now.", "Open x dot py now."),
    ("Open `/etc/eyeball/config.json` now.", "Open config dot json now."),
    ("See https://x.y/z/index.html for it.", "See https://x.y/z/index.html for it."),
])
def test_absolute_and_home_paths_are_read_as_their_file_name(text, spoken):
    got = replies.segments(text)
    assert [{k: v for k, v in s.items() if k != "language"} for s in got] == [
        {"kind": "speak", "text": spoken}]


def test_a_pathological_path_run_segments_quickly():
    import time
    start = time.perf_counter()
    replies.segments("a/" * 30000 + "x")
    assert time.perf_counter() - start < 1.0


@pytest.mark.parametrize("sep", ["\x0c", " ", "\x1c", "\x85"])
def test_odd_line_separators_do_not_shift_table_lines(sep):
    md = f"intro{sep}text\n\n| a | b |\n|---|---|\n| 1 | 2 |"
    segs = replies.segments(md)
    table = [s for s in segs if s["kind"] == "table"][0]
    assert table["text"] == "| a | b |\n|---|---|\n| 1 | 2 |"


def test_segments_tag_speak_language():
    md = "Ho aggiornato il file e adesso i test passano tutti.\n\n```python\nx = 1\n```"
    segs = replies.segments(md)
    assert segs[0]["language"] == "it"
    assert segs[1]["lang"] == "python" and "language" not in segs[1]
