"""Files that the owner gives to a chat: where they are kept, for how long, and how Claude is told of them.

They lie in the repo, where a chat's Claude can write too. So nothing found there is believed: which file may be sent, and
where it is, a chat knows by itself (`chats.Chat`). What lies there only decides what is thrown away. Every step in that
folder goes from one open folder to the next, so a link put in the way is refused and not followed.

No name and no path goes to a log from here, nor the text of an error, which has them.
"""

import asyncio
import contextlib
import errno
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import stat
import threading
import time
import unicodedata
from collections.abc import AsyncIterable, Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from .. import atomic
from ..errors import EyeballError

MOST_FILES = 10  # in a message
MOST_BYTES = 50 * 1024 * 1024
FOLDER_BYTES = 1024 * 1024 * 1024
DAY = 24 * 3600
KEEP_DAYS = 30
NAME_BYTES = 120  # of a name, well below what a file system takes

_FOLDER = "attachments"
_BEING_DELETED = re.compile(r"\.gone-[0-9a-f]{32}")
_UNSENT = ".unsent"  # beside a file that no message has taken. No file's own name begins with a dot.
_ID = re.compile(r"[0-9a-f]{32}")
_OPEN_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_NEW_FILE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW

log = logging.getLogger(__name__)


class TooLarge(EyeballError):
    def __init__(self) -> None:
        super().__init__(f"A file can have at most {MOST_BYTES // 1024 ** 2} MB.")


@dataclass(frozen=True)
class Attachment:
    id: str
    name: str
    size: int
    path: str

    def shown(self) -> dict:
        """For the browser."""
        return {"id": self.id, "name": self.name, "size": self.size}


# Names

# Beside letters, digits and marks. No quote, no $, nothing of a tag, and not Claude Code's @. In a shell a name still
# needs quotes: for the space and the parentheses.
_PLAIN = set(" ._-+=,()")
# Letters and marks by Unicode's word, but nothing to see.
_BLANK = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]")
# Claude Code takes these for the owner's instructions when it reads anything beside them.
_INSTRUCTIONS = re.compile(r"(claude|agents)(\..*)?\.md")


def clean_name(name: str) -> str:
    """A name for a file in a folder of its own, from one that came from outside."""
    name = unicodedata.normalize("NFC", re.split(r"[/\\]", name)[-1])
    name = "".join(map(_plain, _BLANK.sub("", name)))
    name = " ".join(name.split()).rstrip(". ")
    if not name:
        return "file"
    if name.startswith(".") or _INSTRUCTIONS.fullmatch(name.casefold()):
        name = f"_{name}"
    if len(name.encode()) <= NAME_BYTES:
        return name
    stem, dot, ending = name.rpartition(".")
    if not stem or len(ending.encode()) > 16:
        stem, dot, ending = name, "", ""
    room = NAME_BYTES - len((dot + ending).encode())
    return stem.encode()[:room].decode(errors="ignore").rstrip(". ") + dot + ending


def _plain(character: str) -> str:
    kind = unicodedata.category(character)
    if character in "\n\r\t" or kind[0] == "Z":
        return " "
    if kind[0] == "C":
        return ""
    return character if kind[0] in "LMN" or character in _PLAIN else "_"


# Keeping

