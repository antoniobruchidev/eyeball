"""The wheel must carry the built dashboard, and say so when it does not."""

import logging
import tomllib
from pathlib import Path

import pytest

from eyeball import api

ROOT = Path(__file__).resolve().parents[1]


def test_wheel_declares_the_built_dashboard_as_an_artifact():
    """`.gitignore` hides src/eyeball/static/ and hatchling honours that.

    Without an explicit artifacts entry the wheel ships every .py file and
    no UI, and the failure is invisible in this repo because `uv sync`
    installs editable, resolving the path back into the source tree.
    Verified by hand with `uv build --wheel`: the wheel contains
    eyeball/static/index.html. This guards the declaration itself.
    """
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    wheel = pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]
    assert any("eyeball/static" in pattern for pattern in wheel["artifacts"])


def test_missing_dashboard_is_announced_not_swallowed(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(api, "__file__", str(tmp_path / "api.py"))
    with caplog.at_level(logging.WARNING, logger="eyeball"):
        api._mount_static(api.FastAPI())
    assert "no built dashboard" in caplog.text


def test_a_built_dashboard_comes_with_the_manager_page():
    static = Path(api.__file__).parent / "static"
    if not (static / "index.html").exists():
        pytest.skip("the web files are not built here")
    assert (static / "manager.html").exists()
