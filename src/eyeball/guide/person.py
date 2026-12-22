"""How the guided setup talks to the person: questions, commands run for them,
consent for sudo, and the private log.

Every step goes through a `Person`, so the promises of the setup are kept in
one place: Enter is the safe answer, no sudo command runs unseen, and no
password or login link reaches the log.
"""

from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

NOT_STARTED, TIMED_OUT, INTERRUPTED = 127, 124, 128 + signal.SIGINT  # as a shell has them
_DOWNLOAD_SECONDS = 120


class Stop(Exception):
    """Setup cannot go on. str() is shown to the person."""


class GaveUp(Exception):
    """This step ends here and setup goes on. str() is shown to the person."""


@dataclass(frozen=True)
class Result:
    code: int
    out: str
    err: str


class Person:
    def __init__(self, log: Path, stdin: TextIO, stdout: TextIO, run=subprocess.run):
        self.log = log
        self.stdin = stdin
        self.stdout = stdout
        self._run = run
        self._secrets: set[str] = set()
        self._log_works = True

    # -- telling and asking ------------------------------------------------

    def say(self, text: str) -> None:
        self.show(text)
        self._write_log(text)

    def show(self, text: str) -> None:
        """On the terminal only: for links and tokens, which the log never gets."""
        self._put(f"{text}\n")

    def yes(self, question: str, default: bool = False) -> bool:
        while True:
            typed = self._answer(f"{question} {'[Y/n]' if default else '[y/N]'} ").strip().lower()
            if typed in ("", "y", "yes", "n", "no"):
                break
            self.show("Please answer y or n.")
        meant = typed[0] == "y" if typed else default
        self._write_log(f"{question} {'yes' if meant else 'no'}")
        return meant

    def ask(self, question: str, suggestion: str = "") -> str:
        """The answer is not logged: a password may land in the wrong question."""
        return self._answer(_prompt(question, suggestion)).strip() or suggestion

    def ask_folder(self, question: str, suggestion: str = "") -> str:
        """Tab completes folders. Whether the folder exists is for the caller to
        check; "~" is already the home folder in the answer."""
        with self._completing_folders() as read:
            typed = read(_prompt(question, suggestion)).strip()
        if len(typed) > 1 and typed[0] == typed[-1] and typed[0] in "'\"":
            typed = typed[1:-1]  # a folder dropped on the terminal comes in quotes
        return os.path.expanduser(typed or suggestion)

    def ask_secret(self, question: str) -> str:
        """Exactly what was typed, spaces too. It is not shown, and the log gets
        *** wherever it would appear from now on."""
        with self._terminal_kept(echo=False):
            try:
                secret = self._answer(f"{question} ")
            finally:
                if self.stdin.isatty():
                    self._put("\n")  # Enter was not shown either
        self._secrets.update(form for form in (secret, secret.strip()) if form)
        return secret

    def _put(self, text: str) -> None:
        self.stdout.write(text)
        self.stdout.flush()

    def _answer(self, prompt: str) -> str:
        self._put(prompt)
        line = self.stdin.readline()
        if not line:
            raise _no_more_input()
        return line.removesuffix("\n")

    @contextmanager
    def _completing_folders(self) -> Iterator:
        """Yields what to read the answer with. Python's line editor works on the
        process's own terminal only; anywhere else there is no completion."""
        try:
            import readline
        except ImportError:
            readline = None
        own = self.stdin is sys.stdin and self.stdout is sys.stdout
        if readline is None or not (own and self.stdin.isatty() and self.stdout.isatty()):
            yield self._answer
            return

        def read(prompt: str) -> str:
            self.stdout.flush()
            try:
                return input(prompt)
            except EOFError:
                self._put("\n")
                raise _no_more_input() from None

        found: list[str] = []

        def complete(typed: str, index: int) -> str | None:
            if index == 0:
                found[:] = _folders(typed)
            return found[index] if index < len(found) else None

        # The Python that uv installs has libedit here, which has its own words.
        libedit = "libedit" in (readline.__doc__ or "")
        readline.parse_and_bind("bind ^I rl_complete" if libedit else "tab: complete")
        readline.set_completer_delims("\n")  # a space is part of a folder's name
        readline.set_completer(complete)
        try:
            yield read
        finally:
            readline.set_completer(None)

    @contextmanager
    def _terminal_kept(self, echo: bool = True) -> Iterator[None]:
        """The terminal is afterwards as it was before, however this ends."""
        if not self.stdin.isatty():
            yield
            return
        fd = self.stdin.fileno()
        before = termios.tcgetattr(fd)
        try:
            if not echo:
                quiet = termios.tcgetattr(fd)
                quiet[3] &= ~termios.ECHO  # the local modes
                termios.tcsetattr(fd, termios.TCSADRAIN, quiet)
            yield
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, before)

    # -- commands ----------------------------------------------------------

    def run(self, argv: list[str], timeout: float = 60, private: bool = False) -> Result:
        """Runs a command that asks nothing and captures what it prints, in
        English. A failure to start or to end in time is a Result too. The log
        gets what a failed command printed, but never what a `private` one did."""
        try:
            done = self._run(
                argv, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                errors="replace", timeout=timeout, env={**os.environ, "LC_ALL": "C.UTF-8"})
            result = Result(_code(done.returncode), done.stdout, done.stderr)
        except subprocess.TimeoutExpired:
            result = Result(TIMED_OUT, "", f"stopped after {timeout:g} seconds")
        except OSError as error:
            result = Result(NOT_STARTED, "", str(error))
        printed = "" if private or not result.code else f"{result.out}\n{result.err}"
        self._log_command(argv, f"exit {result.code}", printed)
        return result

    def attach(self, argv: list[str], env: dict[str, str] | None = None) -> int:
        """Runs a command that talks to the person itself: it gets the terminal,
        and `env` on top of the environment. What it prints is not logged."""
        self.stdout.flush()
        try:
            with self._terminal_kept():
                code = _code(self._run(
                    argv, stdin=_own_file(self.stdin), stdout=_own_file(self.stdout),
                    env={**os.environ, **(env or {})}).returncode)
            if code == INTERRUPTED:  # sudo may keep Ctrl-C to its command alone
                raise KeyboardInterrupt
        except KeyboardInterrupt:
            self._log_command(argv, "ended by Ctrl-C")
            raise
        except OSError as error:
            # On Ctrl-C a command that goes on is killed, which root's refuses.
            if isinstance(error.__context__, KeyboardInterrupt):
                self._log_command(argv, "ended by Ctrl-C")
                raise KeyboardInterrupt from None
            code = NOT_STARTED
            self.say(f"{argv[0]} could not be started: {error.strerror or error}.")
        self._log_command(argv, f"exit {code}")
        return code

    def sudo(self, why: str, argv: list[str]) -> int:
        """Shows why and the whole command, and runs it only after a yes."""
        command = ["sudo", *argv]
        self.say(why)
        self.say(f"    {shlex.join(command)}")
        if not self.yes("Run this command as administrator?"):
            raise GaveUp(f"This was not run: {shlex.join(command)}")
        return self.attach(command)

    def official_installer(self, what: str, url: str, shell: str, calls_sudo: bool) -> None:
        """Downloads and runs a program's own installer, after a yes. GaveUp when
        declined or when it fails; the caller checks that the program is there."""
        if not url.startswith("https://"):
            raise GaveUp(f"{what} was not installed: its address does not start with https.")
        self.say(f"This is the official installer of {what}: {url}")
        if calls_sudo:
            self.say("It uses sudo by itself, so it may ask for your computer's password.")
        if not self.yes("Download and run it?"):
            raise GaveUp(f"{what} was not installed.")
        # Only its owner can read or change this file. curl writes into it.
        with tempfile.NamedTemporaryFile(prefix="eyeball-", suffix=".sh") as script:
            got = self.run(
                ["curl", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                 "--connect-timeout", "20", "-o", script.name, url],
                timeout=_DOWNLOAD_SECONDS)
            if got.code or not os.path.getsize(script.name):
                why = got.err.strip() or "the file is empty"
                raise GaveUp(f"The installer of {what} could not be downloaded: {why}")
            code = self.attach([shell, script.name])
        if code:
            raise GaveUp(f"The installer of {what} did not finish (exit code {code}).")

    # -- the log -----------------------------------------------------------

    def _log_command(self, argv: list[str], ended: str, printed: str = "") -> None:
        lines = [f"$ {shlex.join(argv)}", ended, *printed.splitlines()]
        self._write_log("\n".join(line for line in lines if line.strip()))

    def _write_log(self, text: str) -> None:
        """Setup goes on without a log that cannot be written, and says so once."""
        # As shlex quotes it, too: that is how a command is written here.
        forms = self._secrets | {secret.replace("'", "'\"'\"'") for secret in self._secrets}
        for form in sorted(forms, key=len, reverse=True):
            text = text.replace(form, "***")
        entry = f"{datetime.now().astimezone().isoformat(timespec='seconds')} {text}\n"
        try:
            self.log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(self.log.parent, 0o700)
            fd = os.open(self.log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.fchmod(fd, 0o600)  # one from before may be open to others
                os.write(fd, entry.encode(errors="replace"))
            finally:
                os.close(fd)
        except OSError as error:
            if self._log_works:
                self._log_works = False
                self.show(f"The log {self.log} cannot be written: {error.strerror}.")


def find_program(name: str) -> str | None:
    """The full path of a program. The person's own folder comes first: what was
    just installed there may not be on this process's PATH yet."""
    return shutil.which(name, path=str(Path.home() / ".local" / "bin")) or shutil.which(name)


def _prompt(question: str, suggestion: str) -> str:
    return f"{question} [{suggestion}] " if suggestion else f"{question} "


def _no_more_input() -> Stop:
    return Stop("There was no answer to read, so setup stopped. "
                "Run eyeball setup in a terminal to go on.")


def _folders(typed: str) -> list[str]:
    """The folders that begin with what was typed, written the way it was."""
    if typed == "~":
        return ["~/"]
    start = typed.rpartition("/")[2]
    parent = typed.removesuffix(start)
    where = os.path.expanduser(parent) or "."
    try:
        names = sorted(os.listdir(where))
    except OSError:
        return []
    return [
        f"{parent}{name}/" for name in names
        if name.startswith(start) and (start or not name.startswith("."))
        and os.path.isdir(os.path.join(where, name))
    ]


def _own_file(stream: TextIO) -> TextIO | None:
    """The stream, or None (this process's own) for one that is no real file."""
    try:
        stream.fileno()
    except (OSError, ValueError):
        return None
    return stream


def _code(returncode: int) -> int:
    """A command that a signal ended gets the number a shell gives it."""
    return returncode if returncode >= 0 else 128 - returncode
