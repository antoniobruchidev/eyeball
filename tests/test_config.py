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
