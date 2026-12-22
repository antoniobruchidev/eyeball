import json
import os
import stat
import threading

import pytest

from eyeball import config
from eyeball.errors import NotFound, ValidationError


def test_find_dir_walks_up(tmp_path):
    (tmp_path / ".eyeball").mkdir()
    (tmp_path / ".eyeball" / "config.json").write_text("{}")
    nested = tmp_path / "src" / "deep"
    nested.mkdir(parents=True)
    assert config.find_dir(nested) == tmp_path / ".eyeball"


def test_find_dir_returns_none_when_absent(tmp_path):
    assert config.find_dir(tmp_path) is None


def test_find_dir_ignores_a_folder_that_is_not_a_repo(tmp_path):
    (tmp_path / ".eyeball" / "commands").mkdir(parents=True)
    (tmp_path / "proj").mkdir()
    assert config.find_dir(tmp_path / "proj") is None


def test_find_dir_walks_past_a_folder_it_rejects(tmp_path):
    (tmp_path / ".eyeball").mkdir()
    (tmp_path / ".eyeball" / "db.sqlite").touch()
    (tmp_path / "proj" / ".eyeball").mkdir(parents=True)
    assert config.find_dir(tmp_path / "proj") == tmp_path / ".eyeball"


@pytest.mark.parametrize("marker", ["config.json", "db.sqlite"])
def test_find_dir_accepts_either_marker(tmp_path, marker):
    (tmp_path / ".eyeball").mkdir()
    (tmp_path / ".eyeball" / marker).touch()
    assert config.find_dir(tmp_path) == tmp_path / ".eyeball"


def test_require_dir_error_names_the_fix(tmp_path):
    with pytest.raises(NotFound, match="eyeball init"):
        config.require_dir(tmp_path)


def test_load_returns_defaults_when_file_missing(tmp_path):
    assert config.load(tmp_path) == config.DEFAULTS


def test_load_survives_a_corrupt_file(tmp_path):
    (tmp_path / "config.json").write_text("{not json")
    assert config.load(tmp_path) == config.DEFAULTS


def test_save_merges_and_round_trips(tmp_path):
    config.save(tmp_path, {"base_url": "http://localhost:5173"})
    loaded = config.load(tmp_path)
    assert loaded["base_url"] == "http://localhost:5173"
    assert loaded["port"] == 7317


def test_save_rejects_unknown_keys(tmp_path):
    with pytest.raises(ValidationError):
        config.save(tmp_path, {"colour": "blue"})


def test_save_rejects_a_non_integer_port(tmp_path):
    with pytest.raises(ValidationError):
        config.save(tmp_path, {"port": "seven"})


def test_save_rejects_a_non_integer_preview_port(tmp_path):
    with pytest.raises(ValidationError):
        config.save(tmp_path, {"preview_port": "seven"})


def test_save_rejects_a_boolean_port(tmp_path):
    # bool is an int subclass, so isinstance(True, int) is True — a check
    # that only tests isinstance(..., int) would silently accept this.
    with pytest.raises(ValidationError):
        config.save(tmp_path, {"port": True})


def test_save_rejects_a_boolean_preview_port(tmp_path):
    with pytest.raises(ValidationError):
        config.save(tmp_path, {"preview_port": True})


def test_roles_default_to_empty(tmp_path):
    assert config.load(tmp_path)["roles"] == []


def test_save_trims_roles_and_keeps_their_order(tmp_path):
    merged = config.save(tmp_path, {"roles": [" guest", "customer ", "admin"]})
    assert merged["roles"] == ["guest", "customer", "admin"]
    assert config.load(tmp_path)["roles"] == ["guest", "customer", "admin"]


def test_a_32_character_role_is_allowed(tmp_path):
    assert config.save(tmp_path, {"roles": ["x" * 32]})["roles"] == ["x" * 32]


@pytest.mark.parametrize(
    "bad",
    ["admin", ["admin", 3], ["  "], ["x" * 33], ["Admin", "admin"]],
)
def test_save_refuses_bad_roles(tmp_path, bad):
    with pytest.raises(ValidationError):
        config.save(tmp_path, {"roles": bad})


@pytest.mark.parametrize("stored", ['["a", "A"]', '"admin"', "[1]"])
def test_load_turns_a_malformed_roles_off(tmp_path, stored):
    (tmp_path / "config.json").write_text('{"roles": ' + stored + "}")
    assert config.load(tmp_path)["roles"] == []


