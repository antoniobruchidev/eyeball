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
