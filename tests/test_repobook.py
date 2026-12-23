import json
import os
import re
import shutil
import socket
import stat
import threading
from dataclasses import replace

import pytest

from eyeball import config, hostservers, repobook
from eyeball.errors import ValidationError
from eyeball.repobook import Book, Corrupt, MachineSettings, Network, Repo, RepoBook

SLUG = re.compile(r"[a-z0-9][a-z0-9_-]*")
_REAL_BINDABLE = repobook._bindable  # before conftest's fixture replaces it


@pytest.fixture
def home(tmp_path):
    path = tmp_path / "home"
    path.mkdir()
    return path


@pytest.fixture
def book(tmp_path, home):
    return RepoBook(tmp_path / "machine", home=home)


@pytest.fixture
def file(book, tmp_path):
    return tmp_path / "machine" / "manager.json"


def _folder(tmp_path, name):
    path = tmp_path / name
    path.mkdir(parents=True)
    return path


def _set_up(tmp_path, name, **values):
    """A folder that `eyeball init` has been run in, as far as the book can tell."""
    path = _folder(tmp_path, name)
    config.save(path / ".eyeball", values)
    return path


def _ports(path):
    values = config.load(path / ".eyeball")
    return values["port"], values["preview_port"]


def test_a_missing_file_reads_as_defaults_and_is_not_created(book, file):
    assert book.read() == Book(MachineSettings(), ())
    assert not file.parent.exists()


def test_the_default_directory_is_the_machine_config_directory():
    RepoBook().update(lambda b: b)
    assert (repobook.config_dir() / "manager.json").is_file()


def test_round_trip_keeps_every_field(book, tmp_path):
    network = Network("0.0.0.0", ("box.example", "box"), "/tls/cert", "/tls/key")
    wanted = Book(
        MachineSettings(network, True, True, Network("10.0.0.1")),
        (
            Repo("a", "/srv/a", True, True, True, {"KEY": "v"}, network, False, True),
            Repo("b", "/srv/b"),
        ),
    )
    assert book.update(lambda _: wanted) == wanted
    assert RepoBook(tmp_path / "machine").read() == wanted


def test_files_are_private(book, file):
    file.parent.mkdir(mode=0o755)
    old = os.umask(0)
    try:
        book.update(lambda b: b)
    finally:
        os.umask(old)
    assert stat.S_IMODE(file.parent.stat().st_mode) == 0o700
    assert {stat.S_IMODE(p.stat().st_mode) for p in file.parent.iterdir()} == {0o600}
    assert sorted(p.name for p in file.parent.iterdir()) == [
        "manager.json",
        "manager.json.lock",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "{not json",
        "[]",
        '{"repos": {}}',
        '{"repos": ["x"]}',
        '{"repos": [{"path": "/x"}]}',
        '{"repos": [{"slug": "x"}]}',
        '{"repos": [{"slug": "../x", "path": "/x"}]}',
        '{"repos": [{"slug": "x", "path": "/x"}, {"slug": "x", "path": "/y"}]}',
        '{"repos": [{"slug": "x", "path": "/x", "at_boot": "yes"}]}',
        '{"repos": [{"slug": "x", "path": "/x", "env": {"A": 1}}]}',
        '{"repos": [{"slug": "x", "path": "/x", "terminal": 1}]}',
        '{"repos": [{"slug": "x", "path": "/x", "network": []}]}',
        '{"settings": []}',
        '{"settings": {"voice": null}}',
        '{"settings": {"network": {"host": 1}}}',
        '{"settings": {"network": {"allowed_hosts": "box"}}}',
        '{"settings": {"last_good": {"tls_cert": 1}}}',
    ],
)
def test_corrupt_file_is_never_overwritten(book, file, text):
    file.parent.mkdir()
    file.write_text(text)
    with pytest.raises(Corrupt) as info:
        book.read()
    assert str(file) in str(info.value)
    assert "Fix it or move it away" in str(info.value)
    with pytest.raises(Corrupt):
        book.update(lambda b: b)
    assert file.read_text() == text


def test_nothing_is_written_when_the_change_fails(book, file):
    book.update(lambda b: b)
    before = file.read_bytes()

    def fail(_):
        raise RuntimeError("no")

    with pytest.raises(RuntimeError):
        book.update(fail)
    assert file.read_bytes() == before


