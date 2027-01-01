import json
import multiprocessing
from pathlib import Path

import pytest

from eyeball import termlock


def test_set_then_verify(tmp_path):
    pw = termlock.PasswordFile(tmp_path / "terminal_password")
    pw.set("correct horse")
    assert pw.verify("correct horse") and not pw.verify("wrong horse!")


def test_file_is_0600_and_holds_no_plaintext(tmp_path):
    p = tmp_path / "terminal_password"
    termlock.PasswordFile(p).set("correct horse")
    assert p.stat().st_mode & 0o777 == 0o600
    assert "correct horse" not in p.read_text()


def test_short_password_refused(tmp_path):
    with pytest.raises(ValueError):
        termlock.PasswordFile(tmp_path / "f").set("seven77")


def test_unset_never_verifies(tmp_path):
    pw = termlock.PasswordFile(tmp_path / "f")
    assert not pw.is_set() and not pw.verify("") and pw.stamp() is None


def test_reset_changes_stamp_and_clear_removes(tmp_path):
    pw = termlock.PasswordFile(tmp_path / "f")
    pw.set("first password")
    s1 = pw.stamp()
    pw.set("first password")
    assert pw.stamp() != s1  # new salt
    assert pw.clear() and not pw.is_set()
    assert not pw.clear()


def test_config_dir_honours_xdg(tmp_path):
    assert termlock.config_dir({"XDG_CONFIG_HOME": str(tmp_path)}) == tmp_path / "eyeball"
    assert termlock.config_dir({}, home=tmp_path) == tmp_path / ".config" / "eyeball"


def test_password_dir_created_0700(tmp_path):
    p = tmp_path / "new" / "terminal_password"
    termlock.PasswordFile(p).set("correct horse")
    assert p.parent.stat().st_mode & 0o777 == 0o700


def test_verify_false_on_corrupt_or_foreign_file(tmp_path):
    p = tmp_path / "terminal_password"
    for junk in ("md5$abc", "garbage", "scrypt$x$y$z$zz$zz"):
        p.write_text(junk + "\n")
        assert not termlock.PasswordFile(p).verify("anything")


# --- failure ledger ---


def test_five_failures_lock_out(tmp_path):
    led = termlock.FailureLedger(tmp_path / "terminal_failures.json")
    for _ in range(4):
        led.record_failure("s:d")
    assert not led.is_locked_out("s:d") and led.remaining("s:d") == 1
    led.record_failure("s:d")
    assert led.is_locked_out("s:d")


def test_success_resets_and_clear_unlocks(tmp_path):
    led = termlock.FailureLedger(tmp_path / "f.json")
    for _ in range(3):
        led.record_failure("s:d")
    led.record_success("s:d")
    assert led.remaining("s:d") == 5
    for _ in range(5):
        led.record_failure("s:d")
    assert led.is_locked_out("s:d")
    led.clear("s:d")
    assert not led.is_locked_out("s:d")


def test_global_block_rolls_off_after_an_hour(tmp_path):
    now = [1000.0]
    led = termlock.FailureLedger(tmp_path / "f.json", clock=lambda: now[0])
    for i in range(21):
        led.record_failure(f"s:d{i}")
    assert led.globally_blocked()
    now[0] += 3601
    assert not led.globally_blocked()


def test_twenty_failures_do_not_block_globally(tmp_path):
    led = termlock.FailureLedger(tmp_path / "f.json")
    for i in range(20):
        led.record_failure(f"s:d{i}")
    assert not led.globally_blocked()


def test_survives_a_new_instance(tmp_path):
    p = tmp_path / "f.json"
    for _ in range(5):
        termlock.FailureLedger(p).record_failure("s:d")
    assert termlock.FailureLedger(p).is_locked_out("s:d")
    assert p.stat().st_mode & 0o777 == 0o600


def test_ledger_dir_created_0700(tmp_path):
    p = tmp_path / "new" / "f.json"
    termlock.FailureLedger(p).record_failure("s:d")
    assert p.parent.stat().st_mode & 0o777 == 0o700


def _fail_thrice(args):
    path, key = args
    led = termlock.FailureLedger(Path(path))
    for _ in range(3):
        led.record_failure(key)


def test_concurrent_record_failure_counts_all(tmp_path):
    p = tmp_path / "f.json"
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(8) as pool:
        pool.map(_fail_thrice, [(str(p), f"s:d{i}") for i in range(8)])
    assert len(json.loads(p.read_text())["failures"]) == 24


def test_corrupt_file_is_treated_as_blocked_not_empty(tmp_path):
    p = tmp_path / "f.json"
    p.write_text("{nope")
    assert termlock.FailureLedger(p).globally_blocked()


