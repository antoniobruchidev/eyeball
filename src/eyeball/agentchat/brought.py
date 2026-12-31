"""Finds the skills, commands, agents and workflows that a repo brings, and reads their headers, for the trust question.

Where Claude Code looks is from code.claude.com/docs/en/skills, sub-agents, workflows and worktrees, read on 2026-12-30:
in .claude/skills/<name>/SKILL.md, .claude/commands/**/*.md, .claude/agents/**/*.md and .claude/workflows/*.js of the
folder it starts in and of those above it up to the repo's top, and of a folder inside once it works or starts there. A
worktree without one of the first three has that of the main checkout. What a header does is said by `trust`.
"""

import os
import stat
import time
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .. import files
from .header import NO_HEADER, read_header

# The repo may be made to keep the server busy. What is left out because of these is said.
_MOST_LOOKED_AT = 1_000_000  # files and folders
_MOST_SECONDS = 10
_KEPT_SECONDS = 3600
_MOST_LISTED = 10_000
_MOST_HEADER = 16 << 10  # bytes of one header
_MOST_HEADERS = 1 << 20  # and of all

_KINDS = {"skill": "skills", "command": "commands", "agent": "agents", "workflow": "workflows"}


# By what is looked for and folder: after how many steps its search ran out of time, and when that was. The next one stops
# there too, as it finds the same list then, and a yes has to be to the same one.
_stopped: dict[tuple[tuple[str, ...], Path], tuple[int, float]] = {}


CUT = "The repo holds too much: not all of it was looked through"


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
    return Search(Path(repo_root).resolve()).all()


