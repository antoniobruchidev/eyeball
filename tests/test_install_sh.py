"""scripts/install.sh, run as `curl ... | bash` runs it: the script on standard
input, and a terminal (a pseudo-terminal here) for the questions. Nothing real is
reached: it sees a made-up root and home, and a PATH that holds only stand-ins
and a few harmless file tools."""

import fcntl
import hashlib
import os
import pty
import shlex
import shutil
import subprocess
import termios
import threading
from dataclasses import dataclass
from pathlib import Path

import pytest

from eyeball import runner

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "install.sh"
VERSION = "0.4.0"
RELEASES = "https://github.com/antoniobruchidev/eyeball/releases/download"
# How it installs Eyeball. The settings for uv in the package count only in its own folder: without the option a second
# Claude Code, of 312 MB, comes along.
OURS = "uv tool install --force --no-binary-package claude-agent-sdk"
AGAIN = "curl -fsSL https://antoniobruchi.dev/install/eyeball.sh | bash"
WHEEL = f"eyeball-{VERSION}-py3-none-any.whl"
UBUNTU = 'PRETTY_NAME="Ubuntu 24.04.3 LTS"\nID=ubuntu\nVERSION_ID="24.04"\n'
FEDORA = 'PRETTY_NAME="Fedora Linux 42"\nID=fedora\nVERSION_ID=42\n'

# The only real programs the script can find.
REAL_TOOLS = ["cat", "chmod", "cp", "dirname", "flock", "mkdir", "mktemp", "mv", "readlink",
              "rm", "sh", "sha256sum"]
# Reaching one of these fails the test.
FORBIDDEN = ["sudo", "su", "systemctl", "loginctl", "python3", "git", "claude", "tailscale"]
WORLD = {
    "id": 'case "$1" in -u) echo 1000 ;; *) exit 9 ;; esac',
    "uname": 'case "$1" in -s) echo Linux ;; -m) echo x86_64 ;; *) exit 9 ;; esac',
    "getconf": 'case "$1" in LONG_BIT) echo 64 ;; GNU_LIBC_VERSION) echo glibc 2.39 ;; esac',
    "df": 'echo "Filesystem 1024-blocks Used Available Capacity Mounted on"\n'
          'echo "/dev/sda1 100000000 10000000 90000000 10% /"',
    "curl": r"""
while [ $# -gt 0 ]; do case "$1" in -o) to="$2"; shift ;; https://*) url="$1" ;; esac; shift; done
[ -e "$FAKE/release/${url##*/}" ] || exit 22
cp "$FAKE/release/${url##*/}" "$to" """,
    "uv": r"""
tools="${UV_TOOL_DIR:-$HOME/.local/share/uv/tools}"
case "$*" in
  --version) echo "uv 0.12.3" ;;
  "tool dir") case "$tools" in /*) echo "$tools" ;; *) echo "$PWD/$tools" ;; esac ;;
  "tool dir --bin") echo "${UV_TOOL_BIN_DIR:-$HOME/.local/bin}" ;;
  "tool update-shell")
    [ -e "$FAKE/said-before-update-shell" ] || cp "$FAKE/out" "$FAKE/said-before-update-shell"
    echo "# uv" >>"$HOME/.bashrc" ;;
  "tool install "*)
    [ ! -e "$FAKE/uv-fails" ] || { echo "error: no space" >&2; exit 2; }
    for wheel; do :; done
    [ -s "$wheel" ] && [ -s constraints.txt ] || { echo "UNSTUBBED uv: no files" >>"$CALLS"; exit 97; }
    mkdir -p "$tools/eyeball/bin" "$HOME/.local/bin"
    cp "$FAKE/eyeball" "$tools/eyeball/bin/eyeball"
    rm -f "$HOME/.local/bin/eyeball"
    "$FAKE/ln" -s "$tools/eyeball/bin/eyeball" "$HOME/.local/bin/eyeball"
    printf '[tool]\nrequirements = [{ name = "eyeball", path = "%s" }]\n' "$wheel" >"$tools/eyeball/uv-receipt.toml" ;;
  *) echo "UNSTUBBED uv $*" >>"$CALLS"; exit 97 ;;
esac""",
}
EYEBALL = r"""
if [ "$*" = "setup --help" ]; then [ ! -e "$FAKE/eyeball-broken" ]; exit; fi
{ printf '%s\n' "$@"; } >"$FAKE/setup-got"
readlink /proc/self/fd/0 >"$FAKE/setup-stdin"
echo "$PATH" >"$FAKE/setup-path"
echo "$PWD" >"$FAKE/setup-folder"
echo "$TMPDIR"/* >"$FAKE/setup-temporary"
if [ -e "$FAKE/setup-code" ]; then exit "$(cat "$FAKE/setup-code")"; fi
rm -f "$HOME/.config/eyeball/upgrade-unfinished" """


@dataclass
class Result:
    code: int
    out: str  # standard output and errors
    asked: str  # what only the terminal got
    calls: list[str]

    @property
    def said(self) -> str:
        return self.out + self.asked

    def called(self, name: str) -> list[str]:
        return [call for call in self.calls if call.split(" ")[0] == name]


