"""Finds the skills, commands, agents and workflows that a repo brings, and reads their headers, for the trust question.

Where Claude Code looks is from code.claude.com/docs/en/skills, sub-agents, workflows and worktrees, read on 2026-12-30:
in .claude/skills/<name>/SKILL.md, .claude/commands/**/*.md, .claude/agents/**/*.md and .claude/workflows/*.js of the
folder it starts in and of those above it up to the repo's top, and of a folder inside once it works or starts there. A
worktree without one of the first three has that of the main checkout. What a header does is said by `trust`.
"""

import os
import re
import stat
import time
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import yaml

from .. import files

# The repo may be made to keep the server busy. What is left out because of these is said.
_MOST_LOOKED_AT = 1_000_000  # files and folders
_MOST_SECONDS = 10
_KEPT_SECONDS = 3600
_MOST_LISTED = 10_000
_MOST_HEADER = 16 << 10  # bytes of one header
_MOST_HEADERS = 1 << 20  # and of all

# Claude Code takes for the header what is between a first line --- and the next ---, wherever that stands, and passes over
# more kinds of white space than Python. Where its reading could differ from the one here, the header counts as unreadable.
_HEADER = re.compile(r"---[ \t]*\n(.*?)---[ \t]*(?:\n|\Z)", re.DOTALL)
_LIKE_A_HEADER = re.compile(r"[\s\ufeff]*---")
_OTHER_LINE_ENDS = re.compile("[\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")
_NO_HEADER: dict = {}

_KINDS = {"skill": "skills", "command": "commands", "agent": "agents", "workflow": "workflows"}


# By folder: after how many steps its search ran out of time, and when that was. The next one stops there too, as it finds
# the same list then, and a yes has to be to the same one.
_stopped: dict[Path, tuple[int, float]] = {}


@dataclass(frozen=True)
class Brought:
    kind: str
    name: str
    where: str  # what is said of its place, and of another name it has
    header: dict | None  # None: could not be read
    plugin: bool = False


class _TooMuch(Exception):
    pass


def brought(repo_root: Path) -> tuple[list[Brought], list[str]]:
    """Those found, and what is to be said of the places that were not looked at."""
    return _Search(Path(repo_root).resolve()).all()


