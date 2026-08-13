from pathlib import Path

from eyeball import cli, config, store


def test_digest_exits_zero_with_no_eyeball_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["digest"]) == 0
    assert capsys.readouterr().out == ""


def test_digest_exits_zero_with_a_corrupt_db(tmp_path, monkeypatch, capsys):
    d = tmp_path / ".eyeball"
    d.mkdir()
    config.db_path(d).write_text("this is not a database")
    monkeypatch.chdir(tmp_path)
    assert cli.main(["digest"]) == 0


def test_digest_prints_outstanding_tasks(tmp_path, monkeypatch, capsys):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    conn = store.connect(config.db_path(d))
    store.create_task(conn, title="Cart badge", path="/cart", what_to_check="w")
    conn.close()
    monkeypatch.chdir(tmp_path)
    assert cli.main(["digest"]) == 0
    assert "Cart badge" in capsys.readouterr().out


def test_unknown_command_returns_nonzero(capsys):
    assert cli.main(["nonsense"]) != 0