class Machine:
    """A made-up computer. Its folders have spaces in their names on purpose."""

    def __init__(self, base: Path):
        self.root, self.home = base / "the root", base / "the home"
        self.fake, self.bin, self.log = base / "fake", base / "bin", base / "calls.log"
        self.work = self.home / "a project"
        for folder in (self.root / "etc", self.work, self.fake / "tmp", self.fake / "release"):
            folder.mkdir(parents=True)
        (self.root / ".eyeball-test-root").touch()
        (self.root / "etc/os-release").write_text(UBUNTU)
        self.stubs = dict(WORLD)
        self.tools = list(REAL_TOOLS)
        self.env = {}
        self.path = []  # more folders for the PATH
        (self.fake / "ln").symlink_to(shutil.which("ln", path="/usr/bin:/bin"))
        self.stub(self.fake / "eyeball", EYEBALL, "eyeball")
        self.publish()

    @property
    def tool(self) -> Path:
        return self.home / ".local/share/uv/tools/eyeball"

    @property
    def command(self) -> Path:
        return self.home / ".local/bin/eyeball"

    @property
    def note(self) -> Path:
        return self.home / ".config/eyeball/upgrade-unfinished"

    def stub(self, path: Path, body: str, name: str) -> None:
        path.unlink(missing_ok=True)
        path.write_text(f'#!/bin/bash\necho "{name} $*" >>"$CALLS"\n'
                        'case "$(readlink /proc/$$/fd/0) $1" in "/dev/null "*|"/dev/tty setup") ;;\n'
                        f'*) echo "UNSTUBBED {name} reads standard input" >>"$CALLS" ;; esac\n'
                        f'[ ! -e /proc/$$/fd/9 ] || echo "UNSTUBBED {name} has the lock" >>"$CALLS"\n'
                        f"{body}\n")
        path.chmod(0o755)

    def publish(self) -> None:
        files = {WHEEL: b"the wheel", "constraints.txt": b"httpx==1.0\n"}
        for name, data in files.items():
            (self.fake / "release" / name).write_bytes(data)
        self.sums("".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n"
                          for name, data in files.items()))

    def sums(self, text: str) -> None:
        (self.fake / "release" / "SHA256SUMS").write_text(text)

    def without_uv(self) -> None:
        """uv is not here; its installer puts it in the usual folder."""
        self.stub(self.fake / "the-uv", self.stubs.pop("uv"), "uv")
        (self.fake / "release" / "install.sh").write_text(
            'echo "uv-installer" >>"$CALLS"\nmkdir -p "$HOME/.local/bin"\n'
            'cp "$FAKE/the-uv" "$HOME/.local/bin/uv"\n')

    def has(self, source: str, more: str = "") -> None:
        """An Eyeball that uv installed from `source`, as its receipt has it."""
        (self.tool / "bin").mkdir(parents=True)
        self.command.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(self.fake / "eyeball", self.tool / "bin/eyeball")
        self.command.symlink_to(self.tool / "bin/eyeball")
        (self.tool / "uv-receipt.toml").write_text(
            f'[tool]\nrequirements = [{{ name = "eyeball"{source} }}]\n{more}python = "3.13"\n')

    def was_set_up(self) -> None:
        """The repo manager's list, which a setup that came that far leaves."""
        self.note.parent.mkdir(parents=True, exist_ok=True)
        (self.note.parent / "manager.json").write_text("{}")

    def has_release(self, version: str) -> None:
        self.has(f', path = "/tmp/eyeball-install.Ab12xY/eyeball-{version}-py3-none-any.whl"',
                 'constraints = [\n    { name = "eyeball", git = "https://wrong.example.com" },\n]\n')

    def cut_short(self, *lines: str) -> None:
        self.note.parent.mkdir(parents=True, exist_ok=True)
        self.note.write_text("".join(f"{line}\n" for line in lines))

    def environment(self) -> dict[str, str]:
        shutil.rmtree(self.bin, ignore_errors=True)
        self.bin.mkdir()
        for name in FORBIDDEN:
            self.stub(self.bin / name, f'echo "UNSTUBBED {name} $*" >>"$CALLS"; exit 97', name)
        for name in self.tools:
            (self.bin / name).symlink_to(shutil.which(name, path="/usr/bin:/bin"))
        for name, body in self.stubs.items():
            self.stub(self.bin / name, body, name)
        self.log.write_text("")
        for left in self.fake.glob("setup-[!c]*"):
            left.unlink()
        return {"PATH": ":".join(map(str, [self.bin, *self.path])), "HOME": str(self.home),
                "TMPDIR": str(self.fake / "tmp"), "LANG": "it_IT.UTF-8", "CALLS": str(self.log),
                "FAKE": str(self.fake), "EYEBALL_TEST_ROOT": str(self.root), **self.env}

    def files(self) -> dict[str, object]:
        """Everything in the made-up root and home, to show that a run changed nothing."""
        return {str(p): os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() else None
                for top in (self.root, self.home) for p in top.rglob("*")}

    def run(self, answers: str = "", terminal: bool = True, press: str = "") -> Result:
        """With `press`, Ctrl-C is typed once that file is there, or that was asked."""
        env = self.environment()
        main, side = pty.openpty()
        modes = termios.tcgetattr(side)
        modes[3] &= ~termios.ECHO
        termios.tcsetattr(side, termios.TCSANOW, modes)
        name = os.ttyname(side)

        def own_terminal():  # the first one that the leader of a session opens becomes its own
            if terminal:
                os.close(os.open(name, os.O_RDWR))

        # Then the end of the input: never a test that hangs.
        os.write(main, answers.encode() + (b"" if press else b"\x04" * 10))
        asked: list[bytes] = []

        def drain() -> None:
            try:
                while chunk := os.read(main, 4096):
                    asked.append(chunk)
            except OSError:  # the last holder closed the terminal
                pass

        done = threading.Event()

        def press_it() -> None:
            while not (self.fake / press).exists() and press.encode() not in b"".join(asked):
                if done.wait(0.02):
                    return
            os.write(main, b"\x03")

        threads = [threading.Thread(target=drain)]
        if press:
            threads.append(threading.Thread(target=press_it))
        for thread in threads:
            thread.start()
        try:
            with (self.fake / "out").open("w") as out:
                r = subprocess.run(
                    ["/bin/bash"], input=SCRIPT.read_text(), text=True, env=env, cwd=self.work,
                    stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
                    preexec_fn=own_terminal, timeout=60)
        finally:
            done.set()
            os.close(side)
            for thread in threads:
                thread.join(10)
            os.close(main)
        result = Result(r.returncode, (self.fake / "out").read_text(), b"".join(asked).decode().replace("\r\n", "\n"),
                        self.log.read_text().splitlines())
        print(result.out, result.asked, *result.calls, sep="\n")  # for a test that fails
        for wrong in ("command not found", "unbound variable", "syntax error"):
            assert wrong not in result.out
        assert "UNSTUBBED" not in "\n".join(result.calls)
        assert list((self.fake / "tmp").iterdir()) == []  # nothing temporary is left
        return result

    def refused(self, says: str, **how) -> Result:
        before = self.files()
        r = self.run(**how)
        assert r.code == 1 and says in r.out and "Nothing was changed." in r.out
        assert self.files() == before and not r.called("curl") and self.handed_over() is None
        return r

    def handed_over(self) -> list[str] | None:
        """What `eyeball setup` was given, if it was started."""
        got = self.fake / "setup-got"
        return got.read_text().splitlines() if got.exists() else None