class Search:
    """The one for Claude. `codex_trust` has one for Codex, which shares the walk and its limits."""

    holds: tuple[str, ...] = (".claude",)  # the folders in which the things are
    endings: tuple[str, ...] = (".md", ".js")  # of the files that matter
    things = "skills, commands, agents and workflows"
    most_names = 1  # under how many of its names a folder is looked at that links lead to

    def __init__(self, root: Path) -> None:
        self._root = root
        self._top = next((folder for folder in (root, *root.parents) if os.path.lexists(folder / ".git")), root)
        self._main = files.main_checkout(self._top)
        self._trees = {str(tree) for tree in files.checkouts(root)} - {str(root)}
        self._began = time.monotonic()
        self._most_steps, since = _stopped.get((self.holds, root), (None, 0.0))
        if self._began - since >= _KEPT_SECONDS:
            self._most_steps = None
        # One that has its end gets more time to reach it.
        self._until = self._began + _MOST_SECONDS * (1 if self._most_steps is None else 3)
        self._steps = self._looked_at = self._header_bytes = self._out = self._count = self._again = 0
        self._cut = False
        self._unread: set[int] = set()  # the hashes of folders: their paths would take much memory
        self._found: list = []

    def all(self) -> tuple[list[Brought], list[str]]:
        missed = []
        try:
            for folder in self._folders():
                self._look_in(folder)
            self._look_again()
        except _TooMuch:
            self._cut = True
            missed.append(CUT)
        least = "at least " if missed else ""
        if self._count > len(self._found):
            missed.append(f"There are {least}{self._count} {self.things}: only {len(self._found)} are listed")
        if self._unread:
            missed.append("1 folder could not be read" if len(self._unread) == 1 else
                          f"{len(self._unread)} folders could not be read")
        if self._out:
            missed.append("1 link leads to a folder outside the repo, which was not looked through" if self._out == 1
                          else f"{self._out} links lead to folders outside the repo, which were not looked through")
        return self._found, missed

    def _look_in(self, folder: str) -> None:
        for kind, name in _KINDS.items():
            base = os.path.join(folder, ".claude", name)
            if kind != "workflow" and folder == str(self._top) and not os.path.lexists(base):
                base = os.path.join(self._main, ".claude", name)
            self._look(kind, base)

    def _look_again(self) -> None:
        """For what can wait until all folders were looked at."""

    def _step(self) -> None:
        """Before each file or folder that is looked at, and each header that is read."""
        if self._steps == self._most_steps:
            raise _TooMuch
        if time.monotonic() >= self._until:
            _stopped[self.holds, self._root] = self._steps, self._began
            raise _TooMuch
        self._steps += 1

    def _folders(self) -> Iterator[str]:
        """Those that may have one of `holds`: from the top of the repo down to the root, then all inside it that do."""
        above = [folder for folder in self._root.parents if folder.is_relative_to(self._top)]
        yield from map(str, [*reversed(above), self._root])
        for folder, entries in self._walk(str(self._root), through_links=False):
            if folder != str(self._root) and any(entry.name.casefold() in self.holds for entry in entries):
                yield folder

    def _walk(self, start: str, through_links: bool) -> Iterator[tuple[str, list[os.DirEntry]]]:
        """Each folder with what may matter in it, the near ones first. Not .git, nor the repo's other checkouts."""
        waiting, seen = deque([(start, None)]), {}  # each with those it is in, the nearest first
        while waiting:
            folder, inside = waiting.popleft()
            entries = self._entries(folder)
            if through_links:
                try:
                    now = os.stat(folder)
                except OSError:
                    continue
                this = now.st_dev, now.st_ino
                times = seen.get(this, 0)
                if times and _is_in(this, inside):  # a circle
                    continue
                if times >= self.most_names:
                    self._again += 1
                    continue
                seen[this] = times + 1
                inside = this, inside
            yield folder, entries
            for entry in entries:
                if entry.name == ".git" or entry.path in self._trees:
                    continue
                if is_folder(entry, follow=through_links):
                    if through_links and entry.is_symlink() and not self._follows(entry.path):
                        continue
                    waiting.append((entry.path, inside))
                elif not through_links and entry.is_symlink() and entry.name not in self.holds \
                        and not any(f"/{name}/" in entry.path[len(start):] for name in self.holds) \
                        and is_folder(entry, follow=True) and self._is_out(entry.path):
                    self._out += 1

    def _follows(self, link: str) -> bool:
        """Whether a link to a folder, among the things looked for, is gone through."""
        return True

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
                    if entry.is_symlink() or is_folder(entry) or entry.name.casefold().endswith(self.endings):
                        found.append(entry)
        except (FileNotFoundError, NotADirectoryError):
            pass
        except OSError:
            self._unread.add(hash(folder))
        return sorted(found, key=lambda entry: entry.name)

    def _look(self, kind: str, base: str) -> None:
        if not os.path.lexists(base):
            return
        if kind == "skill":
            for entry in self._entries(base):
                if entry.is_symlink() or is_folder(entry):
                    self._skill(base, entry)
            return
        for folder, entries in self._walk(base, through_links=True):
            for entry in entries:
                if entry.name.casefold().endswith(".js" if kind == "workflow" else ".md") and not is_folder(entry, follow=True):
                    self._file(kind, base, os.path.relpath(entry.path, base))

    def _skill(self, base: str, entry: os.DirEntry) -> None:
        file = os.path.join(entry.path, "SKILL.md")
        plugin = is_there(os.path.join(entry.path, ".claude-plugin", "plugin.json"))
        if is_there(file) or not os.path.exists(entry.path):  # the second: a link to nothing yet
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
        elif header is NO_HEADER:  # a text beside the agents, for Claude Code too
            return
        elif header and isinstance(header.get("name"), str) and header["name"]:
            name = header["name"]
        else:  # Claude Code should pass over it, but may find a name where none is found here
            header = None
        self._add(kind, name, base, file, header)

    def _add(self, kind: str, name: str, base: str, file: str, header: dict | None, other: str = "",
             plugin: bool = False) -> None:
        place = self._place(Path(base).parent.parent)
        out = "through a link that leads out of the repo" if self._is_out(file) else ""
        self._list(Brought(kind, name, ", ".join(filter(None, (place, out, other))), header, plugin))

    def _list(self, each: object) -> None:
        self._count += 1
        if len(self._found) < _MOST_LISTED:
            self._found.append(each)

    def _place(self, folder: Path) -> str:
        return "" if folder == self._root else f"in {self._shown(folder)}"

    def _shown(self, path: Path) -> str:
        """The path from the root of the repo; the whole one for what is above."""
        return str(path.relative_to(self._root) if path.is_relative_to(self._root) else path)

    def _is_out(self, path: str) -> bool:
        real = Path(os.path.realpath(path))
        return not (real.is_relative_to(self._top) or real.is_relative_to(self._main))

    def _header(self, path: str) -> dict | None:
        if self._header_bytes >= _MOST_HEADERS or len(self._found) >= _MOST_LISTED:
            return None
        self._step()
        try:
            text = read_start(path)
        except (OSError, ValueError):
            return None
        header = read_header(text)
        if header is not NO_HEADER:
            self._header_bytes += len(text.partition("\n---")[0])
        return header


def _is_in(folder: tuple, inside: tuple | None) -> bool:
    while inside:
        if inside[0] == folder:
            return True
        inside = inside[1]
    return False


def read_start(path: str) -> str:
    """The first part of a regular file, with plain line ends. A byte order mark is let pass."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)  # without the second, opening a fifo waits for a writer
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("not a regular file")
        data = file.read(_MOST_HEADER)
    if b"\0" in data or data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ValueError("not UTF-8")
    return data.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")


def is_folder(entry: os.DirEntry, follow: bool = False) -> bool:
    try:
        return entry.is_dir(follow_symlinks=follow)
    except OSError:
        return False


def is_there(path: str) -> bool:
    """Also where that cannot be told."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return True
