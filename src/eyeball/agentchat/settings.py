"""The mode and the model of each session's last chat here, so that a resumed one goes on with them.

Claude Code itself starts a resumed session with what the owner's settings name, which may ask less than the chat did.
Nothing that was said is kept here, nor a title.
"""

import json
import logging
import os
from pathlib import Path

from .. import atomic

MOST_SESSIONS = 500
UNREADABLE = "unreadable"  # in place of a mode: there may have been one. It is no mode, so it is never set.

log = logging.getLogger(__name__)


class SessionSettings:
    """For one server: what it wrote itself counts, whether or not it reached the file."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._sessions: dict[str, dict] | None = None  # by id, the one used last at the end
        self._broken = False

    def get(self, session_id: str) -> tuple[str | None, str | None]:
        """Mode and model; None for what is not known."""
        kept = self._read().get(session_id)
        if kept is None:
            return (UNREADABLE if self._broken else None), None
        return kept["mode"], kept["model"]

    def put(self, session_id: str, mode: str, model: str | None) -> None:
        sessions = self._read()
        new = {"mode": mode, "model": model}
        if sessions.get(session_id) == new and next(reversed(sessions)) == session_id:
            return
        sessions.pop(session_id, None)
        sessions[session_id] = new
        while len(sessions) > MOST_SESSIONS:
            del sessions[next(iter(sessions))]
        try:
            with atomic.temp_beside(self._path, json.dumps({"sessions": sessions})) as whole:
                os.replace(whole, self._path)
        except OSError as error:
            log.warning("The mode of a chat could not be kept for after a restart: %s", type(error).__name__)

    def _read(self) -> dict[str, dict]:
        if self._sessions is None:
            self._sessions = {}
            try:
                self._sessions = _checked(json.loads(self._path.read_text(encoding="utf-8")))
            except FileNotFoundError:
                pass
            except (OSError, ValueError, RecursionError) as error:
                self._broken = True
                log.warning("The modes of earlier chats could not be read: %s", type(error).__name__)
        return self._sessions


def _checked(data: object) -> dict[str, dict]:
    sessions = data.get("sessions") if isinstance(data, dict) else None
    if not isinstance(sessions, dict):
        raise ValueError("not a list of sessions")
    for kept in sessions.values():
        if not (isinstance(kept, dict) and isinstance(kept.get("mode"), str)
                and isinstance(kept.get("model"), str | None) and "model" in kept):
            raise ValueError("not a session's settings")
    return sessions
