import os
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eyeball import docsources, preview_app, store, config


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "myrepo"
    (root / ".eyeball").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    store.init_db(config.db_path(root / ".eyeball"))
    return root


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


@pytest.fixture
def client(repo, home):
    app = preview_app.create_preview_app(
        repo / ".eyeball", dashboard_port=7317, home=home
    )
    return TestClient(app)


def test_doc_renders_with_preview_hardening(repo, home, client):
    (repo / "CLAUDE.md").write_text("# Rules\n\n<script>x</script>")
    doc = docsources.discover(repo / ".eyeball", home=home)[0]["docs"][0]
    r = client.get(f"/doc/{doc['id']}")
    assert r.status_code == 200
    assert "<h1>Rules</h1>" in r.text
    assert "&lt;script&gt;" in r.text
    assert "connect-src 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"


def test_memory_index_links_rewrite_to_sibling_docs(repo, home, client):
    mem = docsources.memory_dir(repo, home=home)
    mem.mkdir(parents=True)
    (mem / "MEMORY.md").write_text("- [One](one.md)\n- [Gone](gone.md)")
    (mem / "one.md").write_text("---\nname: one-fact\n---\nsee [[one-fact]]")
    groups = docsources.discover(repo / ".eyeball", home=home)
    index = next(d for d in groups[0]["docs"] if d["kind"] == "memory_index")
    one = next(d for d in groups[0]["docs"] if d["kind"] == "memory")
    r = client.get(f"/doc/{index['id']}")
    assert f'href="/doc/{one["id"]}"' in r.text
    assert 'href="gone.md"' not in r.text
    assert "Gone" in r.text


def test_unknown_or_deleted_doc_404s(repo, home, client):
    assert client.get("/doc/deadbeefdeadbeef").status_code == 404
    (repo / "CLAUDE.md").write_text("# x")
    doc = docsources.discover(repo / ".eyeball", home=home)[0]["docs"][0]
    (repo / "CLAUDE.md").unlink()
    assert client.get(f"/doc/{doc['id']}").status_code == 404


def test_invalid_utf8_doc_404s_without_leaking_its_path_and_siblings_still_200(
    repo, home, client
):
    """UnicodeDecodeError is a ValueError, not an OSError: a bare
    `except OSError` around the /doc route's read lets one bad byte 500 that
    doc instead of 404ing like any other unreadable one — and must not take
    a readable sibling in the same group down with it."""
    mem = docsources.memory_dir(repo, home=home)
    mem.mkdir(parents=True)
    (mem / "MEMORY.md").write_text("# index")
    (mem / "bad.md").write_bytes(b"\xff not valid utf-8")
    (mem / "good.md").write_text("---\nname: good-fact\n---\nbody")
    groups = docsources.discover(repo / ".eyeball", home=home)
    docs = groups[0]["docs"]
    bad = next(d for d in docs if Path(d["path"]).name == "bad.md")
    good = next(d for d in docs if Path(d["path"]).name == "good.md")

    r = client.get(f"/doc/{bad['id']}")
    assert r.status_code == 404
    assert str(mem / "bad.md") not in r.text

    r = client.get(f"/doc/{good['id']}")
    assert r.status_code == 200
    assert "body" in r.text


def test_unreadable_doc_404s_without_leaking_its_path(repo, home, client):
    path = repo / "CLAUDE.md"
    path.write_text("# x")
    doc = docsources.discover(repo / ".eyeball", home=home)[0]["docs"][0]
    os.chmod(path, 0o000)
    try:
        if os.access(path, os.R_OK):
            pytest.skip("running as a user that ignores file permissions (e.g. root)")
        r = client.get(f"/doc/{doc['id']}")
        assert r.status_code == 404
        assert str(path) not in r.text
    finally:
        os.chmod(path, 0o644)