class _Search:
    def __init__(self, root: Path) -> None:
        self._root = root
        self._top = next((folder for folder in (root, *root.parents) if os.path.lexists(folder / ".git")), root)
        self._main = files.main_checkout(self._top)
        self._trees = {str(tree) for tree in files.checkouts(root)} - {str(root)}
        self._began = time.monotonic()
        self._most_steps, since = _stopped.get(root, (None, 0.0))
        if self._began - since >= _KEPT_SECONDS:
            self._most_steps = None
        # One that has its end gets more time to reach it.
        self._until = self._began + _MOST_SECONDS * (1 if self._most_steps is None else 3)
        self._steps = self._looked_at = self._header_bytes = self._out = self._count = 0
        self._unread: set[str] = set()
        self._found: list[Brought] = []

    def all(self) -> tuple[list[Brought], list[str]]:
        missed = []
        try:
            for folder in self._folders():
                for kind, name in _KINDS.items():
                    base = os.path.join(folder, ".claude", name)
                    if kind != "workflow" and folder == str(self._top) and not os.path.lexists(base):
                        base = os.path.join(self._main, ".claude", name)
                    self._look(kind, base)
        except _TooMuch:
            missed.append("The repo holds too much: not all of it was looked through")
        least = "at least " if missed else ""
        if self._count > len(self._found):
            missed.append(f"There are {least}{self._count} skills, commands, agents and workflows: only {len(self._found)} are listed")
        if self._unread:
            missed.append("1 folder could not be read" if len(self._unread) == 1 else
                          f"{len(self._unread)} folders could not be read")
        if self._out:
            missed.append("1 link leads to a folder outside the repo, which was not looked through" if self._out == 1
                          else f"{self._out} links lead to folders outside the repo, which were not looked through")
        return self._found, missed

    def _step(self) -> None:
        """Before each file or folder that is looked at, and each header that is read."""
        if self._steps == self._most_steps:
            raise _TooMuch
        if time.monotonic() >= self._until:
            _stopped[self._root] = self._steps, self._began
            raise _TooMuch
        self._steps += 1

    def _folders(self) -> Iterator[str]:
        """Those that may have a .claude: from the top of the repo down to the root, then all inside it that do."""
        above = [folder for folder in self._root.parents if folder.is_relative_to(self._top)]
        yield from map(str, [*reversed(above), self._root])
        for folder, entries in self._walk(str(self._root), through_links=False):
            if folder != str(self._root) and any(entry.name.casefold() == ".claude" for entry in entries):
                yield folder

    def _walk(self, start: str, through_links: bool) -> Iterator[tuple[str, list[os.DirEntry]]]:
        """Each folder with what may matter in it, the near ones first. Not .git, nor the repo's other checkouts."""
        waiting, seen = deque([start]), set()
        while waiting:
            folder = waiting.popleft()
            entries = self._entries(folder)
            if through_links:
                try:
                    now = os.stat(folder)
                except OSError:
                    continue
                if (now.st_dev, now.st_ino) in seen:
                    continue
                seen.add((now.st_dev, now.st_ino))
            yield folder, entries
            for entry in entries:
                if entry.name == ".git" or entry.path in self._trees:
                    continue
                if _is_folder(entry, follow=through_links):
                    waiting.append(entry.path)
                elif not through_links and "/.claude/" not in entry.path[len(start):] and entry.is_symlink() \
                        and entry.name != ".claude" and _is_folder(entry, follow=True) and self._is_out(entry.path):
                    self._out += 1

    def _entries(self, folder: str) -> list[os.DirEntry]:
        """The folders and links in it, and the files of the kinds looked for, by name."""
        found = []
        try:
            with os.scandir(folder) as scan:
                for entry in scan:
                    self._step()
                    self._looked_at += 1
                    if self._looked_at > _MOST_LOOKED_AT:
                        raise _TooMuch
                    if entry.is_symlink() or _is_folder(entry) or entry.name.casefold().endswith((".md", ".js")):
                        found.append(entry)
        except (FileNotFoundError, NotADirectoryError):
            pass
        except OSError:
            self._unread.add(folder)
        return sorted(found, key=lambda entry: entry.name)

    def _look(self, kind: str, base: str) -> None:
        if not os.path.lexists(base):
            return
        if kind == "skill":
            for entry in self._entries(base):
                if entry.is_symlink() or _is_folder(entry):
                    self._skill(base, entry)
            return
        for folder, entries in self._walk(base, through_links=True):
            for entry in entries:
                if entry.name.casefold().endswith(".js" if kind == "workflow" else ".md") and not _is_folder(entry, follow=True):
                    self._file(kind, base, os.path.relpath(entry.path, base))

    def _skill(self, base: str, entry: os.DirEntry) -> None:
        file = os.path.join(entry.path, "SKILL.md")
        plugin = _is_there(os.path.join(entry.path, ".claude-plugin", "plugin.json"))
        if _is_there(file) or not os.path.exists(entry.path):  # the second: a link to nothing yet
            header = self._header(file)
        elif plugin:
            header = {}
        else:
            return
        called = (header or {}).get("name")
        other = f"called {called} in its header" if isinstance(called, str) and called not in ("", entry.name) else ""
        self._add("skill", entry.name, base, file, header, other, plugin)

    def _file(self, kind: str, base: str, name: str) -> None:
        file = os.path.join(base, name)
        if kind == "workflow":  # a program: what it does cannot be told from its text
            self._add(kind, os.path.splitext(name)[0], base, file, {})
            return
        header = self._header(file)
        if kind == "command":
            name = os.path.splitext(name)[0].replace(os.sep, ":")
        elif header is _NO_HEADER:  # a text beside the agents, for Claude Code too
            return
        elif header and isinstance(header.get("name"), str) and header["name"]:
            name = header["name"]
        else:  # Claude Code should pass over it, but may find a name where none is found here
            header = None
        self._add(kind, name, base, file, header)

    def _add(self, kind: str, name: str, base: str, file: str, header: dict | None, other: str = "",
             plugin: bool = False) -> None:
        self._count += 1
        if len(self._found) >= _MOST_LISTED:
            return
        folder = Path(base).parent.parent
        place = "" if folder == self._root else \
            f"in {folder.relative_to(self._root) if folder.is_relative_to(self._root) else folder}"
        out = "through a link that leads out of the repo" if self._is_out(file) else ""
        self._found.append(Brought(kind, name, ", ".join(filter(None, (place, out, other))), header, plugin))

    def _is_out(self, path: str) -> bool:
        real = Path(os.path.realpath(path))
        return not (real.is_relative_to(self._top) or real.is_relative_to(self._main))

    def _header(self, path: str) -> dict | None:
        if self._header_bytes >= _MOST_HEADERS or len(self._found) >= _MOST_LISTED:
            return None
        self._step()
        try:
            text = _start(path)
            if not _LIKE_A_HEADER.match(text):  # then Claude Code takes all of it for text
                return _NO_HEADER
            parts = _HEADER.match(text)
            header = parts[1] if parts else ""
            if not parts or "---" in header or header and not header.endswith("\n") or _OTHER_LINE_ENDS.search(header):
                return None
            self._header_bytes += len(header)
            found = yaml.load(header, _Loader)  # noqa: S506 - a BaseLoader makes only text, lists and dicts
        except (OSError, ValueError, RecursionError, yaml.YAMLError):
            return None
        return {} if found is None else found if isinstance(found, dict) else None


class _Loader(yaml.BaseLoader):
    """All values as text. What readers of YAML differ in, or what could grow without end, is an error."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent) or getattr(self.peek_event(), "tag", None):
            raise yaml.YAMLError("an alias or a tag")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        found = super().construct_mapping(node, deep=deep)
        if len(found) != len(node.value) or "<<" in found:  # the second brings in keys, for some readers
            raise yaml.YAMLError("a key that is there twice, or a merge")
        return found


def _start(path: str) -> str:
    """The first part of a regular file, with plain line ends. A byte order mark is let pass."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)  # without the second, opening a fifo waits for a writer
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("not a regular file")
        data = file.read(_MOST_HEADER)
    if b"\0" in data or data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ValueError("not UTF-8")
    return data.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")


def _is_folder(entry: os.DirEntry, follow: bool = False) -> bool:
    try:
        return entry.is_dir(follow_symlinks=follow)
    except OSError:
        return False


def _is_there(path: str) -> bool:
    """Also where that cannot be told."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return True