def test_a_change_that_would_corrupt_the_file_is_refused(book, file):
    book.update(lambda b: b)
    before = file.read_bytes()
    bad = Repo("a", "/a", env={"N": 1})
    with pytest.raises(Corrupt):
        book.update(lambda b: replace(b, repos=(bad,)))
    assert file.read_bytes() == before


def test_unknown_keys_survive_an_update(book, file):
    file.parent.mkdir()
    file.write_text(
        json.dumps(
            {
                "new_top": 1,
                "settings": {
                    "new_setting": 2,
                    "network": {"new_net": 3},
                    "last_good": {"new_good": 4},
                },
                "repos": [
                    {"slug": "a", "path": "/a", "new_a": 5},
                    {"slug": "b", "path": "/b", "new_b": 6, "network": {"new_bn": 7}},
                ],
            }
        )
    )
    book.update(
        lambda b: Book(
            replace(b.settings, terminal=True),
            tuple(replace(r, at_boot=True) for r in reversed(b.repos)),
        )
    )
    data = json.loads(file.read_text())
    assert data["new_top"] == 1
    assert data["settings"]["new_setting"] == 2
    assert data["settings"]["terminal"] is True
    assert data["settings"]["network"]["new_net"] == 3
    assert data["settings"]["last_good"]["new_good"] == 4
    b, a = data["repos"]
    assert (a["slug"], a["new_a"], a["at_boot"]) == ("a", 5, True)
    assert (b["slug"], b["new_b"], b["network"]["new_bn"]) == ("b", 6, 7)


def test_parallel_updates_lose_nothing(book, tmp_path):
    folders = [_folder(tmp_path, f"r{i}/app") for i in range(20)]
    threads = [threading.Thread(target=book.add, args=(f,)) for f in folders]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    repos = book.read().repos
    assert sorted(r.path for r in repos) == sorted(str(f) for f in folders)
    assert len({r.slug for r in repos}) == 20


def test_same_folder_name_gets_a_number(book, tmp_path):
    slugs = [book.add(_folder(tmp_path, f"{d}/app"))[0].slug for d in "xyz"]
    assert slugs == ["app", "app-2", "app-3"]


def test_a_long_name_stays_within_48_characters(book, tmp_path):
    name = "a" * 45 + "-bcdefgh"
    first = book.add(_folder(tmp_path, f"x/{name}"))[0].slug
    second = book.add(_folder(tmp_path, f"y/{name}"))[0].slug
    assert first == "a" * 45 + "-bc"
    assert second == "a" * 45 + "-2"
    assert len(second) <= 48


@pytest.mark.parametrize(
    "name,slug",
    [
        ("My App", "my-app"),
        ("50% off", "50-off"),
        ("caffè", "caffe"),
        ("日本", "repo"),
        ("_-.Dot.File_", "dot-file"),
        ("snake_case", "snake_case"),
        ("a日b", "a-b"),
    ],
)
def test_slug_is_safe_for_systemd(book, tmp_path, name, slug):
    got = book.add(_folder(tmp_path, name))[0].slug
    assert got == slug
    assert SLUG.fullmatch(got)


def test_add_resolves_symlinks_and_refuses_a_repeat(book, tmp_path):
    real = _folder(tmp_path, "real")
    link = tmp_path / "link"
    link.symlink_to(real)
    repo, _ = book.add(link)
    assert repo == Repo("real", str(real))
    with pytest.raises(ValidationError, match="already in the list"):
        book.add(real)


def test_add_refuses_root_home_a_file_and_a_missing_path(book, tmp_path, home):
    (tmp_path / "file").write_text("x")
    link = tmp_path / "to-home"
    link.symlink_to(home)
    for path in ("/", home, link, tmp_path / "file", tmp_path / "missing"):
        with pytest.raises(ValidationError):
            book.add(path)
    assert book.read().repos == ()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_add_refuses_a_read_only_folder(book, tmp_path):
    locked = _folder(tmp_path, "locked")
    locked.chmod(0o500)
    try:
        with pytest.raises(ValidationError, match="write"):
            book.add(locked)
    finally:
        locked.chmod(0o700)


def test_add_warns_without_git_and_inside_another_repo(book, tmp_path, run_git):
    plain = _folder(tmp_path, "plain")
    _, warnings = book.add(plain)
    assert len(warnings) == 1 and "git" in warnings[0]

    outer = _set_up(tmp_path, "outer")
    run_git(outer, "init")
    assert book.add(outer)[1] == []  # its own .eyeball is not "another repo"
    inner = _folder(tmp_path, "outer/inner")
    run_git(inner, "init")
    _, warnings = book.add(inner)
    assert len(warnings) == 1 and str(outer) in warnings[0]


