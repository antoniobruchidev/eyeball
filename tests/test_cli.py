import gc
import socket
import warnings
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


def test_serve_reports_a_real_port_conflict(tmp_path, monkeypatch, capsys):
    """Bind the port ourselves so the real uvicorn hits a genuine OSError at
    startup. A mock of uvicorn.run would prove nothing here — the whole
    point is that real uvicorn swallows the OSError itself and calls
    sys.exit(3) rather than letting it propagate, so cmd_serve must catch
    that SystemExit, not an OSError, to report the conflict.
    """
    d = tmp_path / ".eyeball"
    d.mkdir()
    monkeypatch.chdir(tmp_path)

    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    port = blocker.getsockname()[1]
    try:
        rc = cli.main(["serve", "--port", str(port)])
    finally:
        blocker.close()

    assert rc == 1
    err = capsys.readouterr().err
    assert str(port) in err


def test_serve_reports_which_port_conflicted(tmp_path, monkeypatch, capsys):
    import socket

    from eyeball import config, store

    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    monkeypatch.chdir(tmp_path)

    # Bind the preview port for real. Mocking uvicorn would prove nothing —
    # the whole reason this code catches SystemExit is that real uvicorn
    # does not raise the OSError we might expect.
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen(1)
    preview_port = taken.getsockname()[1]
    try:
        free = socket.socket()
        free.bind(("127.0.0.1", 0))
        dashboard_port = free.getsockname()[1]
        free.close()

        code = cli.main(
            ["serve", "--port", str(dashboard_port),
             "--preview-port", str(preview_port)]
        )
        assert code == 1
        out = capsys.readouterr()
        assert str(preview_port) in (out.out + out.err)
    finally:
        taken.close()


def test_serve_accepts_a_preview_port_override(tmp_path, monkeypatch):
    from eyeball import config, store

    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    config.save(d, {"preview_port": 7999})
    monkeypatch.chdir(tmp_path)
    parser = cli._build_parser()
    args = parser.parse_args(["serve", "--preview-port", "8123"])
    assert args.preview_port == 8123


def test_connect_does_not_leak_a_connection_on_a_corrupt_db(tmp_path):
    """Regression test for the ResourceWarning fixed alongside Task 12: a
    PRAGMA failure during connect() must close the Connection it opened
    rather than leaking it until GC finalizes it.
    """
    db = tmp_path / "db.sqlite"
    db.write_text("this is not a database")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            store.connect(db)
        except Exception:
            pass
        gc.collect()

    assert not any(
        issubclass(w.category, ResourceWarning) for w in caught
    ), [str(w.message) for w in caught]
