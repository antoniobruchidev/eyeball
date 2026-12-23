"""`eyeball chat`: tells the terminal's server what happened in Claude.

Claude Code starts one process per event, several for each reply it streams,
so this imports next to nothing: not the command line, not an http client.
`__main__` comes straight here. The other side is `chat.Chat`.
"""
import os
import sys
import time

# Seconds for each of connecting, sending and the answer.
TIMEOUT = 2
# What the chat needs of a hook's input. The rest, such as paths, stays here.
_FIELDS = (
    "hook_event_name", "session_id", "prompt_id", "source", "reason", "prompt",
    "message_id", "index", "final", "delta", "last_assistant_message",
)
_TEXTS = ("prompt", "delta", "last_assistant_message")
# One more than `chat.MAX_TEXT_BYTES`, so that the chat sees that it is cut.
_MAX_CHARS = 256 * 1024 + 1


def send(stdin, env, at: float) -> None:
    """Post the event to the session Claude runs in. `at` is when it happened:
    the processes of two events may well overtake each other."""
    url = env.get("EYEBALL_REPLY_URL", "")
    token = env.get("EYEBALL_REPLY_TOKEN")
    if not (env.get("EYEBALL_TERMINAL_SESSION") and token
            and url.startswith("http://") and url.endswith("/replies")):
        return  # Claude is not running inside an eyeball terminal
    import json
    import socket

    payload = json.loads(stdin.read())
    if not isinstance(payload, dict) or "agent_id" in payload:
        return  # nothing, or a helper of Claude's; only what Claude itself says is chat
    event = {key: payload[key] for key in _FIELDS if key in payload}
    for key in _TEXTS:
        if isinstance(event.get(key), str):
            event[key] = event[key][:_MAX_CHARS]
    event["at"] = at
    pid = env.get("CLAUDE_PID", "")
    if pid.isdigit():
        event["pid"] = int(pid)
    body = json.dumps(event, ensure_ascii=False).encode("utf-8", "replace")
    host, _, path = url.removeprefix("http://").removesuffix("/replies").partition("/")
    name, _, port = host.rpartition(":")
    head = (f"POST /{path}/chat/events HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
            f"X-Eyeball-Reply-Token: {token}\r\n\r\n")
    # By hand rather than with urllib, whose import takes longer than all of
    # this. It also means no proxy and no redirect: the token stays here.
    with socket.create_connection((name, int(port)), TIMEOUT) as connection:
        connection.sendall(head.encode("latin-1") + body)
        connection.recv(1)  # the server has it once it answers


def main() -> int:
    """Never fails and never prints: a hook that did would only put a notice
    into Claude's transcript."""
    at = time.monotonic()
    try:
        send(sys.stdin.buffer, os.environ, at)
    except Exception:
        pass
    return 0