@pytest.fixture
def machine(tmp_path):
    return Machine(tmp_path)


def _installs(r: Result) -> list[str]:
    return [call for call in r.called("uv") if call.startswith("uv tool install")]


# -- the download of the script itself -------------------------------------------------


def test_cut_short_it_runs_nothing(machine):
    lines = SCRIPT.read_text().splitlines(keepends=True)
    assert lines[-1] == 'main "$@"\n'
    env, before = machine.environment(), machine.files()
    for n in range(0, len(lines), 10):
        subprocess.run(["/bin/bash"], input="".join(lines[:n]), text=True, env=env,
                       cwd=machine.work, capture_output=True, start_new_session=True, timeout=30)
        assert machine.log.read_text() == "", f"cut after line {n}"
    assert machine.files() == before


def test_the_version_is_on_a_line_of_its_own():
    assert f'VERSION="{VERSION}"' in SCRIPT.read_text().splitlines()


def test_a_test_variable_set_by_accident_stops_it(machine):
    (machine.root / ".eyeball-test-root").unlink()
    assert machine.refused("EYEBALL_TEST_ROOT").calls == []


# -- the checks: nothing changes -------------------------------------------------------


@pytest.mark.parametrize("name,body,says", [
    ("id", "echo 0", "not as root"),
    ("uname", "echo Darwin", "macOS yet"),
    ("uname", "echo MINGW64_NT-10.0", "Windows"),
    ("uname", '[ "$1" = -s ] && echo Linux || echo armv7l', "armv7l"),
    ("getconf", '[ "$1" = LONG_BIT ] && echo 64', "glibc"),
    ("getconf", "echo 32", "32-bit system"),
    ("df", 'echo "/dev/a b 100000000 99500000 1000000 99% /"', "1 GB free"),
])
def test_a_computer_that_does_not_fit_is_refused(machine, name, body, says):
    machine.stubs[name] = body
    machine.refused(says)


@pytest.mark.parametrize("env", [{}, {"POSIXLY_CORRECT": "1"}])
def test_without_a_terminal_it_is_refused(machine, env):
    machine.env = env
    machine.refused("needs a terminal", terminal=False)


def test_a_home_folder_that_cannot_be_read_is_said(machine):
    """In posix mode bash would end there without a word."""
    machine.env = {"POSIXLY_CORRECT": "1"}
    machine.home.chmod(0o300)
    try:
        r = machine.run()
    finally:
        machine.home.chmod(0o700)
    assert r.code == 1 and "cannot be read" in r.out


@pytest.mark.parametrize("tool", ["curl", "flock"])
def test_without_a_tool_it_is_refused(machine, tool):
    machine.stubs.pop(tool, None)
    machine.tools = [name for name in machine.tools if name != tool]
    machine.refused(f"the command {tool}")


def test_a_second_copy_is_refused(machine):
    held = os.open(machine.home, os.O_RDONLY)
    try:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        machine.refused("already running in another terminal")
    finally:
        os.close(held)


@pytest.mark.parametrize("system,told", [
    (UBUNTU, False), ("ID=debian\nVERSION_ID=\"12\"", False), (FEDORA, True), ("", True),
    ("ID=debian\nPRETTY_NAME='Debian 11'\nVERSION_ID=11\n", True),
    ("ID=debian\nPRETTY_NAME='Debian sid'\n", True)])
