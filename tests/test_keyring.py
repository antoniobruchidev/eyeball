import stat

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store
from eyeball.remoteauth import Keyring


def test_role_for_owner_wins(tmp_path):
    ring = Keyring(tmp_path, "o" * 8, "t" * 8, "p" * 8)
    assert ring.role_for(b"o" * 8) == "owner"
    assert ring.role_for(b"t" * 8) == "tester"
    assert ring.role_for(b"p" * 8) == "probe"
    assert ring.role_for(b"nope") is None
    assert ring.role_for(b"") is None


def test_rotate_writes_file_0600_and_swaps(tmp_path):
    ring = Keyring(tmp_path, "o" * 8, "t" * 8)
    old = ring.token("tester")
    new = ring.rotate("tester")
    path = tmp_path / "tester_token"
    assert path.read_text().strip() == new
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert ring.role_for(old.encode()) is None
    assert ring.role_for(new.encode()) == "tester"


def test_rotate_disabled_kind_raises(tmp_path):
    ring = Keyring(tmp_path, "o" * 8, "t" * 8)
    assert not ring.enabled("probe")
    with pytest.raises(ValueError):
        ring.rotate("probe")
    with pytest.raises(ValueError):
        Keyring(None, "o" * 8, "t" * 8).rotate("tester")


def test_middleware_follows_rotation(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    app = api.create_app(d, remote_token="a" * 8, tester_token="b" * 8)
    client = TestClient(app, client=("203.0.113.9", 5000),
                        follow_redirects=False)
    login = client.post("/login", data={"token": "b" * 8}, follow_redirects=False)
    assert login.status_code == 303
    assert client.get("/api/tasks").status_code == 200
    app.state.keyring.rotate("tester")
    # An unauthenticated GET is bounced to the login page (303); anything
    # else gets a 401. Either way the old cookie no longer opens the door.
    assert client.get("/api/tasks").status_code == 303
    assert client.post("/api/tasks/1/verdict").status_code == 401
