import subprocess

from eyeball import manifest


def test_parse_root_and_dirs():
    text = (
        "## (root)/\n\n- `a.py` — Does A. <!--hash:1234abcd-->\n\n"
        "## web/src/\n\n- `App.tsx` — Root. <!--hash:deadbeef-->\n"
    )
    assert manifest.parse(text) == {
        "a.py": ("Does A.", "1234abcd"),
        "web/src/App.tsx": ("Root.", "deadbeef"),
    }


def test_parse_skips_malformed_lines():
    text = (
        "## (root)/\n"
        "- `nohash.py` — No hash here.\n"
        "- nobackticks.py — Plain. <!--hash:1234abcd-->\n"
        "Some prose line.\n"
        "- `dup.py` — First. <!--hash:11111111-->\n"
        "- `dup.py` — Second. <!--hash:22222222-->\n"
    )
    assert manifest.parse(text) == {"dup.py": ("Second.", "22222222")}


def test_summary_with_dashes_and_backticks():
    text = "## (root)/\n- `a.py` — Runs `go` — then stops — fast. <!--hash:1234abcd-->\n"
    assert manifest.parse(text) == {"a.py": ("Runs `go` — then stops — fast.", "1234abcd")}


def _hash8(repo, rel):
    out = subprocess.run(
        ["git", "hash-object", "--", rel], cwd=repo, check=True, capture_output=True, text=True
    )
    return out.stdout.strip()[:8]


def test_staleness(git_repo):
    h = _hash8(git_repo, "a.py")
    (git_repo / "FILETREE.md").write_text(f"## (root)/\n- `a.py` — A. <!--hash:{h}-->\n")
    assert manifest.summaries(git_repo) == {"a.py": {"summary": "A.", "stale": False}}
    (git_repo / "a.py").write_text("changed\n")
    assert manifest.summaries(git_repo) == {"a.py": {"summary": "A.", "stale": True}}


def test_staleness_in_subdir_and_odd_names(git_repo):
    lines = "## (root)/\n"
    for rel in ("odd name 'q'.py", "-dash.py", "ünï.md"):
        lines += f"- `{rel}` — S. <!--hash:{_hash8(git_repo, rel)}-->\n"
    lines += f"## docs/\n- `x.md` — X. <!--hash:{_hash8(git_repo, 'docs/x.md')}-->\n"
    (git_repo / "FILETREE.md").write_text(lines)
    (git_repo / "docs" / "x.md").write_text("# changed\n")
    result = manifest.summaries(git_repo)
    assert result["docs/x.md"]["stale"] is True
    assert all(not result[r]["stale"] for r in ("odd name 'q'.py", "-dash.py", "ünï.md"))


def test_deleted_file_does_not_crash(git_repo):
    h = _hash8(git_repo, "a.py")
    (git_repo / "FILETREE.md").write_text(f"## (root)/\n- `a.py` — A. <!--hash:{h}-->\n")
    (git_repo / "a.py").unlink()
    assert manifest.summaries(git_repo)["a.py"]["stale"] is False


def test_missing_manifest_is_none(git_repo):
    assert manifest.summaries(git_repo) is None


def test_unknown_paths_ignored(git_repo):
    (git_repo / "FILETREE.md").write_text("## (root)/\n- `ghost.py` — G. <!--hash:12345678-->\n")
    assert manifest.summaries(git_repo) == {}