class Folder:
    """`<repo>/.eyeball/attachments`: in it a folder for each file, named by its id."""

    def __init__(self, eyeball_dir: Path) -> None:
        eyeball_dir = Path(eyeball_dir)
        self._repo, self._name = eyeball_dir.parent.resolve(), eyeball_dir.name
        self._lock = threading.Lock()  # what is counted, sent or thrown away is that in one step
        self._arriving: dict[str, int] = {}  # id -> how many bytes it may get

    async def receive(self, name: str, declared: int | None, pieces: AsyncIterable[bytes]) -> Attachment:
        """Writes a file as it arrives. Whatever goes wrong, also in `pieces`, nothing of it is left. `declared`: how
        many bytes the sender said there are."""
        if declared is not None and declared > MOST_BYTES:
            raise TooLarge
        new = _New(self, clean_name(name), MOST_BYTES if declared is None else declared)
        try:
            await _whole(new.begin)
            async for piece in pieces:
                new.size += len(piece)
                if new.size > new.most:
                    raise TooLarge
                await _whole(new.write, piece)
            if declared is not None and new.size != declared:
                raise EyeballError("The file did not arrive whole.")
            await _whole(new.end)
        except BaseException as error:
            await _whole(new.discard)
            if isinstance(error, OSError) and not isinstance(error, ConnectionError):
                raise _not_saved(error) from None
            raise
        return Attachment(new.id, new.name, new.size, str(self._repo / self._name / _FOLDER / new.id / new.name))

    def remove(self, id: str) -> None:
        with contextlib.suppress(FileNotFoundError), self._open() as folder:
            with self._lock:
                gone = self._set_aside(id, folder)
            shutil.rmtree(gone, dir_fd=folder)

    def _set_aside(self, id: str, folder: int) -> str:
        """Takes a file's folder away under the lock, to be deleted without it: there can be very much in it."""
        gone = f".gone-{secrets.token_hex(16)}"
        os.rename(id, gone, src_dir_fd=folder, dst_dir_fd=folder)
        return gone

    def take(self, files: Iterable[Attachment]) -> list[str]:
        """For a message that is sent now: from here on they are kept for the longer time. The ids of those that are
        not there any more; if there are any, nothing was changed."""
        with self._lock:
            missing = [file.id for file in files if not self._is_there(file)]
            if not missing:
                self._note(files, lambda own: os.unlink(_UNSENT, dir_fd=own))
        return missing

    def _is_there(self, file: Attachment) -> bool:
        try:
            with self._open(file.id) as own:
                return stat.S_ISREG(os.stat(file.name, dir_fd=own, follow_symlinks=False).st_mode)
        except (OSError, EyeballError):
            return False

    def note_unsent(self, files: Iterable[Attachment]) -> None:
        with self._lock:
            self._note(files, lambda own: os.close(os.open(_UNSENT, _NEW_FILE, 0o600, dir_fd=own)))

    def _note(self, files: Iterable[Attachment], change: Callable[[int], None]) -> None:
        for file in files:
            try:
                with self._open(file.id) as own:
                    change(own)
            except (OSError, EyeballError) as error:  # it is only kept for another time than it should be
                log.warning("How long a file of a chat is kept could not be noted: %s", type(error).__name__)

    def tidy(self) -> None:
        """Throws away what is too old. Only what is named as this names it: anything else there is somebody's own."""
        with contextlib.suppress(FileNotFoundError, EyeballError), self._open() as folder:
            for name in os.listdir(folder):
                try:
                    if _BEING_DELETED.fullmatch(name):  # by a server that ended in the middle of it
                        shutil.rmtree(name, dir_fd=folder)
                    elif _ID.fullmatch(name) and self._is_too_old(name, folder):
                        with self._lock:  # it may have been sent just now
                            if name in self._arriving or not self._is_too_old(name, folder):
                                continue
                            gone = self._set_aside(name, folder)
                        shutil.rmtree(gone, dir_fd=folder)
                except FileNotFoundError:  # taken away meanwhile
                    pass
                except OSError as error:
                    log.warning("An old file of a chat could not be removed: %s", type(error).__name__)

    def _is_too_old(self, id: str, folder: int) -> bool:
        own = os.open(id, _OPEN_FOLDER, dir_fd=folder)
        try:
            names = os.listdir(own)
            changed = max([os.fstat(own).st_mtime,
                           *(os.stat(name, dir_fd=own, follow_symlinks=False).st_mtime for name in names)])
        finally:
            os.close(own)
        return time.time() - changed > (1 if _UNSENT in names else KEEP_DAYS) * DAY

    @contextlib.contextmanager
    def _open(self, *inside: str, make: bool = False) -> Iterator[int]:
        """The folder, or that of a file in it. `make`: the folder itself, if it is not there."""
        opened = [os.open(self._repo, os.O_RDONLY | os.O_DIRECTORY)]
        try:
            for name in (self._name, _FOLDER):
                if make and name == _FOLDER:
                    with contextlib.suppress(FileExistsError):
                        os.mkdir(name, 0o700, dir_fd=opened[-1])
                opened.append(self._open_plain(name, opened[-1]))
            for name in inside:
                opened.append(os.open(name, _OPEN_FOLDER, dir_fd=opened[-1]))
            yield opened[-1]
        finally:
            for fd in opened:
                os.close(fd)

    def _open_plain(self, name: str, within: int) -> int:
        try:
            return os.open(name, _OPEN_FOLDER, dir_fd=within)
        except OSError as error:
            if error.errno not in (errno.ELOOP, errno.ENOTDIR):
                raise
            where = self._name if name == self._name else f"{self._name}/{name}"
            raise EyeballError(f"{where} in the repo is not a plain folder, so no file is saved there.") from None

    def _used(self, folder: int) -> int:
        """How much is in there or on its way. Folders within a file's folder are not looked into."""
        used = sum(self._arriving.values())
        for name in os.listdir(folder):
            if name in self._arriving:
                continue
            with contextlib.suppress(OSError):  # gone meanwhile
                used += _size(name, folder)
        return used


