"""What the chats leave in the phone's inbox: a reply, and each open question.

The inbox is read without the unlock, so a question's notice names the agent and the tool, never what is asked.
"""

import contextlib
import secrets
from collections.abc import Callable, Iterator
from typing import Any

from .. import replies, store
from ..errors import NotFound

_TOOL_LENGTH = 60


class Notices:
    """`connect`: opens the store. `buzz`: called with the notice's kind; it follows the "Buzz my phone" setting."""

    def __init__(self, connect: Callable[[], Any], buzz: Callable[[str], None]) -> None:
        self._connect = connect
        self._buzz = buzz
        self._questions: dict[str, tuple[str, str]] = {}  # id of an open question -> its chat and inbox item

    def asked(self, chat_id: str, agent_name: str, question: dict) -> None:
        with self._inbox() as conn:
            item = store.add_permission_item(conn, chat_id, _message(agent_name, question), keep=self._of(chat_id))
        self._questions[question["id"]] = chat_id, item["id"]
        self._buzz("permission")

    def over(self, question_id: str) -> None:
        asked = self._questions.pop(question_id, None)
        if asked:
            with self._inbox() as conn, contextlib.suppress(NotFound):  # put away long ago
                store.dismiss_item(conn, asked[1])

    def replied(self, chat_id: str, text: str) -> None:
        with self._inbox() as conn:
            store.add_reply_item(conn, f"r_{secrets.token_hex(4)}", chat_id, text, replies.segments(text),
                                 keep=self._of(chat_id))
        self._buzz("reply")

    def read(self, chat_id: str) -> None:
        with self._inbox() as conn:
            store.dismiss_replies(conn, chat_id)

    def kept(self) -> set[str]:
        """The inbox items of the open questions."""
        return {item for _, item in self._questions.values()}

    def item_of(self, question_id: str) -> str | None:
        return self._questions.get(question_id, (None, None))[1]

    def _of(self, chat_id: str) -> set[str]:
        return {item for chat, item in self._questions.values() if chat == chat_id}

    @contextlib.contextmanager
    def _inbox(self) -> Iterator[Any]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()


def _message(agent_name: str, question: dict) -> str:
    # The phone reads the agent's name from these words (`agentOf` in mobile/src/agentChats.ts): change the two together.
    if question["kind"] == "choice":
        return f"{agent_name} asks you something"
    if question["kind"] == "plan":
        return f"{agent_name} has a plan for you"
    tool = " ".join(question["tool"].split())[:_TOOL_LENGTH]
    return f"{agent_name} wants to use {tool}"
