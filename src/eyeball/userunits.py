"""The user's systemd as something to read: its units over D-Bus, and what the
words of a command and the lines of a unit file mean to it.

`runner` is the one that writes units and starts them; nothing here does.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path

from .runner import RunnerError, ask

_DEST = "org.freedesktop.systemd1"
_ROOT = "/org/freedesktop/systemd1"
_UNIT_NAME = re.compile(r"[A-Za-z0-9:_.\\@][A-Za-z0-9:_.\\@-]*\.service")


# -- the bus ---------------------------------------------------------------


class Bus:
    """The user's systemd, asked over D-Bus: `systemctl show` loses the quoting
    of arguments."""

    def __init__(self, run):
        self._run = run

    def _read(self, *words: str) -> list:
        out = ask(self._run, "busctl", "--user", "--json=short", *words)
        try:
            # Not splitlines(): a value may hold what that takes for a line's end.
            return [json.loads(line)["data"] for line in out.split("\n") if line]
        except (ValueError, KeyError, TypeError):
            raise RunnerError("systemd gave an answer that cannot be read") from None

    def _call(self, method: str, *arguments: str):
        words = ("call", _DEST, _ROOT, f"{_DEST}.Manager", method, *arguments)
        return self._read(*words)[0][0]

    def load(self, unit: str) -> str:
        """The object of a unit, which systemd reads from disk if it has to."""
        return self._call("LoadUnit", "s", unit)

    def units(self) -> dict[str, str]:
        """The object of each service in systemd's memory."""
        return {row[0]: row[6] for row in self._call("ListUnits") if is_service(row[0])}

    def unit_files(self) -> list[str]:
        return [row[0] for row in self._call("ListUnitFiles")]

    def get(self, path: str, interface: str, *names: str) -> dict:
        values = self._read("get-property", _DEST, path, f"{_DEST}.{interface}", *names)
        if len(values) != len(names):
            raise RunnerError("systemd gave an answer that cannot be read")
        return dict(zip(names, values))

    def environment(self) -> dict[str, str]:
        """What systemd gives every service of this user."""
        return pairs(self.get(_ROOT, "Manager", "Environment")["Environment"])


def pairs(lines: Iterable[str]) -> dict[str, str]:
    return dict(line.partition("=")[::2] for line in lines)


def is_service(name: str) -> bool:
    """Whether this names one service: not a bare template."""
    return bool(_UNIT_NAME.fullmatch(name)) and not name.endswith("@.service")


# -- words and lines -------------------------------------------------------


def expand(arguments: list[str], env: dict[str, str]) -> list[str]:
    """Variables put in as systemd does it: `$NAME` alone becomes the words of
    its value, `${NAME}` is replaced in place, and `$$` is a dollar sign."""
    out: list[str] = []
    for word in arguments:
        if word[:1] == "$" and word[1:2] not in ("$", "{"):
            out.extend(_words(env.get(word[1:], "")))
        else:
            out.append(re.sub(
                r"\$(?:\$|\{([^}]*)\})",
                lambda m: "$" if m[1] is None else env.get(m[1], ""), word))
    return out


def _words(text: str) -> list[str]:
    """Words split at blank space, without their quotes; unlike `shlex`, a
    backslash also works inside single quotes and a missing quote is fine."""
    words: list[str] = []
    word: str | None = None
    quote = ""
    letters = iter(text)
    for c in letters:
        if c == "\\":
            word = (word or "") + next(letters, "")
        elif quote:
            if c == quote:
                quote = ""
            else:
                word = (word or "") + c
        elif c in " \t\n\r":
            if word is not None:
                words.append(word)
            word = None
        elif c in "'\"":
            quote, word = c, word or ""
        else:
            word = (word or "") + c
    return words if word is None else [*words, word]


def file_text(path: str) -> str:
    return Path(path).read_bytes().decode("utf-8", "replace")


def settings_in(text: str) -> Iterable[tuple[str, str, str]]:
    """Each line of a unit file as (section, name, value)."""
    section, before = "", ""
    for line in text.split("\n"):
        line = line.strip()
        if line[:1] in ("#", ";"):  # even between the lines of one value
            continue
        if line.endswith("\\"):
            before += line[:-1] + " "
            continue
        line, before = (before + line).strip(), ""
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
        elif "=" in line:
            name, _, value = line.partition("=")
            yield section, name.strip(), value.strip()
