import errno
import io
import os
import signal
import stat
from contextlib import suppress
from pathlib import Path

import pytest

from eyeball.guide.person import GaveUp, Person, Result, Stop, find_program

from .fakes import Commands, Talk, Terminal, nothing_real  # noqa: F401

pytestmark = pytest.mark.usefixtures("nothing_real")

LINGER = ["loginctl", "enable-linger"]
URL = "https://example.com/install.sh"


# -- questions --------------------------------------------------------------


@pytest.mark.parametrize("default,hint", [(False, "[y/N]"), (True, "[Y/n]")])
def test_enter_gives_the_default(tmp_path, default, hint):
    talk = Talk(tmp_path, "")
    assert talk.person.yes("Go on?", default) is default
    assert f"Go on? {hint} " in talk.shown


def test_enter_is_no_unless_said_otherwise(tmp_path):
    assert Talk(tmp_path, "").person.yes("Go on?") is False


@pytest.mark.parametrize("typed,meant", [
    ("y", True), ("YES", True), (" yes ", True), ("n", False), ("No", False)])
def test_yes_and_no_in_any_case(tmp_path, typed, meant):
    assert Talk(tmp_path, typed).person.yes("Go on?", not meant) is meant


def test_any_other_answer_asks_again(tmp_path):
    talk = Talk(tmp_path, "sure", "yess", "y", "n")
    assert talk.person.yes("Go on?") is True
    assert talk.shown.count("Go on?") == 3 and talk.unused == "n\n"


def test_an_answer_or_the_suggestion(tmp_path):
    talk = Talk(tmp_path, " my-app ", "", "")
    assert talk.person.ask("Which name?", "eyeball") == "my-app"
    assert talk.person.ask("Which name?", "eyeball") == "eyeball"
    assert talk.person.ask("Which name?") == ""
    assert "Which name? [eyeball] " in talk.shown


@pytest.mark.parametrize("question", ["yes", "ask", "ask_folder", "ask_secret"])
def test_the_end_of_the_input_stops_setup(tmp_path, question):
    with pytest.raises(Stop, match="eyeball setup"):
        getattr(Talk(tmp_path).person, question)("Well?")


@pytest.mark.parametrize("typed,folder", [
    ("~/my-app/", "{home}/my-app/"),
    ("/srv/my app", "/srv/my app"),
    ("'/srv/my app' ", "/srv/my app"),  # as a file manager drops it on a terminal
    ("", "/srv/suggested"),
])
def test_a_folder_is_given_as_a_path(tmp_path, monkeypatch, typed, folder):
    monkeypatch.setenv("HOME", str(tmp_path))
    talk = Talk(tmp_path, typed)
    assert talk.person.ask_folder("Which?", "/srv/suggested") == folder.format(home=tmp_path)


# -- the log ----------------------------------------------------------------


def test_what_is_said_is_shown_and_logged(tmp_path):
    talk = Talk(tmp_path)
    talk.person.say("The manager runs.")
    assert talk.shown == "The manager runs.\n" and "The manager runs." in talk.logged


def test_links_are_shown_and_never_logged(tmp_path):
    talk = Talk(tmp_path)
    talk.person.show("http://127.0.0.1:7307/login?token=abc123")
    assert "token=abc123" in talk.shown and "abc123" not in talk.logged


def test_a_secret_is_nowhere_but_in_the_answer(tmp_path):
    commands = Commands({"tool": (1, "refused: s3cret word")})
    talk = Talk(tmp_path, " s3cret word ", commands=commands)
    assert talk.person.ask_secret("Password?") == " s3cret word "
    talk.person.run(["tool"])  # even when a program repeats it
    talk.person.say("It was s3cret word.")
    assert "refused: ***" in talk.logged and "s3cret" not in talk.logged


@pytest.mark.parametrize("secret", ["e", "it'", " ab"])
def test_a_short_secret_takes_its_whole_line_out_of_the_log(tmp_path, secret):
    """Replaced alone, the gaps in ordinary words would tell what it is."""
    talk = Talk(tmp_path, secret)
    talk.person.ask_secret("Password?")
    talk.person.say(f"The word {secret} here\nis blank")
    assert talk.logged.split(" ", 1)[1] == "***\nis blank\n"


def test_what_was_typed_is_not_logged_but_a_yes_is(tmp_path):
    talk = Talk(tmp_path, "pasted-token", "pasted-token", "y")
    talk.person.ask("Which name?")
    talk.person.yes("Go on?")
    assert "Go on? yes" in talk.logged and "pasted-token" not in talk.logged


