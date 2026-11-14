import json
import os
import stat
import tempfile
import threading
import time

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}

SAMPLE = """\
# Database
DB_HOST=localhost
DB_PORT=5432
"""


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    (d / "services.json").write_text(json.dumps({"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": ".env"},
    ]}))
    return d


@pytest.fixture
def env_path(eyeball_dir):
    return eyeball_dir.parent / ".env"


@pytest.fixture
def client(eyeball_dir):
    return TestClient(api.create_app(eyeball_dir), headers=DASHBOARD)


def read(client):
    return client.get("/api/services/web/env").json()


def test_a_missing_file_reports_absent_rather_than_failing(client, env_path):
    body = read(client)

    assert body["exists"] is False
    assert body["revision"] == api.ENV_ABSENT
    assert body["entries"] == []
    assert body["path"] == str(env_path.resolve())


def test_an_existing_file_is_listed(client, env_path):
    env_path.write_text(SAMPLE)

    body = read(client)

    assert body["exists"] is True
    assert [e["key"] for e in body["entries"]] == ["DB_HOST", "DB_PORT"]
    assert body["entries"][0]["value"] == "localhost"
    assert body["entries"][0]["editable"] is True
    assert [e["line"] for e in body["entries"]] == [1, 2]


def test_a_duplicate_key_reports_only_the_last_occurrence_as_editable(
    client, env_path
):
    """Two rows that render identically must not both look editable — the
    client needs a way to key rows by something unique (`line`), and a way
    to know only one of them is live."""
    env_path.write_text("DUPE=first\nDUPE=second\n")

    body = read(client)

    assert [e["editable"] for e in body["entries"]] == [False, True]
    assert "overrides" in body["entries"][0]["reason"]
    assert [e["line"] for e in body["entries"]] == [0, 1]


def test_a_write_touches_only_its_own_line(client, env_path):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    response = client.put("/api/services/web/env", json={
        "revision": revision, "key": "DB_PORT", "value": "6543"})

    assert response.status_code == 200
    assert env_path.read_text() == SAMPLE.replace("5432", "6543")
    assert response.json()["revision"] != revision


def test_the_first_write_creates_the_file(client, env_path):
    assert not env_path.exists()

    response = client.put("/api/services/web/env", json={
        "revision": api.ENV_ABSENT, "key": "NEW", "value": "1"})

    assert response.status_code == 200
    assert env_path.read_text() == "NEW=1\n"


def test_two_tabs_cannot_both_create_the_file(client, env_path):
    """Both opened an empty modal, so both hold the absent sentinel."""
    first = client.put("/api/services/web/env", json={
        "revision": api.ENV_ABSENT, "key": "A", "value": "1"})
    second = client.put("/api/services/web/env", json={
        "revision": api.ENV_ABSENT, "key": "B", "value": "2"})

    assert first.status_code == 200
    assert second.status_code == 409
    assert env_path.read_text() == "A=1\n", "the second write clobbered the first"


def test_a_stale_write_is_refused_and_shows_what_is_there_now(client, env_path):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]
    env_path.write_text(SAMPLE + "ADDED_ELSEWHERE=1\n")

    response = client.put("/api/services/web/env", json={
        "revision": revision, "key": "DB_HOST", "value": "clobber"})

    assert response.status_code == 409
    assert "ADDED_ELSEWHERE" in [e["key"] for e in response.json()["detail"]["entries"]]
    assert "clobber" not in env_path.read_text()


def test_deleting_drops_one_key(client, env_path):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    response = client.delete(f"/api/services/web/env/DB_PORT?revision={revision}")

    assert response.status_code == 200
    assert "DB_PORT" not in env_path.read_text()
    assert "# Database" in env_path.read_text()


def test_deleting_an_absent_key_is_a_404(client, env_path):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    response = client.delete(f"/api/services/web/env/NOPE?revision={revision}")

    assert response.status_code == 404


def test_a_stale_delete_is_refused(client, env_path):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]
    env_path.write_text(SAMPLE + "LATER=1\n")

    response = client.delete(f"/api/services/web/env/DB_PORT?revision={revision}")

    assert response.status_code == 409
    assert "DB_PORT" in env_path.read_text()