def test_another_linux_goes_on(machine, system, told):
    (machine.root / "etc/os-release").write_text(system)
    r = machine.run()
    assert r.code == 0 and machine.handed_over() == ["setup"]
    assert ("isn't tested on" in r.out) is told
    if system == FEDORA:
        assert "isn't tested on Fedora Linux 42." in r.out


# -- uv --------------------------------------------------------------------------------


@pytest.mark.parametrize("answers", ["\n", "n\n", ""])
def test_no_to_uv_stops_and_says_how_to_go_on(machine, answers):
    machine.without_uv()
    before = machine.files()
    r = machine.run(answers)
    assert r.code == 1 and machine.files() == before and not r.called("curl")
    assert "https://astral.sh/uv/install.sh" in r.out and r.out.endswith(f"\n  {AGAIN}\n")


def test_yes_to_uv_installs_it_and_uses_it(machine):
    machine.without_uv()
    r = machine.run("maybe\ny\n")
    assert r.code == 0 and machine.handed_over() == ["setup"]
    assert "Please answer y or n." in r.asked
    assert r.calls.index("uv-installer") < r.calls.index(_installs(r)[0])
    assert "https://astral.sh/uv/install.sh" in r.called("curl")[0]


def test_a_uv_that_only_fails_is_no_uv(machine):
    """pyenv leaves one like that for each program of its versions."""
    machine.without_uv()
    machine.stubs["uv"] = "echo 'pyenv: uv: command not found' >&2; exit 127"
    r = machine.run("y\n")
    assert r.code == 0 and "uv-installer" in r.calls and machine.handed_over() == ["setup"]


def test_a_uv_that_works_in_the_present_folder_only_is_no_uv(machine):
    """A shim of pyenv does, where the folder has a .python-version. The install
    runs in another one."""
    machine.without_uv()
    machine.stubs["uv"] = (f'[ "$PWD" = "{machine.work}" ] || {{ echo "uv: command not found, '
                           f'says pyenv" >&2; exit 127; }}' + WORLD["uv"])
    r = machine.run("y\n")
    assert r.code == 0 and "uv-installer" in r.calls and machine.handed_over() == ["setup"]


COLOURED = r"""
if [ -n "${FORCE_COLOR:-}${CLICOLOR_FORCE:-}" ]; then
  case "$*" in "tool dir"*|"tool update-shell") printf '\033[36m%s\033[39m\n' "$HOME/.local/x"; exit ;; esac
fi"""


@pytest.mark.parametrize("name", ["FORCE_COLOR", "CLICOLOR_FORCE"])
def test_a_uv_that_colours_what_it_prints_still_finds_the_present_one(machine, name):
    machine.env = {name: "1"}
    machine.stubs["uv"] = COLOURED + WORLD["uv"]
    machine.has(', directory = "/home/me/eyeball"')
    before = machine.files()
    r = machine.run("\n")
    assert "Eyeball is installed here from the folder /home/me/eyeball." in r.out
    assert r.code == 0 and machine.files() == before


@pytest.mark.parametrize("which", ["tool dir", "tool dir --bin"])
@pytest.mark.parametrize("prints", ["\\033[36m/x\\033[39m", "x/y", "", "/x\\n/y"])
def test_a_folder_of_uv_that_is_no_path_stops_it(machine, which, prints):
    machine.stubs["uv"] = (f'[ "$*" != "{which}" ] || {{ printf \'{prints}\\n\'; exit; }}'
                           + WORLD["uv"])
    machine.has(', directory = "/home/me/eyeball"')
    machine.refused("where it puts programs")


def test_after_uv_was_installed_it_does_not_say_that_nothing_changed(machine):
    machine.stubs["uv"] = '[ "$*" != "tool dir" ] || { echo x/y; exit; }' + WORLD["uv"]
    machine.without_uv()
    r = machine.run("y\n")
    assert r.code == 1 and "where it puts programs" in r.out
    assert "Nothing was changed" not in r.out and r.out.endswith(f"\n  {AGAIN}\n")


def test_a_uv_that_is_too_old_says_how_to_update_it(machine):
    machine.stubs["uv"] = '[ "$1" = --version ]'
    before = machine.files()
    r = machine.run()
    assert r.code == 1 and machine.files() == before
    assert "uv self update" in r.out and "the way you installed it" in r.out


@pytest.mark.parametrize("installer,says", [
    ("exit 3", "uv could not be installed"), ("true", "uv was not found"), ("", "arrived empty")])
def test_an_installer_of_uv_that_fails(machine, installer, says):
    machine.without_uv()
    (machine.fake / "release/install.sh").write_text(installer)
    r = machine.run("y\n")
    assert r.code == 1 and says in r.out and r.out.endswith(f"\n  {AGAIN}\n")


# -- a fresh install -------------------------------------------------------------------