def test_the_log_is_private_from_its_first_byte(tmp_path, monkeypatch):
    modes = []
    real = os.write

    def write(fd, data):
        modes.append(stat.S_IMODE(os.fstat(fd).st_mode))
        return real(fd, data)

    monkeypatch.setattr(os, "write", write)
    before = os.umask(0)
    try:
        talk = Talk(tmp_path)
        talk.person.say("one")
        talk.log.chmod(0o644)
        talk.person.say("two")
    finally:
        os.umask(before)
    assert modes == [0o600, 0o600]
    assert stat.S_IMODE(talk.log.parent.stat().st_mode) == 0o700
    assert [line.split(" ", 1)[1] for line in talk.logged.splitlines()] == ["one", "two"]


def test_a_log_that_cannot_be_written_is_said_once_and_stops_nothing(tmp_path):
    (tmp_path / "config").write_text("a file where the folder should be")
    talk = Talk(tmp_path, "y")
    talk.person.say("one")
    assert talk.person.yes("Go on?") is True
    assert talk.shown.count("cannot be written") == 1 and "one\n" in talk.shown


# -- commands ---------------------------------------------------------------


def _real(tmp_path):
    return Person(tmp_path / "setup.log", io.StringIO(), io.StringIO())


def test_a_command_is_captured_and_reads_nothing(tmp_path):
    found = _real(tmp_path).run(["sh", "-c", "cat; echo out; echo err >&2; exit 3"])
    assert found == Result(3, "out\n", "err\n")
    assert "exit 3\nout\nerr" in (tmp_path / "setup.log").read_text()


def test_a_command_that_cannot_run_or_takes_too_long_is_a_result(tmp_path):
    person = _real(tmp_path)
    assert person.run(["no-such-program"]).code == 127
    late = person.run(["sleep", "30"], timeout=0.05)
    assert late.code == 124 and "0.05 seconds" in late.err


def test_what_a_private_command_prints_is_not_logged(tmp_path):
    person = _real(tmp_path)
    found = person.run(["sh", "-c", 'echo "tok""en"; echo "tok""en" >&2; exit 1'], private=True)
    assert (found.out, found.err) == ("token\n", "token\n")
    logged = (tmp_path / "setup.log").read_text()
    assert "exit 1" in logged and "token" not in logged


def test_an_attached_command_gets_the_environment_and_gives_its_code(tmp_path):
    person = _real(tmp_path)
    check = ["sh", "-c", 'test -n "$PATH" && exit $((WANTED / 100))']
    assert person.attach(check, env={"WANTED": "543"}) == 5
    assert "543" not in (tmp_path / "setup.log").read_text()


def test_an_attached_program_that_is_missing_is_said(tmp_path):
    talk = Talk(tmp_path, commands=Commands({"claude": FileNotFoundError(2, "No such file")}))
    assert talk.person.attach(["claude"]) == 127
    assert "claude could not be started" in talk.shown


@pytest.mark.parametrize("ended", ["kill -INT $$", "exit 130"])
def test_a_command_that_ctrl_c_ended_ends_the_question_too(tmp_path, ended):
    """Under sudo it reaches only the command, which has a terminal of its own."""
    with pytest.raises(KeyboardInterrupt):
        _real(tmp_path).attach(["sh", "-c", ended])


def test_ctrl_c_that_root_does_not_let_through_is_not_lost(tmp_path):
    """Pressed twice, it kills what still runs, and root's commands refuse."""
    def refuse(argv):
        signal.raise_signal(signal.SIGINT)
        try:
            signal.raise_signal(signal.SIGINT)
        except KeyboardInterrupt:
            raise PermissionError(errno.EPERM, "Operation not permitted")

    before = signal.getsignal(signal.SIGINT)
    talk = Talk(tmp_path, commands=Commands({"sudo": refuse}))
    with pytest.raises(KeyboardInterrupt):
        talk.person.attach(["sudo", "true"])
    assert "press Ctrl-C again to leave it running" in talk.shown
    assert "could not be started" not in talk.shown
    assert signal.getsignal(signal.SIGINT) is before


def test_a_terminal_that_is_gone_does_not_hide_how_a_command_ended(tmp_path):
    master, slave = os.openpty()

    def hang_up(argv):
        os.close(master)
        return 3

    with open(slave) as stdin:
        person = Person(tmp_path / "log", stdin, io.StringIO(), run=Commands({"tool": hang_up}))
        assert person.attach(["tool"]) == 3