def test_corrupt_file_locks_out_every_key(tmp_path):
    p = tmp_path / "f.json"
    p.write_text("{nope")
    led = termlock.FailureLedger(p)
    assert led.is_locked_out("s:d") and led.is_locked_out("other:x")
    assert led.remaining("s:d") == 0


def test_corrupt_file_not_overwritten_by_writes(tmp_path):
    p = tmp_path / "f.json"
    p.write_text("{nope")
    led = termlock.FailureLedger(p)
    led.record_failure("s:d")
    led.record_success("s:d")
    led.clear("s:d")
    assert p.read_text() == "{nope"
    assert led.globally_blocked() and led.is_locked_out("s:d")


def test_corrupt_file_logged_once(tmp_path, caplog):
    p = tmp_path / "f.json"
    p.write_text("[1]")
    led = termlock.FailureLedger(p)
    with caplog.at_level("ERROR", logger="eyeball"):
        led.globally_blocked()
        led.is_locked_out("s:d")
    assert len(caplog.records) == 1


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def _book(tmp_path, clock=None):
    pw = termlock.PasswordFile(tmp_path / "terminal_password")
    pw.set("correct horse")
    clock = clock or _Clock()
    return pw, clock, termlock.UnlockBook(pw, clock=clock)


def test_issue_then_valid_for_same_device_only(tmp_path):
    _, _, book = _book(tmp_path)
    tok = book.issue("dev1")
    assert book.valid(tok, "dev1")
    assert not book.valid(None, "dev1")
    assert not book.valid("nope", "dev1")


def test_token_shown_by_another_device_is_burned(tmp_path):
    _, _, book = _book(tmp_path)
    tok = book.issue("dev1")
    assert not book.valid(tok, "dev2")
    assert not book.valid(tok, "dev1")


def test_touch_does_not_revive_an_idle_expired_token(tmp_path):
    _, clock, book = _book(tmp_path)
    tok = book.issue("d")
    clock.now = 601
    book.touch(tok)
    clock.now = 602
    assert not book.valid(tok, "d")


def test_terminal_lock_bundles_one_of_each_and_keys_by_server(tmp_path):
    lock = termlock.TerminalLock(tmp_path, "srv")
    assert lock.key("d1") == "srv:d1"
    assert lock.password.path.parent == tmp_path
    assert lock.ledger.path.parent == tmp_path


def test_idle_expiry_after_600s_but_touch_extends(tmp_path):
    _, clock, book = _book(tmp_path)
    tok = book.issue("d")
    clock.now = 599
    assert book.valid(tok, "d")
    book.touch(tok)
    clock.now = 1100
    assert book.valid(tok, "d")
    clock.now = 1201
    assert not book.valid(tok, "d")


def test_revoke_only_that_token(tmp_path):
    _, _, book = _book(tmp_path)
    a, b = book.issue("d"), book.issue("d")
    book.revoke(a)
    assert not book.valid(a, "d") and book.valid(b, "d")


def test_revoke_device_ends_all_its_tokens(tmp_path):
    _, _, book = _book(tmp_path)
    a, b, c = book.issue("d"), book.issue("d"), book.issue("e")
    book.revoke_device("d")
    assert not book.valid(a, "d") and not book.valid(b, "d")
    assert book.valid(c, "e")


def test_revoke_all(tmp_path):
    _, _, book = _book(tmp_path)
    a, c = book.issue("d"), book.issue("e")
    calls = []
    book.watch(a, lambda: calls.append("a"))
    book.revoke_all()
    assert not book.valid(a, "d") and not book.valid(c, "e")
    assert calls == ["a"]


def test_password_change_revokes_tokens(tmp_path):
    pw, _, book = _book(tmp_path)
    tok = book.issue("d")
    calls = []
    book.watch(tok, lambda: calls.append(1))
    pw.set("another horse")
    assert not book.valid(tok, "d")
    assert not book.valid(tok, "d")
    assert calls == [1]


def test_password_clear_revokes_tokens(tmp_path):
    pw, _, book = _book(tmp_path)
    tok = book.issue("d")
    pw.clear()
    assert not book.valid(tok, "d")


def test_sweep_fires_closers_for_expired(tmp_path):
    _, clock, book = _book(tmp_path)
    tok = book.issue("d")
    calls = []
    book.watch(tok, lambda: calls.append(1))
    book.sweep()
    assert calls == []
    clock.now = 601
    book.sweep()
    book.sweep()
    assert calls == [1]


def test_sweep_catches_password_change_without_a_request(tmp_path):
    pw, _, book = _book(tmp_path)
    tok = book.issue("d")
    calls = []
    book.watch(tok, lambda: calls.append(1))
    pw.set("another horse")
    book.sweep()
    assert calls == [1]


def test_unwatch_prevents_the_closer(tmp_path):
    _, _, book = _book(tmp_path)
    tok = book.issue("d")
    calls = []
    unwatch = book.watch(tok, lambda: calls.append(1))
    unwatch()
    book.revoke(tok)
    assert calls == []


