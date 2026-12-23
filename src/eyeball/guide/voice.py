"""Talking to Claude by voice. What is said becomes text in transcribe, a
separate service that is found, or installed after a yes, and then connected to."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from .. import cli, config, voice_setup
from ..errors import ValidationError
from . import phone
from .managerapi import ApiError
from .person import GaveUp, find_program
from .state import ADD_LATER, Setup

_VERSION = "v0.2.0"
_REPO = "https://github.com/antoniobruchidev/transcribe"
_FROM_GIT = f"git+{_REPO}@{_VERSION}"
_FROM_ARCHIVE = f"{_REPO}/archive/refs/tags/{_VERSION}.tar.gz"  # needs no git
_UV_DOCS = "https://docs.astral.sh/uv/"
_VOICE_DOCS = "https://github.com/antoniobruchidev/eyeball/blob/main/docs/voice-input.md"
_AMD = Path("/dev/kfd")  # there with AMD graphics that can compute
_LOG = "Its log may say why: journalctl --user -u transcribe"
_WORKING = ("ready", "loading")
_NOT_SET_UP = ("Talking to Claude by voice", ADD_LATER)
_BROKEN = ("Voice, which is on but does not work now", "to repair it, run eyeball setup")


def run(s: Setup) -> None:
    left = _NOT_SET_UP
    try:
        settings = s.api.call("GET", "/api/settings")
        if settings["voice"] and settings["terminal"]:
            left = _BROKEN
            _check(s)
        elif not s.upgraded:
            _set_up(s, settings)
    except ApiError as why:
        s.skipped.append(left)
        raise GaveUp(f"The settings could not be read or saved: {why.detail}") from why
    except GaveUp:
        s.skipped.append(left)
        raise


# -- voice that is on already ----------------------------------------------------


def _check(s: Setup) -> None:
    """Never turns it off: what is missing may be back in a moment."""
    rows = s.api.call("GET", "/api/repos")["repos"]
    # Such as after a setup that was interrupted once voice was saved.
    waiting = {row["slug"] for row in rows if row["restart_needed"]}
    status, problem = _as_projects_see_it()
    if problem is not None:
        s.person.say(f"Voice is on, but {problem}.")
        if s.upgraded:
            s.skipped.append(_BROKEN)
            return
        before = _saved()
        status = _repair(s)
        if _saved() != before:  # a project reads it when it starts
            waiting |= phone.running(rows)
    if not s.upgraded:
        s.restart_repos |= waiting
    _tell(s, status, after_restart=bool(waiting))


def _as_projects_see_it() -> tuple[str, str | None]:
    """How transcribe is, and in words what is wrong, if anything."""
    try:
        saved = config.load_voice_user()
    except (ValidationError, OSError, ValueError):
        return "error", "the file with the address of transcribe cannot be used"
    if saved is None:
        return "error", "Eyeball has no access to transcribe, its speech service"
    status = voice_setup.probe(saved.url, saved.token)
    if status in _WORKING:
        return status, None
    if status == "unreachable":
        return status, "transcribe, its speech service, does not answer"
    if voice_setup.health(saved.url) in _WORKING:
        return status, "transcribe, its speech service, no longer accepts Eyeball's token"
    return status, "transcribe, its speech service, reports a problem"


def _repair(s: Setup) -> str:
    # Where the service itself is the problem, _service asks.
    if (voice_setup.health(_address()) in _WORKING
            and not s.person.yes("Connect Eyeball to transcribe again?")):
        raise GaveUp("Voice does not work until then.")
    return _connect(s)


# -- turning it on ---------------------------------------------------------------


def _set_up(s: Setup, settings: dict) -> None:
    terminal_off = not settings["terminal"]
    question = "Do you want to talk to Claude by voice?"
    if terminal_off:
        _refuse_unprotected(settings)
        s.person.say("Voice needs the terminal in your projects, which is off. A terminal can "
                     "run any command on this computer.")
        question = ("Do you want to talk to Claude by voice, and turn on the terminal in your "
                    "projects for it?")
    if not s.person.yes(question):
        raise GaveUp("Voice stays off.")
    status = _connect(s)
    rows = s.api.call("GET", "/api/repos")["repos"]  # first: nothing is saved if it fails
    changes = {"voice": True}
    if terminal_off:
        # An install takes minutes, and the manager's page stays usable meanwhile.
        _refuse_unprotected(s.api.call("GET", "/api/settings"))
        changes = {"terminal": True, "voice": True}
    phone.save(s, changes)
    if phone.TERMINAL_OFF in s.skipped:  # refused a moment ago, for the phone
        s.skipped.remove(phone.TERMINAL_OFF)
    waiting = phone.running(rows)
    s.restart_repos |= waiting
    _tell(s, status, after_restart=bool(waiting))


def _refuse_unprotected(settings: dict) -> None:
    """The terminal is not turned on where other devices could reach it and no
    password protects it."""
    reached = phone.is_open(settings) or settings["open_by_themselves"]
    if reached and not settings["terminal"] and not settings["terminal_password"]:
        raise GaveUp(
            "Voice needs the terminal in your projects, which can run any command on this "
            "computer. It stays off, as other devices can open Eyeball and there is no terminal "
            "password. To set one, run eyeball terminal-password. Then run eyeball setup again.")


def _tell(s: Setup, status: str, after_restart: bool) -> None:
    """Only what works already goes under what works."""
    if after_restart:
        s.person.say("Voice is on. It works in your running projects once they have restarted.")
        if status == "loading":
            s.person.say("transcribe is still loading its model too.")
    elif status == "loading":
        s.person.say("Voice is on, and works once transcribe has loaded its model.")
    else:
        s.person.say("Voice is on, and transcribe is ready.")
        s.works.append("Voice is on, to talk to Claude in your projects")


# -- transcribe --------------------------------------------------------------------


def _saved() -> config.VoiceSettings | None:
    try:
        return config.load_voice_user()
    except (ValidationError, OSError, ValueError) as why:
        # Not what is wrong with it: that can hold the token.
        raise GaveUp(f"The file {config.user_config_dir() / 'transcribe.json'}, which has the "
                     "address of transcribe, cannot be used. Correct or delete it, then run "
                     "eyeball setup.") from why


def _address() -> str:
    """The saved one, else where transcribe's own settings put it."""
    saved = _saved()
    if saved is not None:
        return saved.url
    own = voice_setup.transcribe_config()
    host, port = own.get("host", "127.0.0.1"), own.get("port")
    if own.get("tls_cert") or not isinstance(host, str) or not cli.is_loopback(host):
        raise GaveUp("transcribe has an address or a certificate of its own here, which Eyeball "
                     f"cannot find by itself. How to enter it: {_VOICE_DOCS}")
    if port is None:
        return voice_setup.DEFAULT_VOICE_URL
    host = host.strip("[]")
    return f"http://{f'[{host}]' if ':' in host else host}:{port}"