# -- sudo -------------------------------------------------------------------


@pytest.mark.parametrize("answer", ["", "n"])
def test_a_declined_sudo_runs_nothing(tmp_path, answer):
    talk = Talk(tmp_path, answer)
    with pytest.raises(GaveUp, match="sudo loginctl enable-linger"):
        talk.person.sudo("This starts Eyeball before you log in.", LINGER)
    assert talk.commands.calls == []


def test_sudo_shows_why_and_the_whole_command_before_it_runs(tmp_path):
    before = []

    def look(argv):
        before.append(talk.shown)
        return 4

    talk = Talk(tmp_path, "y", commands=Commands({"sudo": look}))
    assert talk.person.sudo("This starts it early.", [*LINGER, "a b"]) == 4
    assert talk.commands.calls == [["sudo", *LINGER, "a b"]]
    why, command, question = (before[0].index(text) for text in (
        "This starts it early.", "sudo loginctl enable-linger 'a b'", "[y/N]"))
    assert why < command < question


# -- official installers ----------------------------------------------------


def _download(content="echo hello\n", seen=None):
    def curl(argv):
        path = Path(argv[argv.index("-o") + 1])
        if seen is not None:
            seen.append((path, stat.S_IMODE(path.stat().st_mode)))
        path.write_text(content)
        return 0
    return curl


def test_an_official_installer_is_named_downloaded_and_run_from_a_private_file(tmp_path):
    seen, ran = [], []
    commands = Commands({
        "curl": _download("echo hello\n", seen),
        "bash": lambda argv: ran.append((argv[1], Path(argv[1]).read_text())) or 0,
    })
    talk = Talk(tmp_path, "y", commands=commands)
    talk.person.official_installer("Claude Code", URL, "bash", calls_sudo=False)
    (path, mode), = seen
    assert mode == 0o600 and ran == [(str(path), "echo hello\n")] and not path.exists()
    curl = commands.calls[0]
    assert curl[-1] == URL and "=https" in curl[curl.index("--proto") + 1]
    assert "=https" in curl[curl.index("--proto-redir") + 1]
    asked = talk.shown.index("[y/N]")
    assert talk.shown.index("Claude Code") < asked and talk.shown.index(URL) < asked
    assert "sudo" not in talk.shown


def test_an_installer_that_calls_sudo_is_said_to(tmp_path):
    talk = Talk(tmp_path, "")
    with pytest.raises(GaveUp, match="Tailscale"):
        talk.person.official_installer("Tailscale", URL, "sh", calls_sudo=True)
    assert "sudo" in talk.shown and talk.commands.calls == []


@pytest.mark.parametrize("url", ["http://example.com/install.sh", "file:///tmp/x", "example.com"])
def test_an_address_without_https_is_refused_unasked(tmp_path, url):
    talk = Talk(tmp_path, "y")
    with pytest.raises(GaveUp, match="https"):
        talk.person.official_installer("uv", url, "sh", calls_sudo=False)
    assert talk.commands.calls == [] and talk.unused == "y\n"


@pytest.mark.parametrize("answer", [
    (22, "curl: (22) 404"), FileNotFoundError(2, "No such file"), _download("")])
def test_nothing_runs_after_a_failed_download(tmp_path, answer):
    talk = Talk(tmp_path, "y", commands=Commands({"curl": answer}))
    with pytest.raises(GaveUp, match="download"):
        talk.person.official_installer("uv", URL, "sh", calls_sudo=False)
    assert [argv[0] for argv in talk.commands.calls] == ["curl"]


def test_an_installer_that_fails_ends_the_step(tmp_path):
    talk = Talk(tmp_path, "y", commands=Commands({"curl": _download(), "sh": 3}))
    with pytest.raises(GaveUp, match="did not finish"):
        talk.person.official_installer("uv", URL, "sh", calls_sudo=False)


# -- find_program -----------------------------------------------------------


def _program(folder, name="claude", text="#!/bin/sh\n"):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text)
    path.chmod(0o755)
    return str(path)