def test_a_fresh_install(machine):
    r = machine.run()
    assert r.code == 0 and r.asked == ""
    assert [call.split()[-1] for call in r.called("curl")] == [
        f"{RELEASES}/v{VERSION}/{name}" for name in ("SHA256SUMS", WHEEL, "constraints.txt")]
    assert all("--proto =https --proto-redir =https" in call and "--speed-time" in call
               for call in r.called("curl"))
    [install] = _installs(r)
    assert install.startswith(f"{OURS} --python 3.13 "
                              "--constraints constraints.txt /")
    assert install.endswith(f"/{WHEEL}")
    assert [call for call in r.calls if "update-shell" in call or "eyeball " in call][-2:] == [
        "uv tool update-shell", "eyeball setup"]
    assert "can take a few minutes" in r.out and not machine.note.exists()
    # What it does to the shell is said before, and what follows from it after.
    before = (machine.fake / "said-before-update-shell").read_text()
    assert "Adding that folder to the PATH in your shell's settings" in before
    assert "open from now on" in r.out and "open from now on" not in before
    assert (machine.fake / "setup-stdin").read_text() == "/dev/tty\n"
    assert (machine.fake / "setup-folder").read_text() == f"{machine.work}\n"
    assert (machine.fake / "setup-temporary").read_text() == f"{machine.fake}/tmp/*\n"
    # The hooks of the projects run `eyeball` with the PATH that setup had.
    assert (machine.fake / "setup-path").read_text().endswith(f":{machine.command.parent}\n")


@pytest.mark.parametrize("slash", ["", "/"])
def test_the_shell_is_left_alone_where_it_knows_the_folder(machine, slash):
    machine.env = {"PATH": f"{machine.bin}:{machine.command.parent}{slash}"}
    r = machine.run()
    assert r.code == 0 and "uv tool update-shell" not in r.calls and "PATH" not in r.out
    assert (machine.fake / "setup-path").read_text().count(str(machine.command.parent)) == 1


@pytest.mark.parametrize("output,says", [
    ("error: X is not in PATH, but the Bash configuration files are already up-to-date",
     "open from now on"),
    ("error: unknown shell", "always use")])
def test_a_shell_that_cannot_be_changed_does_not_stop_it(machine, output, says):
    machine.stubs["uv"] = (f'[ "$*" != "tool update-shell" ] || {{ echo "{output}" >&2; exit 2; }}'
                           + WORLD["uv"])
    r = machine.run()
    assert r.code == 0 and machine.handed_over() == ["setup"] and says in r.out


@pytest.mark.parametrize("sums", [
    "", "not a checksum\n", f"{'0' * 64}  {WHEEL}\n{'0' * 64}  constraints.txt\n",
    f"{hashlib.sha256(b'the wheel').hexdigest()}  {WHEEL}\n",  # not one for constraints.txt
    f"{hashlib.sha256(b'the wheel').hexdigest()}  {WHEEL}\n{'0' * 64}  constraints.txt\n",
    f"{hashlib.sha256(b'the wheel').hexdigest()}  other-{WHEEL}\n"])
def test_a_wrong_or_missing_checksum_installs_nothing(machine, sums):
    machine.sums(sums)
    before = machine.files()
    r = machine.run()
    assert r.code == 1 and "checksum" in r.out and r.out.endswith(f"\n  {AGAIN}\n")
    assert _installs(r) == [] and machine.files() == before


@pytest.mark.parametrize("name", ["SHA256SUMS", WHEEL, "constraints.txt"])
def test_an_interrupted_download_is_not_used(machine, name):
    machine.stubs["curl"] = WORLD["curl"] + (
        f'\ncase "$url" in */{name}) echo half >"$to"; exit 18 ;; esac')
    before = machine.files()
    r = machine.run()
    assert r.code == 1 and f"/{name}\n" in r.out and r.out.endswith(f"\n  {AGAIN}\n")
    assert _installs(r) == [] and machine.files() == before
    machine.stubs["curl"] = WORLD["curl"]
    assert machine.run().code == 0 and machine.handed_over() == ["setup"]


@pytest.mark.parametrize("problem,says", [
    ("uv-fails", "could not be installed"), ("eyeball-broken", "does not run")])
def test_an_install_that_fails(machine, problem, says):
    (machine.fake / problem).touch()
    r = machine.run()
    assert r.code == 1 and says in r.out and r.out.endswith(f"\n  {AGAIN}\n")
    assert machine.handed_over() is None


@pytest.mark.parametrize("code", [1, 130])
def test_a_setup_that_stops_names_the_command(machine, code):
    (machine.fake / "setup-code").write_text(str(code))
    r = machine.run()
    assert r.code == code and r.out.endswith(f"\n  {AGAIN}\n")


@pytest.mark.parametrize("where", ["curl", "uv", "setup"])
def test_ctrl_c(machine, where):
    wait = 'cat /dev/null >"$FAKE/waits"; read -r -t 20 _ <> <(:); exit 9\n'
    if where == "uv":
        machine.stubs["uv"] = f'case "$*" in "tool install"*) {wait} ;; esac\n' + WORLD["uv"]
    elif where == "curl":
        machine.stubs["curl"] = wait
    else:
        machine.stub(machine.fake / "eyeball",
                     f'[ "$*" = "setup --help" ] && exit\ntrap "exit 130" INT\n{wait}', "eyeball")
    r = machine.run(press="waits")
    assert r.code == 130
    if where == "curl":
        assert r.out.endswith("Stopped. Nothing was changed.\n")
    else:
        assert r.out.endswith(f"\n  {AGAIN}\n")


