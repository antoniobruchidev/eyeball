import json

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


def test_every_env_route_requires_the_dashboard_header(eyeball_dir, env_path):
    env_path.write_text(SAMPLE)
    drive_by = TestClient(api.create_app(eyeball_dir))

    assert drive_by.get("/api/services/web/env").status_code == 403
    assert drive_by.put("/api/services/web/env", json={
        "revision": "x", "key": "A", "value": "1"}).status_code == 403
    assert drive_by.delete("/api/services/web/env/DB_HOST?revision=x").status_code == 403
    assert env_path.read_text() == SAMPLE
