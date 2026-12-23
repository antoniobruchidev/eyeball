"""scripts/build-release.sh, run on a small made-up repository with its own git
history. npm and uv are stand-ins, so nothing is downloaded or built for real."""

import hashlib
import json
import os
import shutil
import subprocess
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.2.3"
WHEEL = f"eyeball-{VERSION}-py3-none-any.whl"
FILES = ["SHA256SUMS", "constraints.txt", WHEEL, "release-notes.md"]
NOTES = "### Added\n\n- The new thing.\n\n### Fixed\n\n- The old thing."
CHANGELOG = f"""# Changelog

## [Unreleased]

- Not yet.

## [{VERSION}] - 2020-01-02

{NOTES}

## [1.2.2] - 2020-01-01

- Before.
"""
REPOSITORY = "antoniobruchidev/eyeball"

# `npm run build` writes where vite does: ../src/eyeball/static, seen from web/.
NPM = r"""#!/bin/bash
echo "npm $* in $PWD" >>"$CALLS"
[ ! -e "$FAKE/npm-fails" ] || { echo "npm ERR! no network" >&2; exit 1; }
if [ "$*" = "run build" ]; then
  mkdir -p ../src/eyeball/static
  for page in index manager; do
    [ -e "$FAKE/no-$page" ] || echo page >"../src/eyeball/static/$page.html"
  done
fi
"""
# The wheel is all of src/, as hatchling also takes what .gitignore hides there.
UV = r"""#!/bin/bash
echo "uv $* in $PWD" >>"$CALLS"
[ ! -e "$FAKE/uv-$1-fails" ] || { echo "error: uv $1" >&2; exit 2; }
case "$1" in
  --version) echo "uv 0.12.3" ;;
  build)
    while [ $# -gt 1 ]; do [ "$1" != --out-dir ] || out="$2"; shift; done
    mkdir -p "$out"
    python3 -I - "$1/src" "$out/eyeball-$(cat "$FAKE/version")-py3-none-any.whl" <<'END'
import sys, zipfile
from pathlib import Path
with zipfile.ZipFile(sys.argv[2], "w") as wheel:
    for path in sorted(Path(sys.argv[1]).rglob("*")):
        wheel.write(path, path.relative_to(sys.argv[1]))
END
    ;;
  lock) [ "$*" = "lock --check" ] || exit 97 ;;
  export) echo "httpx==0.28.1" ;;
  *) exit 97 ;;
esac
"""


class Repo:
    def __init__(self, base: Path):
        self.dir, self.fake, self.bin = base / "a repo", base / "fake", base / "bin"
        self.log = base / "calls.log"
        for folder in (self.fake, self.bin, self.dir / "scripts", self.dir / "web",
                       self.dir / "src/eyeball"):
            folder.mkdir(parents=True)
        (self.fake / "version").write_text(VERSION)
        shutil.copy(ROOT / "scripts/build-release.sh", self.dir / "scripts")
        self.versions()
        self.write("CHANGELOG.md", CHANGELOG)
        self.write(".gitignore", "/dist-release/\nsrc/eyeball/static/\nweb/.env.local\n")
        self.write("src/eyeball/__init__.py", "")
        for name, body in (("npm", NPM), ("uv", UV), ("gh", '#!/bin/bash\necho gh >>"$CALLS"\n')):
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        self.env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(base), "CALLS": str(self.log),
                    "FAKE": str(self.fake), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
                    **{f"GIT_{who}_{what}": "t@example.com" for who in ("AUTHOR", "COMMITTER")
                       for what in ("NAME", "EMAIL")}}
        self.git("init", "-q", "-b", "main")
        self.commit()

    def write(self, name: str, text: str) -> None:
        (self.dir / name).write_text(text)

    def versions(self, script=VERSION, project=VERSION, web=VERSION) -> None:
        self.write("scripts/install.sh", f'#!/bin/bash\nVERSION="{script}"\n')
        self.write("pyproject.toml", f'[project]\nname = "eyeball"\nversion = "{project}"\n')
        self.write("web/package.json", f'{{\n  "name": "web",\n  "version": "{web}",\n  "x": 1\n}}\n')

    def git(self, *words: str) -> str:
        return subprocess.run(["git", *words], cwd=self.dir, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "x")

    def build(self, *words: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["/bin/bash", str(self.dir / "scripts/build-release.sh"), *(words or (VERSION,))],
            cwd=self.fake, env=self.env, capture_output=True, text=True, timeout=60)

    def calls(self) -> str:
        return self.log.read_text() if self.log.exists() else ""

    def made(self) -> list[str]:
        out = self.dir / "dist-release"
        return sorted(p.name for p in out.iterdir()) if out.exists() else []

    def refused(self, says: str, *words: str) -> None:
        r = self.build(*words)
        assert r.returncode == 1 and says in r.stderr, r.stdout + r.stderr
        assert "npm" not in self.calls() and self.made() == []


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path)