@pytest.mark.parametrize("asks", ["uv", "folder"])
def test_ctrl_c_at_a_question(machine, asks):
    machine.without_uv() if asks == "uv" else machine.has(', directory = "/home/me/eyeball"')
    before = machine.files()
    r = machine.run(press="[y/N]")
    assert r.code == 130 and r.out.endswith("Stopped. Nothing was changed.\n")
    assert machine.files() == before and not r.called("curl")


def test_ctrl_c_that_setup_deals_with_is_no_failure(machine):
    """It ends the wait for another device, for example."""
    machine.stub(machine.fake / "eyeball", '[ "$*" = "setup --help" ] && exit\ntrap "exit 0" INT\n'
                 'cat /dev/null >"$FAKE/waits"; read -r -t 20 _ <> <(:); exit 9', "eyeball")
    r = machine.run(press="waits")
    assert r.code == 0 and "Stopped" not in r.out and AGAIN not in r.out


# -- an Eyeball that is here already -----------------------------------------------------


def test_the_same_release_goes_straight_to_setup(machine):
    machine.has_release(VERSION)
    r = machine.run()
    assert r.code == 0 and machine.handed_over() == ["setup"] and r.asked == ""
    assert not r.called("curl") and _installs(r) == []


def test_the_same_release_needs_no_uv(machine):
    machine.has_release(VERSION)
    machine.without_uv()
    r = machine.run()
    assert r.code == 0 and machine.handed_over() == ["setup"] and "always use" in r.out


def test_the_same_release_that_does_not_run_is_installed_again(machine):
    machine.has_release(VERSION)
    machine.was_set_up()
    machine.command.unlink()
    (machine.fake / "setup-code").write_text("1")  # so that the note stays
    r = machine.run()
    # What runs has lost its files, so setup must restart it as after an upgrade.
    assert machine.handed_over() == ["setup", "--upgraded"]
    assert machine.note.read_text() == f"{VERSION}\n\n"
    assert "--reinstall --python" in _installs(r)[0]


def test_a_first_install_that_does_not_run_is_still_a_first_one(machine):
    machine.has_release(VERSION)
    machine.command.unlink()
    r = machine.run()
    # Nothing was ever set up, so setup has its first questions to ask.
    assert r.code == 0 and machine.handed_over() == ["setup"] and not machine.note.exists()
    assert "--reinstall --python" in _installs(r)[0]


def test_an_upgrade_cut_short_that_does_not_run_keeps_its_way_back(machine):
    machine.has_release(VERSION)
    machine.command.unlink()
    machine.cut_short(VERSION, BACK[1])
    assert machine.run().code == 0 and machine.handed_over() == ["setup", "--upgraded", *BACK]


@pytest.mark.parametrize("name,uv", [
    ("UV_TOOL_DIR", True), ("UV_TOOL_BIN_DIR", True), ("UV_TOOL_DIR", False),
    ("UV_TOOL_BIN_DIR", False), ("XDG_DATA_HOME", False), ("XDG_BIN_HOME", False),
    ("XDG_CONFIG_HOME", True), ("XDG_CONFIG_HOME", False)])
def test_a_variable_with_half_a_path_is_named(machine, name, uv):
    if not uv:
        machine.without_uv()
    machine.env = {name: "some/folder"}
    r = machine.refused(f"{name} is set to a path that does not start with /")
    assert f"Unset {name}, or give it a path that starts with /" in r.out
    assert "run the same command again" in r.out


@pytest.mark.parametrize("name", ["XDG_DATA_HOME", "XDG_BIN_HOME"])
def test_half_a_path_that_uv_passes_over_stops_nothing(machine, name):
    machine.env = {name: "some/folder"}
    assert machine.run().code == 0


def test_a_newer_release_stops(machine):
    machine.has_release("0.10.0")  # newer than 0.4.0, though not as text
    machine.refused("Eyeball 0.10.0 is installed, which is newer than the 0.4.0")


def _old(version: str) -> str:
    return f"{RELEASES}/v{version}/eyeball-{version}-py3-none-any.whl"


@pytest.mark.parametrize("by_address", [False, True])
def test_an_older_release_is_upgraded(machine, by_address):
    if by_address:  # after somebody went back to it
        machine.has(f', url = "{_old("0.1.9")}"')
    else:
        machine.has_release("0.1.9")
    r = machine.run("y\n")
    assert r.code == 0 and "Upgrade Eyeball 0.1.9 to 0.4.0? [y/N]" in r.asked
    assert "Your checks, their history and your settings stay." in r.out
    # With the libraries that it was tested with, like the install.
    assert machine.handed_over() == [
        "setup", "--upgraded", "--previous",
        f"{OURS} --python 3.13 --constraints {RELEASES}/v0.1.9/constraints.txt "
        f"{_old('0.1.9')}"]


@pytest.mark.parametrize("source", ["older", "folder"])
@pytest.mark.parametrize("answers", ["\n", "no\n", ""])
def test_no_leaves_the_present_one(machine, source, answers):
    if source == "older":
        machine.has_release("0.1.9")
    else:
        machine.has(', directory = "/home/me/eyeball"')
    before = machine.files()
    r = machine.run(answers)
    assert r.code == 0 and "Nothing was changed." in r.out and machine.files() == before
    assert not r.called("curl") and machine.handed_over() is None


