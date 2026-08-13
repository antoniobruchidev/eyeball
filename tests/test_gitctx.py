import subprocess

import pytest

from eyeball import gitctx


@pytest.fixture
def repo(tmp_path):
    def run(*args):
        subprocess.run(
            ["git", *args], cwd=tmp_path, check=True, capture_output=True
        )

    run("init", "-b", "main")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "Test")
    (tmp_path / "a.txt").write_text("hello")
    run("add", "-A")
    run("commit", "-m", "first")
    return tmp_path


def test_repo_root_found_from_a_subdirectory(repo):
    nested = repo / "src" / "deep"
    nested.mkdir(parents=True)
    assert gitctx.repo_root(nested) == repo


def test_repo_root_is_none_outside_a_repo(tmp_path):
    assert gitctx.repo_root(tmp_path) is None


def test_capture_returns_branch_and_sha(repo):
    branch, sha = gitctx.capture(repo)
    assert branch == "main"
    assert sha is not None and len(sha) == 40


def test_capture_outside_a_repo_returns_nones(tmp_path):
    assert gitctx.capture(tmp_path) == (None, None)


def test_capture_on_detached_head_has_no_branch(repo):
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True
    ).stdout.strip()
    subprocess.run(
        ["git", "checkout", sha], cwd=repo, check=True, capture_output=True
    )
    branch, got_sha = gitctx.capture(repo)
    assert branch is None
    assert got_sha == sha
