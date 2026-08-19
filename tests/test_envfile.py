import pytest

from eyeball import envfile

SAMPLE = """\
# Database
DB_HOST=localhost
DB_PORT=5432

# Secrets — do not commit
export API_KEY="s3cr3t value"
EMPTY=
QUOTED='single'
"""


def test_parse_finds_every_assignment():
    keys = [e.key for e in envfile.parse(SAMPLE)]

    assert keys == ["DB_HOST", "DB_PORT", "API_KEY", "EMPTY", "QUOTED"]


def test_parse_unwraps_quotes_and_records_the_style():
    by_key = {e.key: e for e in envfile.parse(SAMPLE)}

    assert by_key["API_KEY"].value == "s3cr3t value"
    assert by_key["API_KEY"].quote == '"'
    assert by_key["API_KEY"].export is True
    assert by_key["QUOTED"].value == "single"
    assert by_key["QUOTED"].quote == "'"
    assert by_key["EMPTY"].value == ""
    assert by_key["DB_HOST"].export is False


def test_an_edit_leaves_every_other_line_byte_identical():
    """The whole point: your file is yours, we touch one line."""
    after = envfile.set_value(SAMPLE, "DB_PORT", "6543")

    before_lines = SAMPLE.splitlines()
    after_lines = after.splitlines()
    assert len(before_lines) == len(after_lines)
    for index, (was, now) in enumerate(zip(before_lines, after_lines)):
        if index == 2:
            assert now == "DB_PORT=6543"
        else:
            assert now == was, f"line {index} changed: {was!r} -> {now!r}"


def test_an_export_prefix_survives_an_edit():
    after = envfile.set_value(SAMPLE, "API_KEY", "new secret")

    assert 'export API_KEY="new secret"' in after


def test_a_single_quoted_value_keeps_its_style():
    after = envfile.set_value(SAMPLE, "QUOTED", "still single")

    assert "QUOTED='still single'" in after


def test_a_value_is_quoted_only_when_it_has_to_be():
    assert "DB_HOST=example.test" in envfile.set_value(SAMPLE, "DB_HOST", "example.test")
    assert 'DB_HOST="two words"' in envfile.set_value(SAMPLE, "DB_HOST", "two words")
    assert 'DB_HOST="has#hash"' in envfile.set_value(SAMPLE, "DB_HOST", "has#hash")


def test_a_double_quote_inside_a_value_is_escaped():
    after = envfile.set_value(SAMPLE, "DB_HOST", 'say "hi"')

    assert r'DB_HOST="say \"hi\""' in after
    assert envfile.parse(after)[0].value == 'say "hi"'


def test_setting_an_absent_key_appends_it():
    after = envfile.set_value(SAMPLE, "NEW_KEY", "value")

    assert after.startswith(SAMPLE)
    assert after.rstrip().endswith("NEW_KEY=value")


def test_appending_to_a_file_with_no_trailing_newline_does_not_join_lines():
    after = envfile.set_value("A=1", "B", "2")

    assert after.splitlines() == ["A=1", "B=2"]


def test_removing_a_key_drops_exactly_its_line():
    after = envfile.remove(SAMPLE, "DB_PORT")

    assert "DB_PORT" not in after
    assert "# Database" in after
    assert len(after.splitlines()) == len(SAMPLE.splitlines()) - 1


def test_removing_an_absent_key_is_an_error():
    with pytest.raises(KeyError):
        envfile.remove(SAMPLE, "NOPE")


MULTILINE = """\
BEFORE=1
PRIVATE_KEY="-----BEGIN KEY-----
abc
-----END KEY-----"
AFTER=2
"""


def test_a_multiline_value_is_reported_but_not_editable():
    """A line-based writer cannot touch this safely, so it says so."""
    by_key = {e.key: e for e in envfile.parse(MULTILINE)}

    assert by_key["PRIVATE_KEY"].editable is False
    assert "multiple lines" in by_key["PRIVATE_KEY"].reason
    assert by_key["BEFORE"].editable is True
    assert by_key["AFTER"].editable is True, "parsing resumed after the block"


def test_editing_around_a_multiline_value_leaves_it_byte_identical():
    after = envfile.set_value(MULTILINE, "AFTER", "3")

    assert '-----BEGIN KEY-----\nabc\n-----END KEY-----"' in after
    assert after.splitlines()[0] == "BEFORE=1"


def test_a_multiline_value_cannot_be_written_or_removed():
    with pytest.raises(ValueError):
        envfile.set_value(MULTILINE, "PRIVATE_KEY", "nope")
    with pytest.raises(ValueError):
        envfile.remove(MULTILINE, "PRIVATE_KEY")


@pytest.mark.parametrize(
    "key", ["1BAD", "has space", "has=equals", "", "a\nb", "FOO\n"]
)
def test_an_unusable_key_is_refused(key):
    with pytest.raises(ValueError):
        envfile.set_value(SAMPLE, key, "x")


def test_a_newline_in_a_value_is_refused_rather_than_escaped():
    with pytest.raises(ValueError):
        envfile.set_value(SAMPLE, "DB_HOST", "one\ntwo")