def test_watch_on_ended_token_closes_immediately(tmp_path):
    _, _, book = _book(tmp_path)
    calls = []
    book.watch("gone", lambda: calls.append(1))
    assert calls == [1]


def test_failing_closer_does_not_stop_others_and_is_logged(tmp_path, caplog):
    _, _, book = _book(tmp_path)
    tok = book.issue("d")
    calls = []

    def boom():
        raise RuntimeError("socket gone")

    book.watch(tok, boom)
    book.watch(tok, lambda: calls.append(1))
    with caplog.at_level("ERROR", logger="eyeball"):
        book.revoke(tok)
    assert calls == [1]
    assert "socket gone" in caplog.text or "closer" in caplog.text


def test_closers_run_outside_the_lock(tmp_path):
    _, _, book = _book(tmp_path)
    tok = book.issue("d")
    seen = []
    book.watch(tok, lambda: seen.append(book.valid(tok, "d")))  # re-enters the book
    book.revoke(tok)
    assert seen == [False]


def _timed(tmp_path):
    pw, clock, _ = _book(tmp_path)
    times = termlock.LockTimes(tmp_path / "terminal_lock.json")
    return clock, times, termlock.UnlockBook(pw, times=times, clock=clock)


def test_a_longer_unlock_lasts_eight_hours_without_activity(tmp_path):
    clock, times, book = _timed(tmp_path)
    times.set_long(True)
    tok = book.issue("d")
    clock.now = 8 * 3600
    assert book.valid(tok, "d")
    clock.now += 1
    assert not book.valid(tok, "d")


def test_turning_the_longer_unlock_off_holds_for_open_unlocks_too(tmp_path):
    clock, times, book = _timed(tmp_path)
    times.set_long(True)
    tok = book.issue("d")
    ended = []
    book.watch(tok, lambda: ended.append(True))
    clock.now = 601
    times.set_long(False)
    assert not book.touch(tok)
    book.sweep()
    assert ended == [True]


def test_what_a_client_is_told_about_the_times(tmp_path):
    times = termlock.LockTimes(tmp_path / "new" / "terminal_lock.json")
    assert times.told() == {"expires_in": 600, "hidden_seconds": 30, "background_seconds": 0}
    times.set_long(True)
    assert times.told() == {"expires_in": 28800, "hidden_seconds": None, "background_seconds": 1800}
    assert times.path.stat().st_mode & 0o777 == 0o600
    assert termlock.LockTimes(times.path).is_long()  # every server of the host


@pytest.mark.parametrize("text", ["", "{", "[]", "{}", '{"long": "yes"}', '{"long": 1}', b"\xff"])
def test_a_times_file_that_is_not_understood_is_the_short_time(tmp_path, text):
    path = tmp_path / "terminal_lock.json"
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    assert not termlock.LockTimes(path).is_long()


def test_turning_the_longer_unlock_on_leaves_the_open_unlocks_as_they_are(tmp_path):
    clock, times, book = _timed(tmp_path)
    other, own = book.issue("other"), book.issue("own")
    times.set_long(True)
    book.lengthen(own)
    clock.now = 601
    assert not book.valid(other, "other")
    assert book.valid(own, "own")
    times.set_long(False)
    assert not book.valid(own, "own")


def test_live_says_whether_a_token_holds_and_counts_as_no_use(tmp_path):
    _, clock, book = _book(tmp_path)
    tok = book.issue("d")
    clock.now = 400
    assert book.live(tok) and not book.live("nope")
    clock.now = 601
    assert not book.live(tok)


@pytest.mark.parametrize("answer", [
    b"\x1b[?1;2c", b"\x1b[>0;276;0c", b"\x1b[24;80R", b"\x1b[0n", b"\x1b[?2026;2$y", b"\x1b[?0u", b"\x1b[8;24;80t",
    b"\x1b[I", b"\x1b[O", b"\x1b]11;rgb:1212/1414/1a1a\x1b\\", b"\x1b]10;rgb:0/0/0\x07", b"\x1bP1$r0m\x1b\\",
    b"\x1b[?1;2c\x1b[24;80R",
])
def test_what_a_terminal_answers_by_itself_is_not_typing(answer):
    assert not termlock.typed_by_someone(answer)


@pytest.mark.parametrize("keys", [
    b"a", b"\r", b"\x1b", b"\x1b[A", b"\x1bOA", b"\x1b[1;5C", b"\x1b[3~", b"\x1b[97u", b"\x1b[<0;3;4M", b"ls\x1b[24;80R",
    b"\x1b[200~c\x1b[201~", b"\x1bc", b"\x1b[Z",
])
def test_keys_are_typing(keys):
    assert termlock.typed_by_someone(keys)
