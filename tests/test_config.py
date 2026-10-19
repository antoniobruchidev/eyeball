import json

import pytest

from eyeball import config
from eyeball.errors import NotFound, ValidationError


def test_find_dir_walks_up(tmp_path):
    (tmp_path / ".eyeball").mkdir()
    nested = tmp_path / "src" / "deep"
    nested.mkdir(parents=True)
    assert config.find_dir(nested) == tmp_path / ".eyeball"


def test_find_dir_returns_none_when_absent(tmp_path):
    assert config.find_dir(tmp_path) is None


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
    assert server["voice"] == config.VOICE_DEFAULTS
    assert server["tls_cert"] is None and server["tls_key"] is None


def test_load_server_merges_a_partial_voice_block(tmp_path):
    _write(tmp_path, {"voice": {"device": "cuda", "bogus": 1}, "tls_cert": "/c.crt", "tls_key": "/c.key"})
    server = config.load_server(tmp_path)
    assert server["voice"]["device"] == "cuda"
    assert server["voice"]["model"] == "Systran/faster-whisper-large-v3"
    assert "bogus" not in server["voice"]
    assert (server["tls_cert"], server["tls_key"]) == ("/c.crt", "/c.key")


@pytest.mark.parametrize("stored", [
    {"voice": {"python": 3}},
    {"voice": {"language": 5}},
    {"voice": {"expect_language": "it"}},
    {"voice": {"fallback_language": "en"}},
    {"voice": {"expect_language": "", "fallback_language": "en"}},
    {"voice": "python"},
    {"tls_cert": 1},
])
def test_load_server_refuses_wrong_types(tmp_path, stored):
    _write(tmp_path, stored)
    with pytest.raises(ValidationError):
        config.load_server(tmp_path)


def test_load_server_accepts_the_language_rule(tmp_path):
    _write(tmp_path, {"voice": {"expect_language": "it", "fallback_language": "en"}})
    voice = config.load_server(tmp_path)["voice"]
    assert (voice["expect_language"], voice["fallback_language"]) == ("it", "en")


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


def test_budget_defaults_to_1024(tmp_path):
    assert config.load(tmp_path)["commands_budget_mb"] == 1024


@pytest.mark.parametrize("bad", [True, "512", 12.5, 63, 1048577, None])
def test_budget_rejects_bool_and_out_of_range(tmp_path, bad):
    with pytest.raises(ValidationError, match="commands_budget_mb must be a whole number"):
        config.save(tmp_path, {"commands_budget_mb": bad})


def test_budget_accepts_the_bounds_and_load_ignores_a_bad_hand_edit(tmp_path):
    assert config.save(tmp_path, {"commands_budget_mb": 64})["commands_budget_mb"] == 64
    assert config.save(tmp_path, {"commands_budget_mb": 1048576})["commands_budget_mb"] == 1048576
    (tmp_path / "config.json").write_text(json.dumps({"commands_budget_mb": True}))
    assert config.load(tmp_path)["commands_budget_mb"] == 1024