@pytest.mark.parametrize(
    "separator",
    ["\r", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", " ", " "],
    ids=["CR", "VT", "FF", "FS", "GS", "RS", "NEL", "LS", "PS"],
)
def test_every_line_separator_splitlines_knows_about_is_refused(separator):
    """The guard must name the same set `str.splitlines()` splits on.

    `_check` used to reject only `"\\n"`, but every line operation in this
    module goes through `splitlines()`, which splits on the full Unicode
    set — and `path.read_text()`'s universal-newline handling turns a lone
    `\\r` into `\\n` on the way back in. A value containing any of these
    survives the old guard, then gets split into two lines the next time
    anything in this module rewrites the file.
    """
    with pytest.raises(ValueError):
        envfile.set_value(SAMPLE, "DB_HOST", f"one{separator}INJECTED=pwned")


def test_an_empty_value_is_still_legal():
    """The one case `splitlines()` disagrees with "one line": `"".splitlines()`
    is `[]`, not `[""]` — the guard must special-case it rather than reject
    every empty value."""
    after = envfile.set_value(SAMPLE, "DB_HOST", "")

    assert "DB_HOST=\n" in after


def test_the_last_occurrence_is_the_one_edited():
    """It is the value the process ends up with, so it is the one that matters."""
    text = "DUPE=first\nDUPE=second\n"

    after = envfile.set_value(text, "DUPE", "third")

    assert after.splitlines() == ["DUPE=first", "DUPE=third"]


def test_every_occurrence_but_the_last_is_marked_not_editable():
    """A .env may legitimately assign the same key twice, and `set_value`
    deliberately targets the last one (see the test above) — a loader
    leaves that value in the environment. Nothing told the reader which
    row was live, so a modal rendered two identical-looking rows and
    editing the first silently rewrote the second. Marking every earlier
    occurrence not editable, the same way a multi-line value already is,
    makes the honest thing the default.
    """
    entries = envfile.parse("DUPE=first\nDUPE=second\nDUPE=third\n")

    assert [e.editable for e in entries] == [False, False, True]
    assert "overrides" in entries[0].reason
    assert "overrides" in entries[1].reason
    assert entries[2].reason == ""


def test_a_non_duplicated_key_is_unaffected_by_the_duplicate_check():
    entries = envfile.parse("DUPE=first\nDUPE=second\nSOLO=only\n")

    by_key = {e.key: e for e in entries}
    assert by_key["SOLO"].editable is True
    assert by_key["SOLO"].reason == ""


def test_parse_ignores_lines_that_are_not_assignments():
    assert envfile.parse("# just a comment\n\n   \nnot an assignment\n") == []


def test_an_inline_comment_on_an_unquoted_value_survives_an_edit():
    text = "DB_HOST=localhost # local dev only\n"

    after = envfile.set_value(text, "DB_HOST", "otherhost")

    assert after == "DB_HOST=otherhost # local dev only\n"


def test_an_inline_comment_on_a_quoted_value_survives_an_edit():
    text = 'API_KEY="s3cr3t"  # rotate quarterly\n'

    after = envfile.set_value(text, "API_KEY", "new secret")

    assert after == 'API_KEY="new secret"  # rotate quarterly\n'


def test_editing_a_line_with_no_comment_appends_nothing():
    after = envfile.set_value(SAMPLE, "DB_PORT", "6543")

    assert "DB_PORT=6543\n" in after
    assert "DB_PORT=6543 " not in after


def test_parse_set_value_parse_round_trips_the_comment():
    text = "DB_HOST=localhost # local dev only\n"

    after = envfile.set_value(text, "DB_HOST", "otherhost")
    entry = envfile.parse(after)[0]

    assert entry.value == "otherhost"
    assert entry.comment == " # local dev only"


CRLF = "# windows-authored env\r\nFOO=one\r\nBAR=two\r\n"


def test_a_crlf_file_keeps_crlf_on_every_untouched_line():
    """The opposite of `set_value`'s central promise would be every line
    ending rewritten by a single-key edit: `read_text()` normalises
    `\\r\\n` to `\\n`, `splitlines()` drops the terminator, and
    `"\\n".join(...)` used to write LF back everywhere, even on lines the
    edit never touched."""
    after = envfile.set_value(CRLF, "FOO", "changed")

    assert after == "# windows-authored env\r\nFOO=changed\r\nBAR=two\r\n"


def test_a_crlf_file_keeps_crlf_when_appending_a_new_key():
    after = envfile.set_value(CRLF, "NEW", "1")

    assert after == CRLF + "NEW=1\r\n"


def test_a_crlf_file_keeps_crlf_after_removing_a_key():
    after = envfile.remove(CRLF, "FOO")

    assert after == "# windows-authored env\r\nBAR=two\r\n"


NO_TRAILING_NEWLINE = "FOO=one\nBAR=two"


def test_editing_a_file_with_no_trailing_newline_does_not_add_one():
    after = envfile.set_value(NO_TRAILING_NEWLINE, "BAR", "changed")

    assert after == "FOO=one\nBAR=changed"


def test_appending_gives_the_previous_last_line_a_terminator_first():
    """The old last line had none; the new file has two lines, so the old
    last line must gain the terminator it was missing rather than being
    glued to the new one."""
    after = envfile.set_value(NO_TRAILING_NEWLINE, "NEW", "1")

    assert after == "FOO=one\nBAR=two\nNEW=1\n"