def test_loaded_roles_are_a_fresh_list(tmp_path):
    config.load(tmp_path)["roles"].append("leak")
    assert config.load(tmp_path)["roles"] == []


def test_save_without_roles_keeps_a_malformed_hand_edit(tmp_path):
    import json

    (tmp_path / "config.json").write_text(json.dumps({"roles": ["a", "A"]}))
    assert config.load(tmp_path)["roles"] == []
    config.save(tmp_path, {"base_url": "http://x"})
    stored = json.loads((tmp_path / "config.json").read_text())
    assert stored["roles"] == ["a", "A"]
    assert config.load(tmp_path)["roles"] == []


def test_load_warns_when_it_drops_malformed_roles(tmp_path, caplog):
    import json

    (tmp_path / "config.json").write_text(json.dumps({"roles": ["a", "A"]}))
    with caplog.at_level("WARNING"):
        config.load(tmp_path)
    assert "roles" in caplog.text


def _write(tmp_path, values):
    (tmp_path / "config.json").write_text(json.dumps(values))


def test_load_server_defaults(tmp_path):
    server = config.load_server(tmp_path)
    assert server == {"tls_cert": None, "tls_key": None}


def test_load_server_reads_tls_and_ignores_voice(tmp_path):
    _write(tmp_path, {"voice": "python", "tls_cert": "/c.crt", "tls_key": "/c.key"})
    server = config.load_server(tmp_path)
    assert server == {"tls_cert": "/c.crt", "tls_key": "/c.key"}


@pytest.mark.parametrize("stored", [
    {"voice": {"python": 3}},
    {"voice": {"expect_language": "it"}},
    {"voice": "python"},
])
def test_load_server_never_refuses_old_voice_keys(tmp_path, stored):
    _write(tmp_path, stored)
    assert config.load_server(tmp_path) == {"tls_cert": None, "tls_key": None}


def test_load_server_refuses_a_wrong_tls_type(tmp_path):
    _write(tmp_path, {"tls_cert": 1})
    with pytest.raises(ValidationError):
        config.load_server(tmp_path)


def test_load_never_exposes_server_keys(tmp_path):
    _write(tmp_path, {"voice": {"device": "cpu"}, "tls_cert": "/c.crt"})
    loaded = config.load(tmp_path)
    assert not set(config.SERVER_KEYS) & set(loaded)


def test_a_dashboard_save_keeps_hand_written_server_keys(tmp_path):
    _write(tmp_path, {"base_url": "http://a", "voice": {"device": "cuda"}, "tls_key": "/k"})
    config.save(tmp_path, {"base_url": "http://b"})
    on_disk = json.loads((tmp_path / "config.json").read_text())
    assert on_disk["base_url"] == "http://b"
    assert on_disk["voice"] == {"device": "cuda"}
    assert on_disk["tls_key"] == "/k"


@pytest.mark.parametrize("key", ["voice", "tls_cert", "tls_key"])
def test_save_refuses_server_keys(tmp_path, key):
    with pytest.raises(ValidationError):
        config.save(tmp_path, {key: "x"})


def test_server_id_is_created_once_and_stable(tmp_path):
    first = config.server_id(tmp_path)
    assert len(first) == 16 and config.server_id(tmp_path) == first
    assert (tmp_path / "server_id").stat().st_mode & 0o777 == 0o600


def test_project_name_is_the_repo_folder_unless_configured(tmp_path):
    d = tmp_path / "myrepo" / ".eyeball"
    d.mkdir(parents=True)
    assert config.project_name(d) == "myrepo"
    (d / "config.json").write_text('{"project": "Demo API"}')
    assert config.project_name(d) == "Demo API"
    (d / "config.json").write_text('{"project": "  "}')
    assert config.project_name(d) == "myrepo"


# --- tiers and duties -------------------------------------------------------

def test_tiers_and_duties_round_trip(tmp_path):
    declared = {
        "tiers": ["free", "extra", "pro", "max"],
        "duties": {"classes": "free", "coaching": "pro", "analytics": "max"},
    }
    config.save(tmp_path, declared)
    loaded = config.load(tmp_path)
    assert loaded["tiers"] == declared["tiers"]
    assert loaded["duties"] == declared["duties"]