def _connect(s: Setup) -> str:
    """"ready" or "loading", with a token saved; else GaveUp."""
    url = _service(s)
    try:
        status = voice_setup.connect(
            program=find_program("transcribe") or _in_uvs_folder(s) or "transcribe",
            run=lambda argv: s.person.run(argv).code,
            capture=lambda argv: _captured(s, argv),
            probe=voice_setup.probe, check_token=voice_setup.check_token,
            say=s.person.say, confirm=s.person.yes, url=url)
    except OSError as error:
        raise GaveUp("Voice is not ready yet: the token for transcribe could not be saved: "
                     f"{error.strerror}.") from error
    if status in _WORKING:
        return status
    raise GaveUp("Voice is not ready yet: " + {
        "error": f"transcribe answers, but reports a problem. {_LOG}",
        "unreachable": f"transcribe does not answer. {_LOG}",
    }.get(status, "Eyeball got no access to transcribe."))


def _captured(s: Setup, argv: list[str]) -> tuple[int, str]:
    result = s.person.run(argv, private=True)  # it may print the token
    return result.code, result.out


def _service(s: Setup) -> str:
    """The address of a transcribe that works, installed or set up if need be."""
    url = _address()
    found = voice_setup.health(url)
    if found in _WORKING:
        return url
    if not cli.is_loopback(urlsplit(url).hostname or ""):
        raise GaveUp("Eyeball is set to use transcribe on another computer, which does not answer "
                     "as it should. To use one on this computer instead, delete "
                     f"{config.user_config_dir() / 'transcribe.json'}, then run eyeball setup.")
    if found == "other":
        raise GaveUp(f"Another program seems to use port {urlsplit(url).port or 80}, which "
                     "transcribe needs. Stop that program, then run eyeball setup.")
    program = find_program("transcribe")
    if not s.runner.boot_supported:
        _leave_it_to_the_person(program is not None)
    # Before 0.2.0 it could not be started by this setup.
    outdated = program is not None and "--service" not in s.person.run(
        [program, "setup", "--help"]).out
    uv = find_program("uv")
    if (program is None or outdated) and uv is None:
        raise GaveUp("transcribe is installed with uv, which was not found. Open a new terminal "
                     f"and run eyeball setup there. If that does not help, get uv: {_UV_DOCS}")
    _agree(s, program is not None, outdated, found)
    # transcribe looks for uv on the PATH when it needs another build of itself.
    env = {"PATH": os.pathsep.join(filter(None, [os.environ.get("PATH"), os.path.dirname(uv)]))
           } if uv else {}
    if program is None or outdated:
        program = _install(s, uv, env)
    s.person.say("Now the setup of transcribe. Press Enter to take what it suggests, but for the "
                 "language give the one you speak"
                 + (", and for the device type cpu." if _has_amd_graphics() else "."))
    code = _attach(s, [program, "setup", "--service"], env,
                   "transcribe is installed, but its setup is not finished")
    if code:
        raise GaveUp(f"The setup of transcribe did not finish (exit code {code}). Voice is not "
                     "ready yet.")
    return _address()