def test_remove_drops_the_entry_and_keeps_the_folder(book, tmp_path):
    path = _set_up(tmp_path, "app")
    book.add(path)
    book.remove("app")
    assert book.read().repos == ()
    assert (path / ".eyeball" / "config.json").is_file()
    with pytest.raises(KeyError):
        book.remove("app")


def test_assign_ports_needs_a_set_up_repo(book, tmp_path):
    path = _folder(tmp_path, "app")
    book.add(path)
    with pytest.raises(ValidationError):
        book.assign_ports("app")
    assert not (path / ".eyeball").exists()


@pytest.mark.parametrize("runs", [True, False])
def test_existing_ports_are_kept(book, tmp_path, monkeypatch, runs):
    path = _set_up(tmp_path, "app", port=9000, preview_port=8000)
    book.add(path)
    if runs:  # then they are in use, by the repo itself
        monkeypatch.setattr(repobook, "_bindable", lambda *ports: False)
        hostservers.register("app", 9000, path=str(path))
    before = (path / ".eyeball" / "config.json").read_bytes()
    assert book.assign_ports("app") == (9000, 8000)
    assert (path / ".eyeball" / "config.json").read_bytes() == before


@pytest.mark.parametrize("busy", [7317, 7318])
def test_ports_that_something_else_uses_are_replaced(book, tmp_path, monkeypatch, busy):
    path = _set_up(tmp_path, "app")
    book.add(path)
    monkeypatch.setattr(repobook, "_bindable", lambda *ports: busy not in ports)
    assert book.assign_ports("app") == (7327, 7328) == _ports(path)


def test_the_pair_of_another_repos_running_server_is_taken(book, tmp_path):
    """Also of one that is not listed, and that a bind on this computer's own
    address does not find, as it listens on another."""
    other, spare = (_set_up(tmp_path, name) for name in ("other", "spare"))
    hostservers.register("other", 7317, path=str(other))
    hostservers.register("spare", 7327, path=str(spare))  # not its own port
    hostservers.register("old", 7337)  # by an older eyeball, which says no path
    book.add(_set_up(tmp_path, "app"))
    assert book.assign_ports("app") == (7347, 7348)


def test_a_repo_whose_server_moved_aside_gets_a_pair_that_is_free(book, tmp_path, monkeypatch):
    path = _set_up(tmp_path, "app")
    book.add(path)
    hostservers.register("app", 57317, path=str(path))
    monkeypatch.setattr(repobook, "_bindable", lambda *ports: 7317 not in ports)
    assert book.assign_ports("app") == (7327, 7328)


def test_clashing_ports_are_replaced(book, tmp_path):
    first = _set_up(tmp_path, "one", port=7317, preview_port=7318)
    second = _set_up(tmp_path, "two", port=7317, preview_port=7318)
    book.add(first)
    book.add(second)
    assert book.assign_ports("two") == (7327, 7328)
    assert _ports(second) == (7327, 7328)
    assert _ports(first) == (7317, 7318)
    assert book.assign_ports("one") == (7317, 7318)


@pytest.mark.parametrize("other", [(9001, 7000), (7000, 9000)])
def test_a_port_shared_in_either_position_is_a_clash(book, tmp_path, other):
    book.add(_set_up(tmp_path, "one", port=other[0], preview_port=other[1]))
    book.add(_set_up(tmp_path, "two", port=9000, preview_port=9001))
    assert book.assign_ports("two") == (7317, 7318)


def test_equal_ports_are_replaced(book, tmp_path):
    book.add(_set_up(tmp_path, "app", port=9000, preview_port=9000))
    assert book.assign_ports("app") == (7317, 7318)


def test_ports_in_use_are_skipped(book, tmp_path, monkeypatch):
    book.add(_set_up(tmp_path, "app", port=9000, preview_port=9000))
    busy = {7318, 7327}
    monkeypatch.setattr(repobook, "_bindable", lambda *ports: not busy & set(ports))
    assert book.assign_ports("app") == (7337, 7338)


