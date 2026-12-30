"""What tests/conftest.py keeps every test away from."""

import os
from pathlib import Path

from eyeball import hostservers, repobook


def test_a_test_that_undoes_its_patches_stays_away_from_the_real_home(monkeypatch, tmp_path_factory):
    monkeypatch.setenv("EYEBALL_CHAT_ID", "c_1")
    monkeypatch.setattr(os, "kill", None)
    monkeypatch.undo()
    assert os.kill is not None
    sandbox = tmp_path_factory.getbasetemp()
    for folder in (os.environ["HOME"], os.environ.get("XDG_CONFIG_HOME", "/"), Path.home(), hostservers.servers_dir()):
        assert Path(folder).is_relative_to(sandbox)
    assert not {name for name in os.environ if name.startswith(("EYEBALL_CHAT", "EYEBALL_REPLY", "EYEBALL_TERMINAL"))}
    assert "DISPLAY" not in os.environ
    assert repobook._bindable(1, 2)
