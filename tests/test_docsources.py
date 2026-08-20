import subprocess
from pathlib import Path

import pytest

from eyeball import docsources


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "myrepo"
    (root / ".eyeball").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def _write_memory(home, root, files):
    mem = docsources.memory_dir(root, home=home)
    mem.mkdir(parents=True)
    for name, text in files.items():
        (mem / name).write_text(text)
    return mem


def test_slug_maps_every_non_alphanumeric_to_dash():
    assert docsources.slug(Path("/media/dev/eyeball_tracker")) == \
        "-media-dev-eyeball-tracker"


def test_repo_toplevel_promotes_a_subdir(repo):
    sub = repo / "apps" / "api"
    sub.mkdir(parents=True)
    assert docsources.repo_toplevel(sub) == repo.resolve()


def test_a_non_git_dir_stands_as_itself(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert docsources.repo_toplevel(plain) == plain.resolve()


def test_discover_finds_claude_md_and_memory(repo, tmp_path):
    home = tmp_path / "home"
    (repo / "CLAUDE.md").write_text("# rules")
    _write_memory(home, repo, {
        "MEMORY.md": "# index\n- [One](one.md)",
        "one.md": "---\nname: one-fact\ndescription: a fact\n---\nbody",
    })
    groups = docsources.discover(repo / ".eyeball", home=home)
    assert [g["scope"] for g in groups] == ["repo"]
    kinds = [(d["kind"], d["title"]) for d in groups[0]["docs"]]
    assert kinds == [
        ("claude_md", "CLAUDE.md"),
        ("memory_index", "MEMORY.md"),
        ("memory", "one-fact"),
    ]
    assert groups[0]["docs"][2]["description"] == "a fact"


def test_a_root_with_nothing_yields_no_group(repo, tmp_path):
    groups = docsources.discover(repo / ".eyeball", home=tmp_path / "home")
    assert groups == []


def test_service_cwds_bring_their_own_repo(repo, tmp_path):
    other = tmp_path / "backend"
    (other / "apps" / "api").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    (other / "CLAUDE.md").write_text("# backend rules")
    (repo / ".eyeball" / "services.json").write_text(
        '{"services": [{"name": "api", '
        '"start": [{"cmd": "true"}], '
        f'"cwd": "{other}/apps/api"}}]}}'
    )
    groups = docsources.discover(repo / ".eyeball", home=tmp_path / "home")
    assert [g["scope"] for g in groups] == ["api"]
    assert groups[0]["docs"][0]["kind"] == "claude_md"
    assert groups[0]["root"] == str(other.resolve())


def test_broken_services_json_still_yields_the_repo_group(repo, tmp_path):
    (repo / "CLAUDE.md").write_text("# rules")
    (repo / ".eyeball" / "services.json").write_text("{not json")
    groups = docsources.discover(repo / ".eyeball", home=tmp_path / "home")
    assert [g["scope"] for g in groups] == ["repo"]


def test_find_doc_roundtrips_and_stales_honestly(repo, tmp_path):
    home = tmp_path / "home"
    (repo / "CLAUDE.md").write_text("# rules")
    groups = docsources.discover(repo / ".eyeball", home=home)
    doc_id = groups[0]["docs"][0]["id"]
    found = docsources.find_doc(repo / ".eyeball", doc_id, home=home)
    assert found["title"] == "CLAUDE.md"
    assert found["group"]["scope"] == "repo"
    (repo / "CLAUDE.md").unlink()
    assert docsources.find_doc(repo / ".eyeball", doc_id, home=home) is None


def test_memory_dir_only_takes_top_level_md(repo, tmp_path):
    home = tmp_path / "home"
    mem = _write_memory(home, repo, {"MEMORY.md": "x", "note.txt": "no"})
    (mem / "sub").mkdir()
    (mem / "sub" / "deep.md").write_text("no")
    groups = docsources.discover(repo / ".eyeball", home=home)
    titles = [d["title"] for d in groups[0]["docs"]]
    assert titles == ["MEMORY.md"]


def test_invalid_utf8_memory_file_degrades_instead_of_raising(repo, tmp_path):
    """A stray non-UTF-8 byte in an agent-written memory file must not take
    discover() down for the whole group: UnicodeDecodeError is a ValueError,
    not an OSError, so a bare `except OSError` around the frontmatter read
    lets it propagate and 500 every doc in every scope. It degrades to a
    filename-titled doc instead, same as a file with no frontmatter block."""
    home = tmp_path / "home"
    mem = docsources.memory_dir(repo, home=home)
    mem.mkdir(parents=True)
    (mem / "MEMORY.md").write_text("# index")
    (mem / "bad.md").write_bytes(b"\xff not valid utf-8")
    groups = docsources.discover(repo / ".eyeball", home=home)
    assert [g["scope"] for g in groups] == ["repo"]
    titles = {d["title"] for d in groups[0]["docs"]}
    assert "bad" in titles  # filename stem, frontmatter unreadable
