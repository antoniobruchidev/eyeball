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