def test_no_free_pair_is_an_error(book, tmp_path, monkeypatch):
    path = _set_up(tmp_path, "app", port=9000, preview_port=9000)
    book.add(path)
    tried = []
    monkeypatch.setattr(repobook, "_bindable", lambda *p: tried.extend(p))
    with pytest.raises(ValidationError):
        book.assign_ports("app")
    assert max(tried) <= 65000 and 7307 not in tried
    assert _ports(path) == (9000, 9000)


def test_repos_that_cannot_be_read_claim_no_ports(book, tmp_path):
    missing = _set_up(tmp_path, "missing")
    broken = _set_up(tmp_path, "broken")
    fresh = _folder(tmp_path, "fresh")  # not set up: not using the default pair
    for path in (missing, broken, fresh):
        book.add(path)
    (broken / ".eyeball" / "config.json").write_text("{nope")
    shutil.rmtree(missing)
    book.add(_set_up(tmp_path, "app", port=7317, preview_port=7318))
    assert book.assign_ports("app") == (7317, 7318)


def test_a_repo_with_only_a_database_serves_the_default_pair(book, tmp_path):
    old = _folder(tmp_path, "old")
    (old / ".eyeball").mkdir()
    (old / ".eyeball" / "db.sqlite").touch()
    book.add(old)
    book.add(_set_up(tmp_path, "app"))
    assert book.assign_ports("app") == (7327, 7328)


def test_an_unreadable_config_is_not_overwritten(book, tmp_path):
    path = _set_up(tmp_path, "app")
    book.add(path)
    (path / ".eyeball" / "config.json").write_text("{nope")
    with pytest.raises(ValidationError):
        book.assign_ports("app")
    assert (path / ".eyeball" / "config.json").read_text() == "{nope"