def test_tiers_and_duties_default_to_empty(tmp_path):
    loaded = config.load(tmp_path)
    assert loaded["tiers"] == []
    assert loaded["duties"] == {}


def test_duty_tier_must_be_declared(tmp_path):
    with pytest.raises(ValidationError, match="gold"):
        config.save(tmp_path, {"duties": {"coaching": "gold"}, "tiers": ["free", "pro"]})


def test_duties_without_tiers_take_null(tmp_path):
    config.save(tmp_path, {"duties": {"bookings": None}})
    assert config.load(tmp_path)["duties"] == {"bookings": None}
    with pytest.raises(ValidationError):
        config.save(tmp_path, {"duties": {"bookings": "pro"}})


def test_roles_and_duties_are_exclusive(tmp_path):
    with pytest.raises(ValidationError, match="declare roles or duties, not both"):
        config.save(tmp_path, {"roles": ["admin"], "duties": {"bookings": None}})


def test_bad_duty_tier_switches_dimensions_off(tmp_path, caplog):
    import logging

    (tmp_path / "config.json").write_text(
        json.dumps({"tiers": ["free"], "duties": {"coaching": "prro"}})
    )
    with caplog.at_level(logging.WARNING, logger="eyeball.config"):
        loaded = config.load(tmp_path)
    assert loaded["tiers"] == ["free"]
    assert loaded["duties"] == {}
    assert "duties" in caplog.text


def test_save_without_tiers_or_duties_keeps_a_hand_edit(tmp_path):
    (tmp_path / "config.json").write_text(
        json.dumps({"tiers": ["free"], "duties": {"coaching": "prro"}})
    )
    config.save(tmp_path, {"buzz": False})
    stored = json.loads((tmp_path / "config.json").read_text())
    assert stored["tiers"] == ["free"]
    assert stored["duties"] == {"coaching": "prro"}


def test_saving_duties_keeps_the_tiers_on_disk(tmp_path):
    config.save(tmp_path, {"tiers": ["free", "pro"]})
    config.save(tmp_path, {"duties": {"coaching": "pro"}})
    assert config.load(tmp_path)["duties"] == {"coaching": "pro"}


@pytest.mark.parametrize("key", ["tiers", "duties"])
@pytest.mark.parametrize(
    "names, message",
    [
        ([" "], "empty"),
        (["x" * 33], "longer than 32"),
        (["Pro", "pro"], "twice"),
    ],
)
def test_tier_and_duty_names_follow_the_role_rules(tmp_path, key, names, message):
    value = names if key == "tiers" else dict.fromkeys(names)
    if message == "twice" and key == "duties":
        value = {"Pro": None, "pro": None}  # a dict cannot repeat an exact key
    with pytest.raises(ValidationError, match=message):
        config.save(tmp_path, {key: value})


@pytest.mark.parametrize(
    "key, value", [("tiers", ["a", 3]), ("tiers", "a"), ("duties", ["a"]), ("duties", {3: None})]
)
def test_tiers_and_duties_must_have_the_right_shape(tmp_path, key, value):
    with pytest.raises(ValidationError):
        config.save(tmp_path, {key: value})


@pytest.mark.parametrize("key", ["tiers", "duties"])
def test_tier_and_duty_names_are_trimmed(tmp_path, key):
    value = [" a ", "b"] if key == "tiers" else {" a ": None, "b": None}
    saved = config.save(tmp_path, {key: value})[key]
    assert list(saved) == ["a", "b"]


def test_unrelated_save_succeeds_with_roles_and_duties_on_disk(tmp_path):
    (tmp_path / "config.json").write_text(
        json.dumps({"roles": ["admin"], "duties": {"coaching": None}})
    )
    config.save(tmp_path, {"buzz": False})
    stored = json.loads((tmp_path / "config.json").read_text())
    assert stored["roles"] == ["admin"]
    assert stored["duties"] == {"coaching": None}


def test_load_keeps_roles_and_drops_duties_when_both_are_declared(tmp_path, caplog):
    import logging

    (tmp_path / "config.json").write_text(
        json.dumps({"roles": ["admin"], "duties": {"coaching": None}})
    )
    with caplog.at_level(logging.WARNING, logger="eyeball.config"):
        loaded = config.load(tmp_path)
    assert loaded["roles"] == ["admin"]
    assert loaded["duties"] == {}
    assert "duties" in caplog.text