def test_a_program_in_the_persons_own_folder_comes_first(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    assert find_program("claude") is None
    elsewhere = _program(tmp_path / "bin")
    assert find_program("claude") == elsewhere
    own = _program(tmp_path / ".local" / "bin")
    assert find_program("claude") == own


# -- on a real terminal -----------------------------------------------------


def test_a_secret_is_not_shown_while_it_is_typed(tmp_path):
    program = "word = person.ask_secret('Password?'); print(len(word)); person.ask('Then?'); print('end')"
    with Terminal(tmp_path / "log", program) as terminal:
        terminal.wait_for("Password? ")
        terminal.type("s3cret\n")
        terminal.wait_for("Then? ")
        terminal.type("visible\n")
        shown = terminal.wait_for("end")
    assert "s3cret" not in shown and "6" in shown and "visible" in shown


def test_ctrl_c_at_a_secret_shows_typing_again(tmp_path):
    program = """
import termios
try:
    person.ask_secret("Password?")
except KeyboardInterrupt:
    print("echo", bool(termios.tcgetattr(0)[3] & termios.ECHO))
"""
    with Terminal(tmp_path / "log", program) as terminal:
        terminal.wait_for("Password? ")
        terminal.type("half\x03")
        assert "half" not in terminal.wait_for("echo True")


def test_ctrl_c_in_an_attached_command_is_an_interrupt(tmp_path):
    program = """
try:
    person.attach(["sh", "-c", "echo started; exec sleep 60"])
except KeyboardInterrupt:
    print("interrupted")
"""
    with Terminal(tmp_path / "log", program) as terminal:
        terminal.wait_for("started")
        terminal.type("\x03")
        terminal.wait_for("interrupted")
    assert "Ctrl-C" in (tmp_path / "log").read_text()


_ATTACH = """
import os, time
try:
    print("code", person.{call})
except KeyboardInterrupt:
    print("interrupted")
"""
_SLOW = "trap 'sleep 1; echo CLEAN; exit 1' INT; echo started; while :; do sleep 0.1; done"
_FINE = "trap 'sleep 0.5; echo CLEAN; exit 0' INT; echo started; while :; do sleep 0.1; done"
_DEAF = "trap '' INT; echo started $$; while :; do sleep 0.1; done"


@pytest.mark.parametrize("script", [_SLOW, _FINE])
def test_a_command_may_clean_up_after_ctrl_c(tmp_path, script):
    """Setup says that it stopped only once the command has, whatever its code."""
    program = _ATTACH.format(call=f"attach(['bash', '-c', {script!r}])")
    with Terminal(tmp_path / "log", program) as terminal:
        terminal.wait_for("started")
        terminal.type("\x03")
        terminal.wait_for("Waiting for bash to stop")
        terminal.wait_for("CLEAN")
        terminal.wait_for("interrupted")


@pytest.mark.parametrize("call", [
    "attach(['bash', '-c', {script!r}], can_skip=True)",
    "sudo('why', ['-c', {script!r}], can_skip=True)",
])
def test_ctrl_c_only_skips_a_command_that_may_be_skipped(tmp_path, call):
    """It says so before the command starts, and the command gets the time to end."""
    _program(tmp_path / "bin", "sudo", '#!/bin/sh\nexec bash "$@"\n')
    program = _ATTACH.format(call=call.format(script=_SLOW))
    path = f"{tmp_path / 'bin'}:{os.environ['PATH']}"
    with Terminal(tmp_path / "log", program, PATH=path) as terminal:
        if "sudo" in call:
            terminal.wait_for("[y/N] ")
            terminal.type("y\n")
        terminal.wait_for("To skip this for now, press Ctrl-C.")
        terminal.wait_for("started")
        terminal.type("\x03")
        terminal.wait_for("CLEAN")
        terminal.wait_for("code 130")
    assert "ended by Ctrl-C" in (tmp_path / "log").read_text()


def test_ctrl_c_at_the_question_before_it_is_still_an_interrupt(tmp_path):
    with Terminal(tmp_path / "log", _ATTACH.format(
            call="sudo('why', ['-c', 'true'], can_skip=True)")) as terminal:
        terminal.wait_for("[y/N] ")
        terminal.type("\x03")
        terminal.wait_for("interrupted")


@pytest.mark.parametrize("call", [
    "sudo('why', ['-c', {script!r}])",
    "official_installer('uv', 'https://example.com/x', 'bash', calls_sudo=False)",
])
def test_sudo_and_installers_may_clean_up_too(tmp_path, call):
    """With stand-ins for sudo and curl first on the PATH."""
    for name, text in (
        ("sudo", '#!/bin/sh\nexec bash "$@"\n'),
        ("curl", f'#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\ncat > "$2" <<"X"\n{_SLOW}\nX\n'),
    ):
        _program(tmp_path / "bin", name, text)
    program = _ATTACH.format(call=call.format(script=_SLOW))
    path = f"{tmp_path / 'bin'}:{os.environ['PATH']}"
    with Terminal(tmp_path / "log", program, PATH=path) as terminal:
        terminal.wait_for("[y/N] ")
        terminal.type("y\n")
        terminal.wait_for("started")
        terminal.type("\x03")
        terminal.wait_for("CLEAN")
        terminal.wait_for("interrupted")


def test_a_command_that_ignores_ctrl_c_is_ended_by_the_second(tmp_path):
    program = _ATTACH.format(call=f"attach(['bash', '-c', {_DEAF!r}])")
    with Terminal(tmp_path / "log", program) as terminal:
        terminal.wait_for("started ")
        pid = int(terminal.wait_for("\n").split("started ")[1].split()[0])
        terminal.type("\x03")
        terminal.wait_for("press Ctrl-C again")
        terminal.type("\x03")
        terminal.wait_for("may still be running")
        terminal.wait_for("interrupted")
        state = Path(f"/proc/{pid}/stat")  # killed, and gone or not yet collected
        assert not state.exists() or state.read_text().rpartition(")")[2].split()[0] == "Z"


def test_a_command_that_cannot_be_ended_is_left_by_the_third(tmp_path):
    """As one of root's: killing it is refused."""
    program = """
import os
def refuse(*_):
    print("refused")
    raise PermissionError(1, "Operation not permitted")
os.kill = refuse
""" + _ATTACH.format(call=f"attach(['bash', '-c', {_DEAF!r}])")
    with Terminal(tmp_path / "log", program) as terminal:
        terminal.wait_for("started ")
        pid = int(terminal.wait_for("\n").split("started ")[1].split()[0])
        try:
            # A third one before the refusal, 0.25 s later, would not count.
            for said in ("Waiting for bash", "refused", "may still be running"):
                terminal.type("\x03")
                terminal.wait_for(said)
            terminal.wait_for("interrupted")
        finally:
            with suppress(ProcessLookupError):  # the closed terminal may end it
                os.kill(pid, signal.SIGKILL)


def test_an_attached_command_has_the_terminal_and_leaves_it_as_it_was(tmp_path):
    program = """
import termios
person.attach(["sh", "-c", "test -t 0 && test -t 1 && stty raw -echo && echo changed"])
print("echo", bool(termios.tcgetattr(0)[3] & termios.ECHO))
"""
    with Terminal(tmp_path / "log", program) as terminal:
        terminal.wait_for("changed")
        terminal.wait_for("echo True")


@pytest.fixture
def folders(tmp_path):
    home = tmp_path / "home"
    for name in ("code/my-app", "code/my app two", ".hidden", "Übung"):
        (home / name).mkdir(parents=True)
    (home / "code" / "my-file").touch()
    return home


@pytest.mark.parametrize("typed,answer", [
    ("~/co\t", "{home}/code/"),
    ("~/code/my-\t", "{home}/code/my-app/"),  # the file is no choice
    ("~/code/my \t", "{home}/code/my app two/"),
    ("cod\t", "code/"),
    ("Üb\t", "Übung/"),
])
def test_tab_completes_folders(tmp_path, folders, typed, answer):
    """Seen in the answer: the line editors draw the completed line differently."""
    program = "print('got', person.ask_folder('Which folder?') + '|')"
    with Terminal(tmp_path / "log", program, cwd=folders, HOME=str(folders)) as terminal:
        terminal.wait_for("Which folder? ")
        terminal.type(typed + "\n")
        terminal.wait_for(f"got {answer.format(home=folders)}|")


@pytest.mark.parametrize("keys,ends", [("\x03", "KeyboardInterrupt"), ("\x04", "Stop")])
def test_leaving_the_folder_question(tmp_path, keys, ends):
    program = """
try:
    person.ask_folder("Which folder?")
except BaseException as end:
    print("ended by", type(end).__name__)
"""
    with Terminal(tmp_path / "log", program) as terminal:
        terminal.wait_for("Which folder? ")
        terminal.type(keys)
        terminal.wait_for(f"ended by {ends}")


def test_what_was_typed_during_a_wait_answers_no_later_question(tmp_path):
    program = (
        "import time; print('busy', flush=True); time.sleep(1); person.forget_typed(); "
        "print('meant', person.yes('Let it in?'), flush=True)")
    with Terminal(tmp_path / "setup.log", program) as terminal:
        terminal.wait_for("busy")
        terminal.type("y\n")
        terminal.wait_for("Let it in? [y/N] ")
        terminal.type("n\n")
        terminal.wait_for("meant False")