@pytest.mark.parametrize("key", ["1BAD", "has space", "a=b", "a\nb"])
def test_a_key_that_could_inject_a_line_is_refused(client, env_path, key):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    response = client.put("/api/services/web/env", json={
        "revision": revision, "key": key, "value": "x"})

    assert response.status_code == 400
    assert env_path.read_text() == SAMPLE


def test_a_newline_in_a_value_is_refused_rather_than_escaped(client, env_path):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    response = client.put("/api/services/web/env", json={
        "revision": revision, "key": "DB_HOST", "value": "one\ntwo"})

    assert response.status_code == 400
    assert env_path.read_text() == SAMPLE


@pytest.mark.parametrize("separator", ["\r", "\v", "\x85"], ids=["CR", "VT", "NEL"])
def test_a_lone_cr_or_other_line_separator_in_a_value_is_refused(
    client, env_path, separator
):
    """A bare `\\r` is not `"\\n"`, so the old guard (`"\\n" in value`) let
    it through. `path.read_text()`'s universal-newline handling then turns
    that `\\r` into a real `\\n` on the way back in — reproduced live: a PUT
    of `one\\rINJECTED=pwned` returned 200 and, on the next unrelated edit,
    `INJECTED=pwned` became a second exported line. Other Unicode line
    separators (`\\v`, `\\x85`, ...) take the same path through
    `splitlines()`, which is why they are refused here too, not just `\\r`.
    """
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    response = client.put("/api/services/web/env", json={
        "revision": revision, "key": "DB_HOST", "value": f"one{separator}INJECTED=pwned"})

    assert response.status_code == 400
    assert env_path.read_text() == SAMPLE


def test_the_body_cannot_name_a_file(client, env_path, tmp_path):
    """The invariant that survives these routes taking a body at all."""
    victim = tmp_path / "victim.env"
    victim.write_text("UNTOUCHED=1\n")
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    client.put("/api/services/web/env", json={
        "revision": revision, "key": "DB_HOST", "value": "x",
        "path": str(victim), "env_file": str(victim)})

    assert victim.read_text() == "UNTOUCHED=1\n"
    assert "x" in env_path.read_text(), "the declared file is the one written"


def test_an_unknown_service_is_a_404(client):
    assert client.get("/api/services/nope/env").status_code == 404


def test_the_undeclared_default_env_file_is_containment_checked_too(
    tmp_path, tmp_path_factory
):
    """Reproduced live: a service with no `env_file` and a `cwd` whose
    `.env` is a symlink out of the repo used to return 200 with the
    out-of-tree secret's contents — while declaring that same path as
    `env_file` was refused with a 400. `services.json` must now refuse to
    load at all, so the route never gets a chance to serve it.
    """
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    store.init_db(config.db_path(eyeball_dir))
    (tmp_path / "apps" / "other").mkdir(parents=True)
    outside = tmp_path_factory.mktemp("outside")
    (outside / ".env").write_text("SECRET=leaked\n")
    (tmp_path / "apps" / "other" / ".env").symlink_to(outside / ".env")
    (eyeball_dir / "services.json").write_text(json.dumps({"services": [
        {"name": "other", "cwd": "apps/other", "start": [{"cmd": "npm run dev"}]},
    ]}))
    client = TestClient(api.create_app(eyeball_dir), headers=DASHBOARD)

    response = client.get("/api/services/other/env")

    assert response.status_code == 400
    assert "SECRET" not in response.text
    assert "leaked" not in response.text


def test_every_env_route_requires_the_dashboard_header(eyeball_dir, env_path):
    env_path.write_text(SAMPLE)
    drive_by = TestClient(api.create_app(eyeball_dir))

    assert drive_by.get("/api/services/web/env").status_code == 403
    assert drive_by.put("/api/services/web/env", json={
        "revision": "x", "key": "A", "value": "1"}).status_code == 403
    assert drive_by.delete("/api/services/web/env/DB_HOST?revision=x").status_code == 403
    assert env_path.read_text() == SAMPLE


def test_an_existing_0600_file_keeps_its_mode_after_an_edit(client, env_path):
    """A `.env` holds secrets; a write must not widen who can read it."""
    env_path.write_text(SAMPLE)
    env_path.chmod(0o600)
    revision = read(client)["revision"]

    response = client.put("/api/services/web/env", json={
        "revision": revision, "key": "DB_PORT", "value": "6543"})

    assert response.status_code == 200
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600


