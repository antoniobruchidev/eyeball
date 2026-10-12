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