def test_two_repos_assigned_at_once_get_different_pairs(book, tmp_path, monkeypatch):
    for name in ("one", "two"):
        book.add(_set_up(tmp_path, name, port=9000, preview_port=9000))
    # Without the lock both threads reach the bind check and pick the same pair.
    barrier = threading.Barrier(2)

    def slow(*ports):
        try:
            barrier.wait(timeout=0.2)
        except threading.BrokenBarrierError:
            pass
        return True

    monkeypatch.setattr(repobook, "_bindable", slow)
    got = []
    threads = [
        threading.Thread(target=lambda s=s: got.append(book.assign_ports(s)))
        for s in ("one", "two")
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(got) == [(7317, 7318), (7327, 7328)]


def _settle(book, **changes):
    book.update(lambda b: replace(b, settings=replace(b.settings, **changes)))


def _change(book, **changes):
    book.update(
        lambda b: replace(b, repos=tuple(replace(r, **changes) for r in b.repos))
    )


def test_fingerprint_changes_with_an_inherited_machine_setting(book, tmp_path):
    book.add(_folder(tmp_path, "app"))
    for changes in ({"network": Network("0.0.0.0")}, {"terminal": True}, {"voice": True}):
        before = book.fingerprint("app")
        _settle(book, **changes)
        assert book.fingerprint("app") != before


def test_fingerprint_follows_the_connection_to_transcribe_where_voice_is_on(book, tmp_path):
    """A server reads it as it starts. The hash gives nothing of the token away."""
    book.add(_folder(tmp_path, "app"))
    for voice in (False, True):
        _settle(book, voice=voice)
        config.save_voice_user("http://127.0.0.1:7390", "one")
        before = book.fingerprint("app")
        config.save_voice_user("http://127.0.0.1:7390", "two")
        assert (book.fingerprint("app") != before) is voice


def test_a_project_with_its_own_voice_token_follows_that_one(book, tmp_path):
    folder = _folder(tmp_path, "app")
    (folder / ".eyeball").mkdir()
    book.add(folder)
    _settle(book, voice=True)
    config.save_voice_user("http://127.0.0.1:7390", "one")
    (folder / ".eyeball" / "config.json").write_text(json.dumps({"voice": {"token": "own"}}))
    before = book.fingerprint("app")
    config.save_voice_user("http://127.0.0.1:7390", "two")
    assert book.fingerprint("app") == before
    (folder / ".eyeball" / "config.json").write_text(json.dumps({"voice": {"token": "other"}}))
    assert book.fingerprint("app") != before


def test_a_new_token_in_a_token_file_is_noticed(book, tmp_path):
    book.add(_folder(tmp_path, "app"))
    _settle(book, voice=True)
    token = tmp_path / "token"
    (config.save_voice_user("http://x", "t")).write_text(json.dumps({"token_file": str(token)}))
    seen = [book.fingerprint("app")]  # no such file yet
    for text in ("one", "two"):
        token.write_text(text)
        seen.append(book.fingerprint("app"))
    assert len(set(seen)) == 3


def test_an_overridden_setting_is_not_inherited(book, tmp_path):
    book.add(_folder(tmp_path, "app"))
    _change(book, network=Network("10.0.0.1"), terminal=False, voice=False)
    before = book.fingerprint("app")
    _settle(book, network=Network("0.0.0.0"), terminal=True, voice=True)
    assert book.fingerprint("app") == before


def test_fingerprint_follows_only_what_needs_a_restart(book, tmp_path):
    book.add(_folder(tmp_path, "app"))
    seen = [book.fingerprint("app")]
    for changes in ({"tester": True}, {"probe": True}, {"env": {"K": "secret-value"}}):
        _change(book, **changes)
        seen.append(book.fingerprint("app"))
    assert len(set(seen)) == 4
    assert all(re.fullmatch(r"[0-9a-f]{16}", f) for f in seen)

    _change(book, at_boot=True, path="/elsewhere")
    _settle(book, last_good=Network("10.0.0.1"))
    assert book.fingerprint("app") == seen[-1]


def test_the_managers_fingerprint_covers_only_the_network(book, tmp_path):
    book.add(_folder(tmp_path, "app"))
    before = book.fingerprint(None)
    _settle(book, terminal=True, voice=True)
    _change(book, tester=True, env={"K": "v"}, network=Network("10.0.0.1"))
    assert book.fingerprint(None) == before
    _settle(book, network=Network(allowed_hosts=("box",)))
    assert book.fingerprint(None) != before


def test_fingerprint_of_an_unknown_slug(book):
    with pytest.raises(KeyError):
        book.fingerprint("nope")


@pytest.mark.parametrize("bad", [[1], {"a": 1}, "7317", None, True, 70000])
def test_another_repos_unusable_ports_do_not_stop_assignment(book, tmp_path, bad):
    other = _set_up(tmp_path, "one")
    (other / ".eyeball" / "config.json").write_text(
        json.dumps({"port": bad, "preview_port": 9001})
    )
    book.add(other)
    book.add(_set_up(tmp_path, "two", port=9000, preview_port=9001))
    assert book.assign_ports("two") == (7317, 7318)  # its usable half still counts


@pytest.mark.parametrize("bad", [[1], {"a": 1}, "7317", None, True, 0, 70000])
def test_a_repos_own_unusable_ports_are_replaced(book, tmp_path, bad):
    path = _set_up(tmp_path, "app")
    (path / ".eyeball" / "config.json").write_text(
        json.dumps({"port": bad, "preview_port": 9001})
    )
    book.add(path)
    assert book.assign_ports("app") == (7317, 7318)
    assert _ports(path) == (7317, 7318)


@pytest.mark.parametrize("pair", [(7307, 7308), (7306, 7307)])
def test_a_pair_on_the_managers_port_is_replaced(book, tmp_path, pair):
    book.add(_set_up(tmp_path, "app", port=pair[0], preview_port=pair[1]))
    assert book.assign_ports("app") == (7317, 7318)


def test_env_values_stay_out_of_repr():
    repo = Repo("a", "/a", env={"TOKEN": "hunter2-secret"})
    assert "hunter2-secret" not in repr(repo)
    assert "hunter2-secret" not in repr(Book(MachineSettings(), (repo,)))


@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0", "127.0.0.2"])
def test_the_real_bind_check_sees_a_held_port(host):
    try:
        held = socket.create_server((host, 0))
    except OSError:
        pytest.skip(f"this system has no {host}")
    with held:
        port = held.getsockname()[1]
        assert not _REAL_BINDABLE(port, 0)
        assert not _REAL_BINDABLE(0, port)
    assert _REAL_BINDABLE(port, 0)


def test_a_server_that_has_just_stopped_does_not_hold_its_port():
    """Its closed connections linger for a minute."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port)):
            server.accept()[0].close()  # the side that closes first lingers
    with socket.socket() as plain, pytest.raises(OSError):
        plain.bind(("127.0.0.1", port))
    assert _REAL_BINDABLE(port, 0)
    assert _REAL_BINDABLE(0, 0)