def test_every_place_has_the_same_version():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    web = json.loads((ROOT / "web/package-lock.json").read_text())
    assert [p["version"] for p in lock["package"] if p["name"] == "eyeball"] == [project]
    assert json.loads((ROOT / "web/package.json").read_text())["version"] == project
    assert web["version"] == web["packages"][""]["version"] == project
    assert f'\nVERSION="{project}"\n' in (ROOT / "scripts/install.sh").read_text()


def test_the_files_of_a_release(repo):
    r = repo.build()
    assert r.returncode == 0, r.stderr
    out = repo.dir / "dist-release"
    assert repo.made() == FILES
    assert (out / "constraints.txt").read_text() == "httpx==0.28.1\n"
    assert (out / "SHA256SUMS").read_text() == "".join(
        f"{hashlib.sha256((out / name).read_bytes()).hexdigest()}  {name}\n"
        for name in (WHEEL, "constraints.txt"))
    for name in FILES:
        assert (out / name).stat().st_mode & 0o777 == 0o644
    assert "export --frozen --no-dev --no-emit-project --no-hashes" in repo.calls()
    assert [line.split(" in ")[0] for line in repo.calls().splitlines() if line[:3] == "npm"] == [
        "npm ci --include=dev", "npm run build"]


def test_nothing_is_published_and_the_commands_for_it_are_said(repo):
    r = repo.build()
    assert r.returncode == 0 and repo.git("tag") == "" and "gh" not in repo.calls().split()
    commit = repo.git("rev-parse", "HEAD")
    assert f"There is no tag v{VERSION} yet" in r.stdout
    # One command: after a push that was refused, nothing is released on somebody else's tag.
    last = [line.strip() for line in r.stdout.strip().splitlines()[-3:]]
    assert last[0] == f"git tag -a v{VERSION} -m 'Eyeball {VERSION}' {commit} &&"
    assert last[1] == f"git push https://github.com/{REPOSITORY}.git refs/tags/v{VERSION} &&"
    assert last[2].startswith(f"gh release create v{VERSION} --verify-tag --repo {REPOSITORY} ")
    assert " --notes-file dist-release/release-notes.md " in last[2]
    for name in FILES[:3]:
        assert last[2].count(f"dist-release/{name}") == 1


def test_the_notes_are_the_section_of_the_changelog(repo):
    assert repo.build().returncode == 0
    assert (repo.dir / "dist-release/release-notes.md").read_text() == f"{NOTES}\n"


@pytest.mark.parametrize("text", [
    CHANGELOG.replace(f"[{VERSION}]", "[1.2.4]"), CHANGELOG.replace(f"[{VERSION}]", "[1x2.3]"),
    CHANGELOG.replace(NOTES, "")])
def test_without_a_section_in_the_changelog_nothing_is_built(repo, text):
    repo.write("CHANGELOG.md", text)
    repo.commit()
    repo.refused(f"CHANGELOG.md says nothing about {VERSION}")


def test_the_last_section_of_the_changelog_counts_too(repo):
    repo.write("CHANGELOG.md", CHANGELOG.split("## [1.2.2]")[0])
    repo.commit()
    assert repo.build().returncode == 0
    assert (repo.dir / "dist-release/release-notes.md").read_text() == f"{NOTES}\n"


@pytest.mark.parametrize("annotated", [False, True])
def test_a_tag_on_this_commit_is_fine(repo, annotated):
    repo.git("tag", *(["-a", "-m", "x"] if annotated else []), f"v{VERSION}")
    r = repo.build()
    assert r.returncode == 0 and "no tag" not in r.stdout and "git tag -a" not in r.stdout


@pytest.mark.parametrize("annotated", [False, True])
def test_a_tag_on_another_commit_is_refused(repo, annotated):
    repo.git("tag", *(["-a", "-m", "x"] if annotated else []), f"v{VERSION}")
    repo.commit()
    repo.refused(f"The tag v{VERSION} is on another commit")