@pytest.mark.parametrize("source,named,words", [
    (', directory = "/home/me/eyeball"', "the folder /home/me/eyeball.", ["/home/me/eyeball"]),
    (", directory = \"/home/me/it's; rm -rf ~ $(id) `id`\"", "the folder /home/me/it's; rm",
     ["/home/me/it's; rm -rf ~ $(id) `id`"]),
    (", directory = '/home/me/a\\b'", "the folder /home/me/a\\b", ["/home/me/a\\b"]),
    (', directory = "/home/me/è"', "the folder /home/me/è", ["/home/me/è"]),
    (', editable = "/home/me/my app"', "follows every change",
     ["--editable", "/home/me/my app"]),
    (', git = "https://example.com/x/eyeball"', "the git repository https://example.com/x/eyeball.",
     ["git+https://example.com/x/eyeball"]),
    (', extras = ["x"], git = "https://example.com/x/eyeball?subdirectory=in&rev=feat%2Fone"',
     "(feat/one)", ["git+https://example.com/x/eyeball@feat/one#subdirectory=in"]),
    (', git = "ssh://git@example.com/x/eyeball.git?rev=v1"', "ssh://git@example.com",
     ["git+ssh://git@example.com/x/eyeball.git@v1"]),
    (', url = "https://example.com/eyeball-0.4.0-py3-none-any.whl"', "the address https://example",
     ["https://example.com/eyeball-0.4.0-py3-none-any.whl"]),
])
def test_another_source_is_named_and_its_command_kept(machine, source, named, words):
    machine.has(source)
    r = machine.run("y\n")
    assert r.code == 0 and "Eyeball is installed here from the " in r.out and named in r.out
    assert "Your checks, their history and your settings stay." in r.out
    assert "Replace it with the release 0.4.0? [y/N]" in r.asked
    setup, upgraded, previous, command = machine.handed_over()
    assert (setup, upgraded, previous) == ("setup", "--upgraded", "--previous")
    # What a shell makes of it when the person pastes it.
    assert shlex.split(command) == [*OURS.split(), *words]
    pasted = subprocess.run(["/bin/bash", "-c", f"uv() {{ printf '%s\\n' \"$@\"; }}; {command}"],
                            capture_output=True, text=True, env={"PATH": ""}).stdout
    assert pasted.splitlines() == [*OURS.split()[1:], *words]


@pytest.mark.parametrize("source,command", [
    (', git = "https://me:s3cret@example.com/x?rev=v1"',
     f"{OURS} git+https://example.com/x@v1"),
    (', git = "https://s3cret@example.com/x"', f"{OURS} git+https://example.com/x"),
    (', git = "ssh://me:s3cret@example.com/x"', f"{OURS} git+ssh://me@example.com/x"),
    (', url = "https://example.com/eyeball.whl?key=s3cret"', None)])
def test_a_password_in_an_address_goes_nowhere(machine, source, command):
    machine.has(source)
    (machine.fake / "setup-code").write_text("1")  # so that the note stays
    r = machine.run("y\n")
    assert machine.handed_over() == ["setup", "--upgraded", *(["--previous", command] if command else [])]
    assert "s3cret" not in r.said + "".join(r.calls) + machine.note.read_text()


@pytest.mark.parametrize("source,named", [
    ("", "a package index"), (', specifier = "==0.1"', "a package index"),
    (', directory = """/home/it\'s a "dir""""', "cannot make out"),
    (', directory = "/home/\\u001b[2J"', "cannot make out"),
    (', directory = "/home/{x}"', "cannot make out"), (', path = "/gone/eyeball.whl"', "the file /gone")])
def test_a_source_without_a_way_back_says_so(machine, source, named):
    machine.has(source)
    r = machine.run("y\n")
    assert named in r.out and "cannot give you a command" in r.out
    assert r.code == 0 and machine.handed_over() == ["setup", "--upgraded"]


def test_a_receipt_on_several_lines_is_read(machine):
    machine.has("")
    (machine.tool / "uv-receipt.toml").write_text(
        '[tool]\nrequirements = [\n    { name = "other", directory = "/no" },\n'
        '    { name = "eyeball", directory = "/home/me/eyeball" },\n]\n')
    machine.run("y\n")
    assert machine.handed_over()[-1] == f"{OURS} /home/me/eyeball"


@pytest.mark.parametrize("where", ["on the PATH", "where uv puts its own"])
def test_an_eyeball_that_uv_did_not_install_stops_it(machine, tmp_path, where):
    folder = tmp_path / "venv" if where == "on the PATH" else machine.command.parent
    folder.mkdir(parents=True)
    machine.path = [folder] if where == "on the PATH" else []
    machine.stub(folder / "eyeball", "exit 9", "eyeball")
    machine.has("") if where == "on the PATH" else None
    r = machine.refused(str(folder / "eyeball"))
    assert not r.called("eyeball") and r.asked == ""


def test_a_link_left_by_an_install_that_was_cut_short_is_no_other_program(machine):
    machine.command.parent.mkdir(parents=True)
    machine.command.symlink_to(machine.tool / "bin/eyeball")
    assert machine.run().code == 0 and machine.handed_over() == ["setup"]


# -- an upgrade that was cut short -------------------------------------------------------

BACK = ["--previous", f"{OURS} /home/me/eyeball"]