def test_a_null_duty_tier_is_refused_when_tiers_are_declared(tmp_path, caplog):
    import logging

    with pytest.raises(ValidationError, match="name the lowest tier where coaching exists"):
        config.save(tmp_path, {"tiers": ["free", "pro"], "duties": {"coaching": None}})
    (tmp_path / "config.json").write_text(
        json.dumps({"tiers": ["free"], "duties": {"coaching": None}})
    )
    with caplog.at_level(logging.WARNING, logger="eyeball.config"):
        loaded = config.load(tmp_path)
    assert loaded["tiers"] == ["free"]
    assert loaded["duties"] == {}
    assert "duties" in caplog.text


def test_old_commands_budget_key_is_ignored(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"commands_budget_mb": 2048}))
    assert "commands_budget_mb" not in config.load(tmp_path)


# --- voice settings (transcribe) ---------------------------------------------


@pytest.fixture
def user_dir(tmp_path, monkeypatch):
    home = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    return home / "eyeball"


def _repo(tmp_path, data):
    d = tmp_path / "repo" / ".eyeball"
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps(data))
    return d


def _user_file(user_dir, data):
    user_dir.mkdir(parents=True)
    (user_dir / "transcribe.json").write_text(json.dumps(data))


def test_repo_block_wins_over_user_file(tmp_path, user_dir):
    _user_file(user_dir, {"url": "http://user.example:1", "token": "user-token"})
    d = _repo(tmp_path, {"voice": {"url": "http://repo.example:2", "token": "repo-token"}})
    assert config.load_voice(d) == config.VoiceSettings("http://repo.example:2", "repo-token")


def test_user_file_used_when_repo_has_none(tmp_path, user_dir):
    _user_file(user_dir, {"url": "http://user.example:1", "token": "user-token"})
    d = _repo(tmp_path, {})
    assert config.load_voice(d) == config.VoiceSettings("http://user.example:1", "user-token")


def test_token_file_is_read(tmp_path, user_dir, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "tok").write_text("  from-file\n")
    d = _repo(tmp_path, {"voice": {"token_file": "~/tok"}})
    assert config.load_voice(d).token == "from-file"


def test_no_token_is_none(tmp_path, user_dir):
    d = _repo(tmp_path, {"voice": {"url": "http://repo.example:2"}})
    assert config.load_voice(d) is None


def test_default_url(tmp_path, user_dir):
    _user_file(user_dir, {"token": "t"})
    d = _repo(tmp_path, {})
    assert config.load_voice(d).url == "http://127.0.0.1:7390"


def test_legacy_keys_warn_and_fall_through(tmp_path, user_dir):
    _user_file(user_dir, {"url": "http://user.example:1", "token": "user-token"})
    d = _repo(tmp_path, {"voice": {"python": "/x", "model": "m", "language": "it"}})
    assert config.legacy_voice_keys(d) == ["python", "model", "language"]
    assert config.load_voice(d) == config.VoiceSettings("http://user.example:1", "user-token")


def test_legacy_keys_empty_without_old_keys(tmp_path, user_dir):
    assert config.legacy_voice_keys(_repo(tmp_path, {"voice": {"token": "t"}})) == []
    assert config.legacy_voice_keys(tmp_path / "nowhere") == []


def test_save_voice_user_is_0600(tmp_path, user_dir):
    path = config.save_voice_user("http://127.0.0.1:7390", "secret")
    assert path == user_dir / "transcribe.json"
    assert (path.stat().st_mode & 0o777) == 0o600
    assert json.loads(path.read_text()) == {"url": "http://127.0.0.1:7390", "token": "secret"}
    config.save_voice_user("http://127.0.0.1:7390", "second")
    assert (path.stat().st_mode & 0o777) == 0o600
    assert config.load_voice(_repo(tmp_path, {})).token == "second"
    assert [p.name for p in user_dir.iterdir()] == ["transcribe.json"]