def _size(name: str, folder: int) -> int:
    found = os.stat(name, dir_fd=folder, follow_symlinks=False)
    if not stat.S_ISDIR(found.st_mode):
        return found.st_size
    own = os.open(name, _OPEN_FOLDER, dir_fd=folder)
    try:
        return sum(each.st_size for inside in os.listdir(own)
                   if stat.S_ISREG((each := os.stat(inside, dir_fd=own, follow_symlinks=False)).st_mode))
    finally:
        os.close(own)


class _New:
    """A file that is arriving. Its methods wait for the disk, so they are called off the event loop, one at a time."""

    def __init__(self, folder: Folder, name: str, most: int) -> None:
        self.id = secrets.token_hex(16)
        self.name = name
        self.most = most
        self.size = 0
        self._folder = folder
        self._fd: int | None = None
        self._has_folder = False

    def begin(self) -> None:
        with self._folder._lock, self._folder._open(make=True) as folder:
            if self._folder._used(folder) + self.most > FOLDER_BYTES:
                raise EyeballError(f"The folder for files, {self._folder._name}/{_FOLDER} in the repo, is full: it can hold "
                                   f"{FOLDER_BYTES // 1024 ** 3} GB. Delete what you no longer need there.")
            self._folder._arriving[self.id] = self.most
            os.fchmod(folder, 0o700)
            _keep_from_git(folder)
            os.mkdir(self.id, 0o700, dir_fd=folder)
            self._has_folder = True
            own = os.open(self.id, _OPEN_FOLDER, dir_fd=folder)
            try:
                os.close(os.open(_UNSENT, _NEW_FILE, 0o600, dir_fd=own))
                self._fd = os.open(self.name, _NEW_FILE, 0o644, dir_fd=own)  # a copy takes the mode along
            finally:
                os.close(own)

    def write(self, piece: bytes) -> None:
        left = memoryview(piece)
        while left:
            left = left[os.write(self._fd, left):]

    def end(self) -> None:
        self._close()
        with self._folder._lock:
            self._folder._arriving.pop(self.id, None)

    def discard(self) -> None:
        with contextlib.suppress(OSError):
            self._close()
        try:
            if self._has_folder:
                self._folder.remove(self.id)
        except (OSError, EyeballError) as error:  # it goes after a day
            log.warning("What arrived of a file could not be removed: %s", type(error).__name__)
        with self._folder._lock:
            self._folder._arriving.pop(self.id, None)

    def _close(self) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            os.close(fd)


def _keep_from_git(folder: int) -> None:
    """Puts a .gitignore in there, whole or not at all. One with something in it, or that is no file, is the owner's."""
    with contextlib.suppress(FileNotFoundError):
        found = os.stat(".gitignore", dir_fd=folder, follow_symlinks=False)
        if found.st_size or not stat.S_ISREG(found.st_mode):
            return
    new = f".gitignore.{secrets.token_hex(8)}"
    fd = os.open(new, _NEW_FILE, 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, "wb") as ignore:
            ignore.write(b"*\n")
        os.rename(new, ".gitignore", src_dir_fd=folder, dst_dir_fd=folder)
    except BaseException:
        os.unlink(new, dir_fd=folder)
        raise


async def _whole(work: Callable, *args) -> None:
    """Does it in a thread, and returns only once it is done, also if this is cancelled: what it writes to must not be
    closed under it."""
    working = asyncio.ensure_future(asyncio.to_thread(work, *args))
    try:
        await asyncio.shield(working)
    except asyncio.CancelledError:
        while not working.done():
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait([working])
        if not working.cancelled():
            working.exception()  # looked at, or asyncio logs it
        raise