@pytest.mark.parametrize("where,name", [
    ("script", "scripts/install.sh"), ("project", "pyproject.toml"), ("web", "web/package.json")])
def test_another_version_is_refused(repo, where, name):
    repo.versions(**{where: "1.2.4"})
    repo.commit()
    repo.refused(f"{name} has version 1.2.4, not {VERSION}")


@pytest.mark.parametrize("words", [("1.2",), ("v1.2.3",), (VERSION, "more"), ("1.2.3\n4",)])
def test_what_is_no_version_is_refused(repo, words):
    repo.refused("usage: scripts/build-release.sh X.Y.Z", *words)


@pytest.mark.parametrize("change", ["edited", "staged", "new", "deleted"])
def test_uncommitted_changes_are_refused(repo, change):
    if change == "new":
        repo.write("src/eyeball/extra.py", "")
    elif change == "deleted":
        (repo.dir / "src/eyeball/__init__.py").unlink()
    else:
        repo.write("src/eyeball/__init__.py", "x = 1\n")
        if change == "staged":
            repo.git("add", "-A")
    repo.refused("The checkout has changes")


def test_what_git_does_not_track_never_gets_in(repo):
    (repo.dir / "src/eyeball/static").mkdir()
    repo.write("src/eyeball/static/old-build.js", "old")
    repo.write("web/.env.local", "VITE_SECRET=1")
    r = repo.build()
    assert r.returncode == 0, r.stderr
    with zipfile.ZipFile(repo.dir / "dist-release" / WHEEL) as wheel:
        assert sorted(n for n in wheel.namelist() if not n.endswith("/")) == [
            "eyeball/__init__.py", "eyeball/static/index.html", "eyeball/static/manager.html"]
    # The page was built in the copy, not where somebody works.
    assert f" in {repo.dir}/web\n" not in repo.calls()


def _an_earlier_release(repo) -> None:
    assert repo.build().returncode == 0


@pytest.mark.parametrize("page", ["index", "manager"])
def test_a_wheel_without_a_page_is_refused(repo, page):
    _an_earlier_release(repo)
    (repo.fake / f"no-{page}").touch()
    r = repo.build()
    assert r.returncode == 1 and f": eyeball/static/{page}.html is not in it" in r.stderr
    assert repo.made() == []  # nor what an earlier run made, to be published by mistake


def test_a_web_page_that_cannot_be_built_leaves_nothing(repo):
    _an_earlier_release(repo)
    (repo.fake / "npm-fails").touch()
    r = repo.build()
    assert r.returncode == 1 and "Nothing was released" in r.stderr
    assert repo.made() == []


@pytest.mark.parametrize("step,says", [
    ("build", "The wheel could not be built"),
    ("export", "could not be read from uv.lock"),
    ("lock", "uv.lock does not fit pyproject.toml")])
def test_a_uv_that_fails_leaves_nothing(repo, step, says):
    _an_earlier_release(repo)
    (repo.fake / f"uv-{step}-fails").touch()
    r = repo.build()
    assert r.returncode == 1 and says in r.stderr and "Nothing was released" in r.stderr
    assert repo.made() == []


def test_the_lock_is_checked_in_what_is_released(repo):
    assert repo.build().returncode == 0
    calls = [line.split(" in ") for line in repo.calls().splitlines() if line[:3] == "uv "]
    names = [call[0].split()[1] for call in calls]
    assert names.index("lock") < names.index("export")
    assert "/dist-release/.build." in calls[names.index("lock")][1]


def test_a_wheel_of_another_name_is_refused(repo):
    (repo.fake / "version").write_text("9.9.9")
    r = repo.build()
    assert r.returncode == 1 and WHEEL in r.stderr and repo.made() == []


@pytest.mark.parametrize("name", ["npm", "uv"])
def test_a_missing_program_is_named(repo, name):
    # Not /usr/bin: the program may be installed there too.
    (repo.bin / name).unlink()
    for tool in ("dirname", "git", "python3"):
        (repo.bin / tool).symlink_to(shutil.which(tool, path="/usr/bin:/bin"))
    repo.env["PATH"] = str(repo.bin)
    repo.refused(f"needs {name}")


def test_the_script_can_be_run():
    assert os.access(ROOT / "scripts/build-release.sh", os.X_OK)
