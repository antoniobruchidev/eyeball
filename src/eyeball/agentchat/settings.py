"""The mode and the model of each session's last chat here, so that a resumed one goes on with them.

Claude Code itself starts a resumed session with what the owner's settings name, which may ask less than the chat did.
Nothing that was said is kept here, nor a title. The file lies outside the repo, where a chat's own Claude may write and
would choose how much it is asked the next time.
"""

import hashlib
import json
import logging
import os
import re
import secrets
from pathlib import Path

from .. import atomic, files

MOST_SESSIONS = 500
UNREADABLE = "unreadable"  # in place of a mode: there may have been one. It is no mode, so it is never set.

_DAMAGED = (ValueError, RecursionError)
_ANYTHING = object()  # the file could not say

log = logging.getLogger(__name__)


def settings_file(config_dir: Path, repo_root: Path) -> Path:
    """Where those of a repo are, which its worktrees share as they share the sessions."""
    repo = files.main_checkout(repo_root)
    name = re.sub(r"[^A-Za-z0-9_.-]", "-", repo.name).lstrip(".")  # for the owner, who may look for it
    return config_dir / "chat_settings" / f"{name}-{hashlib.sha256(os.fsencode(repo)).hexdigest()[:12]}.json"


class SessionSettings:
    """The file may be another server's too, as when two run for one repo: it is read each time, and written under a
    lock with only the one session changed. While it cannot be read, or a damaged one lies beside it, a session that it
    does not name is not taken for one that nothing is known of."""

    def __init__(self, path: Path) -> None:
        self._path = path
        # What could not be written, by session, with what the file said then: another server's later word counts more.
        self._unsaved: dict[str, tuple[dict, object]] = {}

    def get(self, session_id: str) -> tuple[str | None, str | None]:
        """Mode and model; None for what is not known."""
        try:
            sessions = self._read()
        except (OSError, *_DAMAGED) as error:
            log.warning("The modes of earlier chats could not be read: %s", type(error).__name__)
            sessions = None
        said = _ANYTHING if sessions is None else sessions.get(session_id)
        kept = self._unsaved_of(session_id, said) or (None if said is _ANYTHING else said)
        if kept:
            return kept["mode"], kept["model"]
        return (UNREADABLE if sessions is None or self._was_damaged() else None), None

    def put(self, session_id: str, mode: str, model: str | None) -> bool:
        """Whether it is saved. If not, it still counts for this server."""
        new = {"mode": mode, "model": model}
        try:
            self._write(session_id, new)
            return True
        except OSError as error:
            log.warning("The mode of a chat could not be saved: %s", type(error).__name__)
        try:
            said = self._read().get(session_id)
        except (OSError, *_DAMAGED):
            said = _ANYTHING
        self._unsaved[session_id] = new, said
        return False

    def touch(self, session_id: str) -> None:
        """The session is used again, so others go before it when there are too many."""
        try:
            self._write(session_id, None)
        except OSError as error:
            log.warning("The use of a chat could not be noted: %s", type(error).__name__)

    def _write(self, session_id: str, new: dict | None) -> None:
        self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with atomic.file_lock(self._path):
            try:
                sessions = self._read()
                unsaved = {id: self._unsaved_of(id, sessions.get(id)) for id in self._unsaved}
            except _DAMAGED:
                if new is None:
                    return
                self._set_aside()
                sessions, unsaved = {}, {id: kept for id, (kept, _) in self._unsaved.items()}
            before = list(sessions.items())
            sessions |= {id: kept for id, kept in unsaved.items() if kept}
            now = new or sessions.get(session_id)
            if now:
                sessions.pop(session_id, None)
                sessions[session_id] = now
            while len(sessions) > MOST_SESSIONS:
                del sessions[next(iter(sessions))]
            if list(sessions.items()) != before:
                with atomic.temp_beside(self._path, json.dumps({"sessions": sessions})) as whole:
                    os.replace(whole, self._path)
                atomic.sync_folder(self._path.parent)
        self._unsaved.clear()

    def _unsaved_of(self, session_id: str, said: object) -> dict | None:
        """What could not be written for that session, unless the file, which now has `said`, was changed since."""
        kept, then = self._unsaved.get(session_id, (None, None))
        return kept if _ANYTHING in (said, then) or said == then else None

    def _set_aside(self) -> None:
        """Keeps a damaged file. As long as it is there, it is known that something is missing."""
        aside = self._path.with_name(f"{self._path.name}.broken-{secrets.token_hex(4)}")
        os.chmod(self._path, 0o600)
        os.replace(self._path, aside)
        log.warning("The modes of earlier chats were damaged. The file is now %s", aside)

    def _was_damaged(self) -> bool:
        return any(self._path.parent.glob(f"{self._path.name}.broken-*"))

    def _read(self) -> dict[str, dict]:
        """By id, the one used last at the end. Raises OSError, or one of `_DAMAGED`."""
        try:
            return _checked(json.loads(self._path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return {}


def _checked(data: object) -> dict[str, dict]:
    sessions = data.get("sessions") if isinstance(data, dict) else None
    if not isinstance(sessions, dict):
        raise ValueError("not a list of sessions")
    for kept in sessions.values():
        if not (isinstance(kept, dict) and isinstance(kept.get("mode"), str)
                and isinstance(kept.get("model"), str | None) and "model" in kept):
            raise ValueError("not a session's settings")
    return sessions
