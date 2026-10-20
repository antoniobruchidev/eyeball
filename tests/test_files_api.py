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


def test_tree_from_worktree(client, git_repo, run_git, tmp_path):
    wt = tmp_path / "wt"
    run_git(git_repo, "worktree", "add", "-b", "side", str(wt))
    (wt / "only_here.py").write_text("z = 1\n")
    run_git(wt, "add", "only_here.py")
    run_git(wt, "commit", "-m", "side")
    body = client.get("/api/files/tree", params={"checkout": str(wt)}).json()
    assert body["branch"] == "side"
    assert body["checkout"] == str(wt.resolve())
    assert "only_here.py" in {f["path"] for f in body["files"]}
    main = client.get("/api/files/tree").json()
    assert "only_here.py" not in {f["path"] for f in main["files"]}
    r = client.get("/api/files/tree", params={"checkout": "/tmp"})
    assert r.status_code == 404 and r.json()["detail"] == "that checkout is gone"


def test_tree_and_content_name_the_same_main_checkout(client, git_repo, eyeball_dir, run_git):
    """The tree's checkout is what a task's files report, so one file opens one viewer."""
    tree = client.get("/api/files/tree").json()
    tid = _task_in_new_commit(eyeball_dir, git_repo, run_git, ["a.py"])
    task_files = client.get(f"/api/tasks/{tid}/files").json()
    content = client.get("/api/files/content", params={"path": "a.py"}).json()
    assert tree["checkout"] == task_files["checkout"] == content["checkout"]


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


def test_raw_text_carries_nosniff(client):
    assert client.get("/api/files/raw", params={"path": "a.py"}).headers["x-content-type-options"] == "nosniff"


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


def _task_in_new_commit(eyeball_dir, git_repo, run_git, files):
    (git_repo / "b.py").write_text("b = 1\n")
    (git_repo / "a.py").write_text("print(3)\n")
    run_git(git_repo, "add", "-A")
    run_git(git_repo, "commit", "-m", "work")
    branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=git_repo,
                            check=True, capture_output=True, text=True).stdout.strip()
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        return store.create_task(conn, title="t", path="/t", what_to_check="w", files=files,
                                 branch=branch, commit_sha=_head(git_repo))["id"]
    finally:
        conn.close()


def _sql(eyeball_dir, sql, *args):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def test_task_files_declared_and_undeclared(client, eyeball_dir, git_repo, run_git):
    tid = _task_in_new_commit(eyeball_dir, git_repo, run_git, ["a.py", "gone.py"])
    body = client.get(f"/api/tasks/{tid}/files").json()
    assert body["anchored"] is True
    assert body["checkout"] == str(git_repo)
    rows = {r["path"]: r for r in body["files"]}
    assert [r["path"] for r in body["files"]][:2] == ["a.py", "gone.py"]
    assert rows["a.py"]["declared"] and rows["a.py"]["openable"] and rows["a.py"]["reason"] is None
    assert rows["a.py"]["test"] is False
    assert rows["gone.py"]["declared"] and not rows["gone.py"]["openable"]
    assert rows["gone.py"]["reason"] == "not a file git tracks here"
    assert rows["b.py"]["declared"] is False and rows["b.py"]["openable"] is True


def test_undeclared_files_never_list_a_secret(client, eyeball_dir, git_repo, run_git):
    (git_repo / "prod.env").write_text("K=1\n")
    (git_repo / "keys" / "id_rsa").write_text("k\n")
    (git_repo / "pem").mkdir()
    (git_repo / "pem" / "server.pem").write_text("k\n")
    run_git(git_repo, "add", "-f", "-A")
    tid = _task_in_new_commit(eyeball_dir, git_repo, run_git, ["a.py"])
    paths = [r["path"] for r in client.get(f"/api/tasks/{tid}/files").json()["files"]]
    assert "b.py" in paths
    assert not any("id_rsa" in p or p.endswith(".pem") for p in paths)
    assert "prod.env" not in paths


def test_unanchored_task_lists_only_declared(client, eyeball_dir, git_repo, run_git):
    tid = _task_in_new_commit(eyeball_dir, git_repo, run_git, ["a.py"])
    _sql(eyeball_dir, "UPDATE tasks SET commit_anchored = 0 WHERE id = ?", tid)
    body = client.get(f"/api/tasks/{tid}/files").json()
    assert body["anchored"] is False
    assert [r["path"] for r in body["files"]] == ["a.py"]


def test_task_files_unknown_task_and_missing_commit(client, eyeball_dir, git_repo, run_git):
    assert client.get("/api/tasks/999/files").status_code == 404
    tid = _task_in_new_commit(eyeball_dir, git_repo, run_git, ["a.py"])
    _sql(eyeball_dir, "UPDATE tasks SET commit_sha = ? WHERE id = ?", "0" * 40, tid)
    body = client.get(f"/api/tasks/{tid}/files").json()
    assert [r["path"] for r in body["files"]] == ["a.py"]


@pytest.mark.parametrize("token", ["tester-tok", "probe-tok"])
def test_task_files_refused_for_tester(eyeball_dir, token):
    assert _dashboard(eyeball_dir, token).get("/api/tasks/1/files").status_code == 403


@pytest.mark.parametrize("route", ["/api/files/tree", "/api/files/content?path=a.py",
                                   "/api/files/raw?path=a.py", "/api/tasks"])
def test_a_rebound_host_cannot_read_source_or_the_queue(eyeball_dir, route):
    # DNS rebinding: the attacker's own name resolving to loopback. Loopback
    # needs no login, so only the Host guard stands here, terminal or not.
    app = api.create_app(eyeball_dir, host_guard=True)
    with TestClient(app, base_url="http://localhost:7317", headers=DASHBOARD) as c:
        assert c.get(route).status_code == 200
        rebound = {"host": "evil.example:7317", "origin": "http://evil.example:7317"}
        assert c.get(route, headers=rebound).status_code == 421