def test_an_upgrade_cut_short_in_setup_is_still_one(machine):
    machine.has(', directory = "/home/me/eyeball"')
    (machine.fake / "setup-code").write_text("130")
    assert machine.run("y\n").code == 130 and machine.handed_over() == ["setup", "--upgraded", *BACK]
    assert machine.note.read_text() == f"{VERSION}\n{BACK[1]}\n"
    assert machine.note.stat().st_mode & 0o777 == 0o600
    (machine.fake / "setup-code").unlink()
    r = machine.run()
    assert r.code == 0 and not r.called("curl") and r.asked == ""
    assert machine.handed_over() == ["setup", "--upgraded", *BACK]
    machine.run()
    assert machine.handed_over() == ["setup"]


def test_an_upgrade_that_uv_did_not_finish(machine):
    machine.has(', directory = "/home/me/eyeball"')
    (machine.fake / "uv-fails").touch()
    r = machine.run("y\n")
    assert r.code == 1 and f"To go back to the Eyeball you had before, run:\n    {BACK[1]}" in r.out
    shutil.rmtree(machine.tool)  # as far as uv came
    (machine.fake / "uv-fails").unlink()
    r = machine.run()
    assert r.code == 0 and r.asked == "" and "cut short" in r.out
    assert machine.handed_over() == ["setup", "--upgraded", *BACK]


@pytest.mark.parametrize("lines,back", [
    (["0.1.9", BACK[1]], BACK[1]),
    (["0.1.8", BACK[1]], "v0.1.9/"),  # somebody went back since
    (["0.1.9", ""], "v0.1.9/")])
def test_a_second_upgrade_goes_back_to_the_last_version_that_worked(machine, lines, back):
    """The one that is installed was never set up to the end."""
    machine.has_release("0.1.9")
    machine.cut_short(*lines)
    assert machine.run("y\n").code == 0
    assert back in machine.handed_over()[-1]


def test_the_guide_names_the_way_back_as_it_is_printed(machine):
    machine.has_release("0.1.9")
    machine.run("y\n")
    printed = machine.handed_over()[-1].replace("0.1.9", "0.2.0")
    assert f"\n{printed}\n" in (SCRIPT.parents[1] / "docs/installing.md").read_text()


@pytest.mark.parametrize("previous,units,named", [
    (BACK[1], ["eyeball-manager.service", "eyeball-repo@.service"], 3),
    (BACK[1], ["eyeball-manager.service"], 1), (BACK[1], [], 0),
    (f"{OURS} --python 3.13 --constraints {RELEASES}/v0.2.0/constraints.txt "
     f"{RELEASES}/v0.2.0/x.whl",
     ["eyeball-manager.service"], 0)])
def test_the_way_back_stops_the_services_that_an_old_version_cannot_run(
        machine, previous, units, named):
    machine.cut_short(VERSION, previous)  # setup came as far as to make them
    folder = machine.home / ".config/systemd/user"
    folder.mkdir(parents=True)
    for unit in units:
        (folder / unit).write_text(f"{runner.MARKER}\n[Unit]\n")
    (machine.fake / "uv-fails").touch()
    r = machine.run()
    assert r.code == 1 and f"    {previous}\n" in r.out
    before, after = r.out.split(previous)
    assert before.count("    systemctl --user ") == named
    assert ("has no repo manager, as 0.1.0 has none" in before) is bool(named)
    # One that was moved to the manager is off, and nothing else would start it again.
    assert ("systemctl --user enable --now eyeball@my-app.service" in after) is bool(named)


@pytest.mark.parametrize("kind", ["other", "later line", "link", "link to nowhere", "folder"])
def test_the_way_back_never_stops_a_service_of_the_persons_own(machine, kind):
    machine.cut_short(VERSION, BACK[1])
    folder = machine.home / ".config/systemd/user"
    folder.mkdir(parents=True)
    for unit in ("eyeball-manager.service", "eyeball-repo@.service"):
        file = folder / unit
        if kind == "folder":
            file.mkdir()
        elif kind == "link to nowhere":
            file.symlink_to(folder / "gone")
        elif kind == "link":
            (folder / "mine").write_text(f"{runner.MARKER}\n[Unit]\n")
            file.symlink_to(folder / "mine")
        else:
            file.write_text("[Unit]\n" + (f"{runner.MARKER}\n" if kind == "later line" else ""))
    (machine.fake / "uv-fails").touch()
    r = machine.run()
    assert r.code == 1 and f"    {BACK[1]}\n" in r.out
    assert "systemctl" not in r.out and "0.1.0" not in r.out


@pytest.mark.parametrize("lines,given", [
    (["0.1.9", BACK[1]], []), (["x"], []), ([], []),
    ([VERSION], ["--upgraded"]), ([VERSION, "rm -rf ~"], ["--upgraded"]),
    ([VERSION, "uv tool install --force \x1b[2J"], ["--upgraded"])])
def test_a_note_that_does_not_fit(machine, lines, given):
    machine.has_release(VERSION)
    machine.cut_short(*lines)
    assert machine.run().code == 0 and machine.handed_over() == ["setup", *given]


def test_an_upgrade_that_cannot_be_noted_changes_nothing(machine):
    machine.has_release("0.1.9")
    machine.note.parent.parent.mkdir()
    machine.note.parent.write_text("in the way")
    before = machine.files()
    r = machine.run("y\n")
    assert r.code == 1 and "could not be noted" in r.out and machine.files() == before
