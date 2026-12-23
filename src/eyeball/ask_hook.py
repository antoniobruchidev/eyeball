"""`eyeball ask`: tells the terminal's server that Claude asks for permission,
and gives Claude the owner's answer from the phone.

Claude Code waits for this one, but the question stays usable in the terminal
meanwhile. So whatever goes wrong here ends in silence, which decides nothing.
Like `chat_hook` it imports next to nothing. The other side is `questions.Book`.

It also runs when a session starts, which tells the server that this Claude has
the hook, and when a helper of Claude's ends, which closes the helper's questions.
"""
import os
import sys
import time

from .chat_hook import claude_pid, in_terminal, request

# Claude Code stops the hook after 600 seconds; this ends before that.
LIMIT = 590
PAUSE = 0.5
# Seconds for connecting, and again for sending and the answer.
TIMEOUT = 5
# The same for telling the server that the answer arrived. Both together have
# to be less than `questions.SETTLE`.
CONFIRM_TIMEOUT = 1
MAX_INPUT_BYTES = 64 * 1024
_MAX_ANSWER_BYTES = 1024 * 1024


def fingerprint(tool: str, tool_input: object) -> str:
    """The same for a question and for the report that its tool ran: Claude Code
    gives a question no id. It also spares sending a whole file twice."""
    # These two are reported with another input if the terminal answered:
    # options with the answers and notes added, a plan with none at all.
    import hashlib
    import json

    if tool == "AskUserQuestion" and isinstance(tool_input, dict):
        tool_input = tool_input.get("questions")
    elif tool == "ExitPlanMode":
        tool_input = None
    return hashlib.sha256(json.dumps([tool, tool_input], sort_keys=True).encode()).hexdigest()


def _size(value: object) -> int:
    import json
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8", "replace"))


def shortened(tool_input: dict) -> tuple[dict, bool]:
    """What the phone shows of the input, and whether that is not all of it."""
    if _size(tool_input) <= MAX_INPUT_BYTES:
        return tool_input, False
    out, left = {}, MAX_INPUT_BYTES - 1024
    for key, value in tool_input.items():
        # A character takes six bytes at most, for example \u0007.
        if isinstance(value, str) and _size(value) > left // 2:
            value = value[: left // 12]
        size = _size({key: value})
        if size <= left:
            out[key] = value
            left -= size
    return out, True


def question_texts(tool_input: object) -> list[str] | None:
    """The questions of an AskUserQuestion, or None if they cannot be read."""
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    if not isinstance(questions, list) or not questions:
        return None
    texts = [q.get("question") if isinstance(q, dict) else None for q in questions]
    return texts if all(isinstance(text, str) for text in texts) else None


def _decision(answer: object, tool: str, tool_input: dict, cut: bool) -> dict | None:
    """What to tell Claude. Always about this process's own copy of the input,
    never one that came back; None for anything but a plain answer."""
    if not isinstance(answer, dict) or len(answer) != 1:
        return None
    if answer.get("allow") is False:
        return {"behavior": "deny"}
    if cut:
        return None  # the owner has not seen all of it
    if tool == "AskUserQuestion":
        answers, texts = answer.get("answers"), question_texts(tool_input)
        if (not isinstance(answers, dict) or texts is None or set(answers) != set(texts)
                or not all(isinstance(text, str) for text in answers.values())):
            return None
        return {"behavior": "allow", "updatedInput": {**tool_input, "answers": answers}}
    if answer.get("allow") is not True:
        return None
    if tool == "ExitPlanMode":  # Claude Code asks for the input here
        return {"behavior": "allow", "updatedInput": tool_input}
    return {"behavior": "allow"}


def _call(env, method: str, path: str, body: bytes = b"") -> dict:
    import json

    head, _, content = request(env, method, path, body, TIMEOUT, _MAX_ANSWER_BYTES).partition(b"\r\n\r\n")
    if head.split(b" ", 2)[1] != b"200":
        raise ValueError("refused")
    answer = json.loads(content)
    if not isinstance(answer, dict):
        raise ValueError("not an answer")
    return answer


def run(stdin, env, at: float) -> str | None:
    """Report the event; for a question, wait and return what to print."""
    if not in_terminal(env):
        return None
    import json

    parent, claude = os.getppid(), claude_pid(env)
    payload = json.loads(stdin.read())
    name = payload["hook_event_name"]
    event = {"event": name, "at": at, "pid": claude}
    event |= {key: payload[key] for key in ("session_id", "agent_id", "source") if key in payload}
    asks = name == "PermissionRequest"
    if asks:
        tool, tool_input = payload["tool_name"], payload["tool_input"]
        shown, cut = shortened(tool_input)
        event |= {"tool": tool, "input": shown, "cut": cut, "call": fingerprint(tool, tool_input)}
    opened = _call(env, "POST", "questions",
                   json.dumps(event, ensure_ascii=False).encode("utf-8", "replace"))
    question = opened.get("id")
    if not (asks and isinstance(question, str) and question.replace("_", "").isalnum()):
        return None
    while time.monotonic() - at < LIMIT and _claude_waits(parent, claude):
        got = _call(env, "GET", f"questions/{question}")
        if got.get("id") != question or got.get("open") is not True:
            return None  # answered at the terminal
        if got.get("answer") is not None:
            decision = _decision(got["answer"], tool, tool_input, cut)
            if decision is None:
                return None
            out = json.dumps({"hookSpecificOutput": {
                "hookEventName": "PermissionRequest", "decision": decision}})
            try:
                request(env, "POST", f"questions/{question}/taken", timeout=CONFIRM_TIMEOUT)
            except Exception:
                # Claude gets the answer all the same. Unconfirmed, it holds
                # text back for longer. Kept back, it could still count as
                # given: a server that was busy hears of it later.
                pass
            return out
        time.sleep(PAUSE)
    return None


def _claude_waits(parent: int, claude: int | None) -> bool:
    """Nothing ends a hook whose Claude was killed. Its parent may be a shell
    that Claude started it with, so both are looked at."""
    if os.getppid() != parent:
        return False
    if claude is not None:
        try:
            os.kill(claude, 0)
        except ProcessLookupError:
            return False
        except OSError:
            pass
    return True


def main() -> int:
    """Never fails, and prints nothing but the owner's answer."""
    at = time.monotonic()
    try:
        out = run(sys.stdin.buffer, os.environ, at)
        if out:
            print(out, flush=True)
    except Exception:
        pass
    return 0
