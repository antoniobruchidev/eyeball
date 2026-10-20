import pytest

from eyeball import files
from eyeball.errors import NotFound, PermissionDenied


def test_tracked_lists_odd_names(git_repo):
    got = files.tracked(git_repo)
    assert "odd name 'q'.py" in got
    assert "-dash.py" in got
    assert "ünï.md" in got
    assert "untracked.py" not in got


def test_resolve_refuses_untracked(git_repo):
    with pytest.raises(NotFound):
        files.resolve(git_repo, "untracked.py")


@pytest.mark.parametrize("rel", ["../x", "/etc/passwd", "web/../../x", "link_out"])
def test_resolve_refuses_escapes(git_repo, rel):
    with pytest.raises((NotFound, PermissionDenied)):
        files.resolve(git_repo, rel)


@pytest.mark.parametrize("rel", ["config/.env.local", "keys/id_ed25519", ".eyeball/db.sqlite"])
def test_resolve_refuses_secrets(git_repo, rel):
    with pytest.raises(PermissionDenied):
        files.resolve(git_repo, rel)


@pytest.mark.parametrize("rel", [
    ".env", "a/.env.production", "x.pem", "x.key", "x.p12", "x.pfx", "x.jks",
    "x.keystore", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
    ".eyeball/config.json", ".npmrc", ".pypirc", ".netrc",
])
def test_is_secret_true(rel):
    assert files.is_secret(rel)


@pytest.mark.parametrize("rel", ["env.py", "docs/.env.md", "keyboard.ts", ".env.example"])
def test_is_secret_false(rel):
    assert not files.is_secret(rel)


@pytest.mark.parametrize("cat,names", [
    ("python", ["a.py"]),
    ("ts", ["a.ts", "a.tsx"]),
    ("js", ["a.js", "a.mjs", "a.cjs", "a.jsx"]),
    ("css", ["a.css"]),
    ("html", ["a.html"]),
    ("markdown", ["a.md"]),
    ("config", ["a.json", "a.toml", "a.yaml", "a.yml", "a.ini", ".gitignore", ".python-version"]),
    ("image", ["a.png", "a.jpg", "a.jpeg", "a.gif", "a.webp", "a.svg"]),
    ("audio", ["a.mp3", "a.m4a", "a.wav", "a.ogg"]),
    ("video", ["a.mp4", "a.webm", "a.mov"]),
    ("lock", ["uv.lock", "package-lock.json", "yarn.lock", "pnpm-lock.yaml"]),
    ("other", ["Makefile"]),
])
def test_category_table(cat, names):
    for n in names:
        assert files.category(n) == cat, n


def test_is_test_table():
    for rel in ["tests/test_x.py", "x_test.py", "a.test.ts", "a.spec.tsx", "tests/conftest.py"]:
        assert files.is_test(rel), rel
    for rel in ["testing.md", "contest.py"]:
        assert not files.is_test(rel), rel


def test_read_text(git_repo):
    r = files.read(git_repo, "a.py")
    assert r["kind"] == "text"
    assert r["text"] == (git_repo / "a.py").read_text()
    assert r["lines"] == 2
    assert r["truncated"] is False


def test_read_truncates_big_text(git_repo):
    r = files.read(git_repo, "big.log")
    assert r["truncated"] is True
    assert len(r["text"]) == files.TEXT_LIMIT
    assert r["size"] == 3_000_000


def test_read_nul_is_binary(git_repo):
    r = files.read(git_repo, "nul.py")
    assert r["kind"] == "binary"
    assert r["text"] is None


def test_read_svg_and_html_are_text(git_repo, run_git):
    (git_repo / "i.svg").write_text("<svg/>\n")
    (git_repo / "p.html").write_text("<p>hi</p>\n")
    run_git(git_repo, "add", "i.svg", "p.html")
    assert files.read(git_repo, "i.svg")["kind"] == "text"
    assert files.read(git_repo, "p.html")["kind"] == "text"


def test_read_png_is_image_without_text(git_repo):
    r = files.read(git_repo, "pic.png")
    assert r["kind"] == "image"
    assert r["text"] is None


def test_checkouts_and_worktree(git_repo, run_git, tmp_path):
    wt = tmp_path / "wt"
    run_git(git_repo, "worktree", "add", str(wt), "-b", "feat")
    (wt / "sub").mkdir()
    got = files.checkouts(git_repo)
    assert git_repo.resolve() in got and wt.resolve() in got
    assert files.checkout_for(git_repo, str(wt)) == wt.resolve()
    assert files.checkout_for(git_repo, None) == git_repo
    with pytest.raises(NotFound):
        files.checkout_for(git_repo, "/tmp")
    assert files.checkout_containing(git_repo, wt / "sub") == wt.resolve()
    assert files.checkout_containing(git_repo, tmp_path) == git_repo
    assert files.checkout_for_branch(git_repo, "feat") == wt.resolve()
    assert files.checkout_for_branch(git_repo, "nope") == git_repo


def test_head(git_repo):
    branch, sha = files.head(git_repo)
    assert branch == "main" and len(sha) == 40


def test_no_git_degrades(tmp_path):
    assert files.checkouts(tmp_path) == [tmp_path]
    assert files.tracked(tmp_path) == []