def test_an_existing_0644_file_keeps_its_mode_too(client, env_path):
    """Pins that the write preserves whatever mode was already there rather
    than clamping everything to 0600 — the human's own choice wins."""
    env_path.write_text(SAMPLE)
    env_path.chmod(0o644)
    revision = read(client)["revision"]

    response = client.put("/api/services/web/env", json={
        "revision": revision, "key": "DB_PORT", "value": "6543"})

    assert response.status_code == 200
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o644


def test_a_newly_created_file_lands_at_0600(client, env_path):
    """Eyeball is creating a secrets file on the human's behalf, so the
    umask's usually-world-readable default is the wrong choice to make
    silently for them."""
    assert not env_path.exists()

    response = client.put("/api/services/web/env", json={
        "revision": api.ENV_ABSENT, "key": "NEW", "value": "1"})

    assert response.status_code == 200
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600


def test_the_temp_file_is_0600_from_the_instant_it_exists(client, env_path, monkeypatch):
    """Pins that the temp file is restrictive the moment it is created, not
    just after a later `chmod` catches up to it.

    `tempfile.mkstemp` bakes `0600` into the `open` call itself (via
    `O_CREAT | O_EXCL` and that mode), so there is never a window where the
    secrets sit on disk more permissively than the target ends up. Wraps
    `tempfile.mkstemp` to `os.fstat` the fd it hands back — capturing the
    mode before `_write_env_atomically` does anything content-dependent
    (the write, the later `chmod` to match the target) — so a regression to
    `Path.write_text`, which creates its temp file at the process umask
    instead, makes this fail. The target is chmod'd wider than `0600` so a
    real leak back to the umask would actually show up as a mismatch.
    """
    env_path.write_text(SAMPLE)
    env_path.chmod(0o644)
    revision = read(client)["revision"]

    captured_modes = []
    real_mkstemp = tempfile.mkstemp

    def spying_mkstemp(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        captured_modes.append(stat.S_IMODE(os.fstat(fd).st_mode))
        return fd, name

    monkeypatch.setattr(api.tempfile, "mkstemp", spying_mkstemp)

    response = client.put("/api/services/web/env", json={
        "revision": revision, "key": "DB_PORT", "value": "6543"})

    assert response.status_code == 200
    assert captured_modes == [0o600]


def test_concurrent_writes_from_the_same_revision_do_not_both_win(
    client, env_path, monkeypatch
):
    """Two threads racing the guard-then-write window must not both succeed.

    FastAPI dispatches sync routes to a threadpool, so two PUTs against the
    same repo genuinely run concurrently — this is not a theoretical race.
    A small sleep is monkeypatched into the write path (test-only) to widen
    the window deterministically, so the race triggers reliably rather than
    depending on scheduling luck. Without a lock held across the guard's
    read-check and the write, both requests can read the same revision,
    both pass the guard, and the loser's write lands last with no error to
    either caller — the earlier writer's key is simply gone. Removing the
    lock in `api.py` makes this test fail.
    """
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    real_write = api._write_env_atomically

    def slow_write(path, text):
        time.sleep(0.05)
        real_write(path, text)

    monkeypatch.setattr(api, "_write_env_atomically", slow_write)

    barrier = threading.Barrier(2)
    results = {}

    def put(slot, key, value):
        barrier.wait()
        results[slot] = client.put("/api/services/web/env", json={
            "revision": revision, "key": key, "value": value})

    threads = [
        threading.Thread(target=put, args=("first", "A", "1")),
        threading.Thread(target=put, args=("second", "B", "2")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    statuses = sorted(r.status_code for r in results.values())
    assert statuses == [200, 409], "exactly one of the two writes should win the race"

    won_first = results["first"].status_code == 200
    winner_key, loser_key = ("A", "B") if won_first else ("B", "A")
    loser = results["second"] if won_first else results["first"]

    text = env_path.read_text()
    assert f"{winner_key}=" in text
    assert f"{loser_key}=" not in text, "the loser's write must not have landed at all"

    # The loser is refused, not discarded: retried with the fresh revision
    # the 409 handed back, its write succeeds and both keys end up on disk.
    retry_revision = loser.json()["detail"]["revision"]
    retry_value = "2" if loser_key == "B" else "1"
    retry = client.put("/api/services/web/env", json={
        "revision": retry_revision, "key": loser_key, "value": retry_value})

    assert retry.status_code == 200
    text_after_retry = env_path.read_text()
    assert "A=" in text_after_retry
    assert "B=" in text_after_retry


def test_the_revision_is_the_sha256_of_the_files_actual_bytes(client, env_path):
    """The spec (and web/src/types.ts) call `revision` the SHA-256 of the
    file's bytes. `_env_revision` used to hash the *normalised* text
    `path.read_text()` produced (universal newlines already collapsed to
    `\n`), so a CRLF file and its LF-translated equivalent hashed to the
    same revision — an external process that rewrote only line endings
    would not trip the 409 it should.
    """
    import hashlib

    env_path.write_bytes(b"FOO=one\r\nBAR=two\r\n")

    revision = read(client)["revision"]

    assert revision == hashlib.sha256(b"FOO=one\r\nBAR=two\r\n").hexdigest()
    assert revision != hashlib.sha256(b"FOO=one\nBAR=two\n").hexdigest()


def test_the_temp_file_is_written_with_explicit_utf8_encoding(
    client, env_path, monkeypatch
):
    """`os.fdopen(fd, "w")` defaults to the locale's preferred encoding, not
    UTF-8, while `_env_revision` hashes UTF-8 explicitly. On a non-UTF-8
    locale, writing a non-ASCII value would encode it differently than the
    bytes `_env_revision` (and a later read) expect. Pinning
    `encoding="utf-8"` closes the gap regardless of the process locale.
    """
    env_path.write_text(SAMPLE, encoding="utf-8")
    revision = read(client)["revision"]

    captured = {}
    real_fdopen = api.os.fdopen

    def spying_fdopen(fd, mode, *args, **kwargs):
        captured["encoding"] = kwargs.get("encoding")
        return real_fdopen(fd, mode, *args, encoding=kwargs.get("encoding"))

    monkeypatch.setattr(api.os, "fdopen", spying_fdopen)

    response = client.put("/api/services/web/env", json={
        "revision": revision, "key": "DB_HOST", "value": "café"})

    assert response.status_code == 200
    assert captured["encoding"] == "utf-8"
    assert "café" in env_path.read_text(encoding="utf-8")


def test_write_env_atomically_updates_a_symlinks_target_not_the_link(tmp_path):
    """A `.env -> .env.local` symlink, or a monorepo's shared env file, is
    an ordinary setup, not an attack. `os.replace(temp, path)` writes onto
    the path exactly as given, so the first edit through the symlink used
    to destroy it: the link became a regular file holding a fork of the
    content, and the real target kept its stale contents forever after.

    Calling `_write_env_atomically` with the symlink path itself (as
    finding 2's fix means every caller now gets, since env_file_path()
    always returns a resolved path) must land the write on the target,
    leaving the symlink itself untouched.
    """
    real = tmp_path / ".env.local"
    real.write_text("FOO=1\n")
    link = tmp_path / ".env"
    link.symlink_to(real)

    api._write_env_atomically(link, "FOO=2\n")

    assert link.is_symlink(), "the symlink itself must survive the write"
    assert link.resolve() == real
    assert real.read_text() == "FOO=2\n", "the write must land on the real target"


def test_the_os_error_from_an_unreadable_file_keeps_its_cause(client, env_path):
    """`raise ValidationError(...) from exc`, like every other translation
    in this file, so the original OSError is not dropped from the chain."""
    env_path.write_text(SAMPLE)
    env_path.chmod(0o000)
    try:
        endpoint = next(
            route.endpoint
            for route in client.app.routes
            if getattr(route, "path", None) == "/api/services/{name}/env"
            and "GET" in getattr(route, "methods", ())
        )
        with pytest.raises(api.ValidationError) as exc_info:
            endpoint(request=None, name="web", unlock=None)
        assert isinstance(exc_info.value.__cause__, OSError)
    finally:
        env_path.chmod(0o600)