@pytest.mark.parametrize(
    "voice",
    [[], "x", {"url": 5, "token": "t"}, {"url": "", "token": "t"}, {"token": 5}, {"token_file": 5}],
)
def test_bad_shapes_raise_validation_error(tmp_path, user_dir, voice):
    d = _repo(tmp_path, {"voice": voice})
    with pytest.raises(ValidationError):
        config.load_voice(d)


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:99999", "http://127.0.0.1:0", "http://127.0.0.1:port",
    "ftp://127.0.0.1:7390", "127.0.0.1:7390", "http://:7390", "http://",
])
def test_bad_transcribe_urls_raise_validation_error(tmp_path, user_dir, url):
    with pytest.raises(ValidationError, match="voice.url"):
        config.load_voice(_repo(tmp_path, {"voice": {"url": url, "token": "t"}}))
    with pytest.raises(ValidationError, match="transcribe.json.url"):
        _user_file(user_dir, {"url": url, "token": "t"})
        config.load_voice(_repo(tmp_path / "other", {}))


@pytest.mark.parametrize("url", ["http://127.0.0.1:7390", "https://host.example", "http://[::1]:7390/"])
def test_good_transcribe_urls_are_accepted(tmp_path, user_dir, url):
    assert config.load_voice(_repo(tmp_path, {"voice": {"url": url, "token": "t"}})).url == url.rstrip("/")


def test_save_keeps_hand_written_keys_but_does_not_hand_them_out(tmp_path):
    hand = {"project": "My label", "custom": {"a": [1]}, "tls_cert": "/c", "voice": {"token": "t"}}
    (tmp_path / "config.json").write_text(json.dumps(hand))

    returned = config.save(tmp_path, {"port": 9000})

    stored = json.loads((tmp_path / "config.json").read_text())
    assert {k: stored[k] for k in hand} == hand
    assert stored["port"] == 9000
    assert set(returned) == set(config.DEFAULTS)
    assert set(config.load(tmp_path)) == set(config.DEFAULTS)


@pytest.mark.parametrize("key", ["project", "custom"])
def test_a_hand_written_key_cannot_be_written_by_a_caller(tmp_path, key):
    (tmp_path / "config.json").write_text(json.dumps({key: "mine"}))
    with pytest.raises(ValidationError):
        config.save(tmp_path, {key: "theirs"})
    assert json.loads((tmp_path / "config.json").read_text()) == {key: "mine"}


# -- several writers -------------------------------------------------------


def test_two_writers_of_different_keys_keep_both_changes(tmp_path, monkeypatch):
    """The repo's server saves the base URL while the manager moves the ports."""
    d = tmp_path / ".eyeball"
    config.save(d, {})
    barrier, write = threading.Barrier(2), config.replace_text

    def slow(path, text):  # both have read by now, unless one waits for the other
        try:
            barrier.wait(timeout=0.2)
        except threading.BrokenBarrierError:
            pass
        write(path, text)

    monkeypatch.setattr(config, "replace_text", slow)
    changes = [{"base_url": "http://localhost:3000"}, {"port": 7327, "preview_port": 7328}]
    threads = [threading.Thread(target=config.save, args=(d, c)) for c in changes]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    now = config.load(d)
    assert (now["base_url"], now["port"], now["preview_port"]) == (
        "http://localhost:3000", 7327, 7328)


@pytest.mark.parametrize("mode", [0o600, 0o644, 0o664])
def test_a_save_keeps_the_files_mode_and_a_link(tmp_path, mode):
    d, real = tmp_path / ".eyeball", tmp_path / "shared" / "my-config.json"
    d.mkdir(), real.parent.mkdir()
    real.write_text('{"mine": 1}')
    real.chmod(mode)
    (d / "config.json").symlink_to("../shared/my-config.json")
    config.save(d, {"port": 7327})
    assert (d / "config.json").is_symlink()
    assert json.loads(real.read_text())["port"] == 7327
    assert json.loads(real.read_text())["mine"] == 1
    assert stat.S_IMODE(real.stat().st_mode) == mode
    assert [p.name for p in real.parent.iterdir()] == [real.name]


def test_a_new_file_gets_the_usual_mode(tmp_path):
    (tmp_path / "other").write_text("")
    config.save(tmp_path / ".eyeball", {})
    file = tmp_path / ".eyeball" / "config.json"
    assert file.stat().st_mode == (tmp_path / "other").stat().st_mode


def test_a_save_that_fails_leaves_the_old_file_whole(tmp_path, monkeypatch):
    d = tmp_path / ".eyeball"
    config.save(d, {"port": 7327})
    before = (d / "config.json").read_bytes()

    def full(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError):
        config.save(d, {"port": 7337})
    assert (d / "config.json").read_bytes() == before
    assert not list(d.glob(".*.tmp"))