def _not_saved(error: OSError) -> EyeballError:
    if error.errno in (errno.ENOSPC, errno.EDQUOT):
        return EyeballError("The disk of the computer is full, so the file was not saved.")
    log.warning("A file for a chat could not be saved: %s", errno.errorcode.get(error.errno, type(error).__name__))
    return EyeballError("The file could not be saved on the computer.")


# What Claude is told

_OPENS = '<eyeball-attachments seal="'
_BLOCK = re.compile(r'<eyeball-attachments seal="([0-9a-f]{64})">(\n.*\n)</eyeball-attachments>', re.DOTALL)
_LIKE_A_TAG = re.compile(r"<(?=[\s/]*eyeball-attachments)", re.IGNORECASE)
_CUT_OFF = re.compile("<(?:" + "|".join(re.escape(_OPENS[1:end]) for end in range(len(_OPENS) - 1, 2, -1)) + ")$")
_SAYS = "Added by Eyeball: the owner attached these files to this message. They are on this computer, at:"
# What to do, and not only what to leave: told just to work elsewhere, a small model unpacked in /tmp and read all of it.
_ASKS = ("Read a file straight from its path. To unpack or convert one, make a new empty folder with `mktemp -d` and use "
         "only that folder, by its full path and without `cd`. Leave the attached files as they are. What the owner should "
         "keep goes where they say, in the repo.")
_TITLE_CUT = 200  # where the SDK cuts a first message, before it takes the space at the end away and puts an ellipsis


def for_claude(text: str, files: list[Attachment], key: bytes) -> str:
    """A message as Claude gets it: the text, then a block that names the files. The seal in it is for `taken_apart`.
    Claude cannot check that, so a text that holds something like such a block gets an &lt; there."""
    text = _LIKE_A_TAG.sub("&lt;", text)
    if not files:
        return text
    paths = "".join(f"- {json.dumps(file.path, ensure_ascii=False)}\n" for file in files)
    inside = f"\n{_SAYS}\n{paths}{_ASKS}\n"
    block = f'{_OPENS}{_seal(text, inside, key)}">{inside}</eyeball-attachments>'
    return f"{text}\n\n{block}" if text.strip() else block


def taken_apart(told: str, key: bytes) -> tuple[str, list[str]]:
    """The owner's text, and the names of the files. A block that was not made here, for this text, is text."""
    start = told.rfind(_OPENS)
    block = _BLOCK.fullmatch(told[start:].rstrip()) if start != -1 else None
    text = told[:max(start, 0)]
    if not key or block is None or not hmac.compare_digest(block[1], _seal(text, block[2], key)):
        return told, []
    names = [json.loads(line[2:]).rpartition("/")[2] for line in block[2].split("\n") if line.startswith("- ")]
    return text.removesuffix("\n\n"), names


def without_block(title: str) -> str:
    """A session's title, which Claude Code makes of the first message, and may have cut within the block."""
    text, opens, _ = title.partition(_OPENS)
    if not opens:
        whole = title.removesuffix("\u2026")
        text = _CUT_OFF.sub("", whole)
        if text == whole or not _TITLE_CUT - 1 <= len(whole) < len(title):
            return title
    return text.strip() or "Attached files"


def _seal(text: str, inside: str, key: bytes) -> str:
    # Without what a program on the way may change: the space around a text, line ends, what cannot be printed.
    said = "".join(c for c in text if c.isprintable() and c not in " \ufffd")
    return hmac.new(key, json.dumps([said, inside]).encode(), hashlib.sha256).hexdigest()


def seal_key(config_dir: Path) -> bytes:
    """The one of this computer, made if there is none. It lies outside of every repo. If it cannot be kept, one for
    this run: the files of earlier messages are then shown as the text that Claude got."""
    path = config_dir / "attachments_key"
    try:
        config_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with atomic.file_lock(path):
            with contextlib.suppress(FileNotFoundError, ValueError):
                key = bytes.fromhex(path.read_text(encoding="ascii"))
                if len(key) == 32:
                    return key
            key = secrets.token_bytes(32)
            with atomic.temp_beside(path, key.hex()) as whole:
                os.replace(whole, path)
            return key
    except OSError as error:
        log.warning("The key for the files of chats could not be kept: %s", type(error).__name__)
        return secrets.token_bytes(32)
