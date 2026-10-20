import subprocess

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, manifest, remoteauth, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
TOKENS = dict(remote_token="owner-tok", tester_token="tester-tok", probe_token="probe-tok")


@pytest.fixture
def eyeball_dir(git_repo):
    d = git_repo / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


def _client(app, token):
    c = TestClient(app, base_url="http://localhost", headers=DASHBOARD, follow_redirects=False)
    c.cookies.set(remoteauth.COOKIE, token)
    return c


def _dashboard(eyeball_dir, token):
    return _client(api.create_app(eyeball_dir, **TOKENS), token)


@pytest.fixture
def client(eyeball_dir):
    return _dashboard(eyeball_dir, "owner-tok")


def _head(repo):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True,
                          capture_output=True, text=True).stdout.strip()


def test_tree_lists_tracked_with_categories(client):
    r = client.get("/api/files/tree")
    assert r.status_code == 200
    body = r.json()
    by_path = {f["path"]: f for f in body["files"]}
    assert by_path["a.py"]["category"] == "python"
    assert by_path["a.py"]["size"] == 18
    assert "untracked.py" not in by_path
    assert "config/.env.local" not in by_path
    assert "keys/id_ed25519" not in by_path
    assert body["branch"] == "main"
    assert body["commit"]


def test_tree_summaries_when_manifest(client, git_repo, run_git):
    body = client.get("/api/files/tree").json()
    assert body["manifest"] is False
    assert all(f["summary"] is None and f["stale"] is False for f in body["files"])

    h = manifest.current_hashes(git_repo)["a.py"][:8]
    (git_repo / "FILETREE.md").write_text(f"## (root)/\n- `a.py` — prints numbers <!--hash:{h}-->\n")
    run_git(git_repo, "add", "FILETREE.md")
    run_git(git_repo, "commit", "-m", "manifest")
    body = client.get("/api/files/tree").json()
    assert body["manifest"] is True
    a = next(f for f in body["files"] if f["path"] == "a.py")
    assert a["summary"] == "prints numbers" and a["stale"] is False
    other = next(f for f in body["files"] if f["path"] == "docs/x.md")
    assert other["summary"] is None


def test_content_text_and_head(client, git_repo):
    r = client.get("/api/files/content", params={"path": "a.py"})
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "print(1)\nprint(2)\n"
    assert body["commit"] == _head(git_repo)
    assert body["checkout"] == str(git_repo)
    assert body["branch"] == "main"
    assert body["kind"] == "text"


def test_content_refusals(client):
    for path in ("../x", "untracked.py"):
        r = client.get("/api/files/content", params={"path": path})
        assert r.status_code == 404
        assert r.json()["detail"] == "not a file git tracks here"
    assert client.get("/api/files/content", params={"path": "config/.env.local"}).status_code == 403
    r = client.get("/api/files/content", params={"path": "a.py", "checkout": "/tmp"})
    assert r.status_code == 404
    assert r.json()["detail"] == "that checkout is gone"


def test_content_from_worktree(client, git_repo, run_git, tmp_path):
    wt = tmp_path / "wt"
    run_git(git_repo, "worktree", "add", "-b", "side", str(wt))
    (wt / "only_here.py").write_text("z = 1\n")
    run_git(wt, "add", "only_here.py")
    run_git(wt, "commit", "-m", "side")
    r = client.get("/api/files/content", params={"path": "only_here.py", "checkout": str(wt)})
    assert r.status_code == 200
    assert r.json()["text"] == "z = 1\n"
    assert r.json()["branch"] == "side"
    assert client.get("/api/files/content", params={"path": "only_here.py"}).status_code == 404


def test_deleted_after_send(client, git_repo, run_git):
    run_git(git_repo, "rm", "a.py")
    run_git(git_repo, "commit", "-m", "rm")
    r = client.get("/api/files/content", params={"path": "a.py"})
    assert r.status_code == 404
    assert r.json()["detail"] == "not a file git tracks here"


def test_raw_png_range(client):
    r = client.get("/api/files/raw", params={"path": "pic.png"}, headers={"Range": "bytes=0-3"})
    assert r.status_code == 206
    assert r.content == b"\x89PNG"
    assert r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_raw_refusals(client):
    assert client.get("/api/files/raw", params={"path": "config/.env.local"}).status_code == 403
    assert client.get("/api/files/raw", params={"path": "untracked.py"}).status_code == 404


@pytest.mark.parametrize("token", ["tester-tok", "probe-tok"])
def test_tester_and_probe_refused(eyeball_dir, token):
    c = _dashboard(eyeball_dir, token)
    for url in ("/api/files/tree", "/api/files/content?path=a.py", "/api/files/raw?path=a.py"):
        assert c.get(url).status_code == 403


def _bare(eyeball_dir, token):
    """A client without the dashboard header, as an <img> tag would be."""
    c = TestClient(api.create_app(eyeball_dir, **TOKENS), base_url="http://localhost",
                   follow_redirects=False)
    c.cookies.set(remoteauth.COOKIE, token)
    return c


def test_raw_needs_no_dashboard_header_for_the_owner(eyeball_dir):
    r = _bare(eyeball_dir, "owner-tok").get("/api/files/raw", params={"path": "pic.png"})
    assert r.status_code == 200
    assert r.content == b"\x89PNG\r\n\x1a\n\x00\x00"


@pytest.mark.parametrize("token", ["tester-tok", "probe-tok"])
def test_raw_still_refuses_restricted_roles_without_header(eyeball_dir, token):
    assert _bare(eyeball_dir, token).get("/api/files/raw", params={"path": "a.py"}).status_code == 403


def test_raw_html_is_inert(client, git_repo, run_git):
    (git_repo / "p.html").write_text("<script>alert(1)</script>")
    run_git(git_repo, "add", "p.html")
    run_git(git_repo, "commit", "-m", "html")
    r = client.get("/api/files/raw", params={"path": "p.html"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert r.headers["content-security-policy"] == "sandbox"
    assert r.headers["x-content-type-options"] == "nosniff"