def _leave_it_to_the_person(installed: bool) -> None:
    """Its setup would download the model first and fail at systemctl then."""
    install = [] if installed else [f"uv tool install {_FROM_ARCHIVE}"]
    commands = "\n".join(f"    {line}" for line in [
        *install, "transcribe setup", "transcribe serve"])
    raise GaveUp(
        "transcribe, which turns speech into text, cannot be started for you, as there is no "
        f"systemd here. You can run it yourself:\n{commands}\nLeave the last one running, and run "
        "eyeball setup in another terminal.")


def _agree(s: Setup, here: bool, outdated: bool, found: str) -> None:
    disk = ("about 500 MB of disk for the small model, which it suggests without a graphics card, "
            "or about 3 GB for the large one. It works without a graphics card, only more slowly.")
    if here and not outdated:
        problem = "reports a problem" if found == "error" else "does not answer"
        s.person.say("transcribe, which turns speech into text, is on this computer but "
                     f"{problem}. Its setup starts it, and asks its questions again. If the model is not here "
                     f"yet, it takes {disk}")
        question, declined = "Run its setup now?", "transcribe was not set up."
    else:
        s.person.say("Voice needs transcribe, a separate program that turns speech into text on "
                     f"this computer. It takes {disk}")
        if outdated:
            s.person.say(f"The transcribe that is here cannot be used for this; {_VERSION} "
                         "replaces it.")
        question, declined = "Download and install it?", "transcribe was not installed."
    if _has_amd_graphics():
        s.person.say("This computer has AMD graphics. When it asks for the device, type cpu: that "
                     "is the easy answer. For amd you have to find and download a file yourself.")
    if not s.person.yes(question):
        raise GaveUp(f"{declined} Voice is not ready yet.")


def _has_amd_graphics() -> bool:
    """Where transcribe suggests amd by itself."""
    return _AMD.exists() or shutil.which("rocm-smi") is not None


def _install(s: Setup, uv: str, env: dict[str, str]) -> str:
    source = _FROM_GIT if find_program("git") else _FROM_ARCHIVE
    code = _attach(s, [uv, "tool", "install", source], env, "transcribe is not installed")
    if code:
        raise GaveUp(f"transcribe could not be installed (exit code {code}). Voice is not ready "
                     "yet.")
    program = find_program("transcribe") or _in_uvs_folder(s)
    if program is None:
        raise GaveUp("uv installed transcribe, but the program cannot be found. Voice is not "
                     "ready yet.")
    return program


def _in_uvs_folder(s: Setup) -> str | None:
    """uv can be told to put programs in a folder that is not on the PATH."""
    uv = find_program("uv")
    folder = s.person.run([uv, "tool", "dir", "--bin"]).out.strip() if uv else ""
    return shutil.which("transcribe", path=folder) if folder else None


def _attach(s: Setup, argv: list[str], env: dict[str, str], left: str) -> int:
    """`left` is how things are after Ctrl-C."""
    try:
        return s.person.attach(argv, env)
    except KeyboardInterrupt:
        s.person.say(f"Voice is not ready yet: {left}.")
        raise
