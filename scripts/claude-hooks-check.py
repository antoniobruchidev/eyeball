#!/usr/bin/env python3
"""Check by hand how the real Claude Code behaves where Eyeball's chat and
permission questions depend on it. Run it for a new version of Claude Code.

It starts a few short sessions on the smallest model, with settings of its own,
in a folder that Claude Code already trusts, and prints what the hooks saw. It
uses a little of the account's allowance and writes only to a temporary folder.
Not a test: it needs the network and a signed-in Claude Code.

    python3 scripts/claude-hooks-check.py [--cwd FOLDER] [SCENARIO ...]
"""
import argparse
import fcntl
import json
import os
import pty
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
from pathlib import Path

EVENTS = ("SessionStart", "UserPromptSubmit", "MessageDisplay", "PostToolUse", "PostToolUseFailure",
          "Notification", "SubagentStop", "Stop", "StopFailure", "SessionEnd")


def hook(folder: Path) -> None:
    """One hook process: note the event; a question waits for its answer file."""
    at = time.monotonic()
    body = json.load(sys.stdin)
    line = {"at": at, "claude_pid": os.environ.get("CLAUDE_PID"), "body": body}
    log = folder / "log.jsonl"
    with log.open("a") as out:
        fcntl.flock(out, fcntl.LOCK_EX)
        out.write(json.dumps(line) + "\n")
    if body["hook_event_name"] != "PermissionRequest":
        return
    asked = sum(1 for x in read(folder) if x["body"]["hook_event_name"] == "PermissionRequest")
    answer = folder / f"answer{asked}"
    while not answer.exists():
        time.sleep(0.05)
    print(answer.read_text())


def read(folder: Path) -> list[dict]:
    log = folder / "log.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


class Session:
    def __init__(self, folder: Path, cwd: str, mode: str):
        self.folder, self.screen = folder, b""
        command = f"{sys.executable} -I {Path(__file__).resolve()} --hook {folder}"
        hooks = {e: [{"hooks": [{"type": "command", "command": command, "async": True}]}]
                 for e in EVENTS}
        hooks["PermissionRequest"] = [
            {"hooks": [{"type": "command", "command": command, "timeout": 600}]}]
        (folder / "settings.json").write_text(json.dumps({"hooks": hooks}))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("CLAUDE", "EYEBALL", "ANTHROPIC"))}
        env.update(TERM="xterm-256color", DISABLE_AUTOUPDATER="1")
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(cwd)
            os.execvpe("claude", ["claude", "--model", "haiku", "--permission-mode", mode,
                                  "--setting-sources", "", "--strict-mcp-config",
                                  "--settings", str(folder / "settings.json")], env)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 150, 0, 0))
        threading.Thread(target=self._drain, daemon=True).start()

    def _drain(self) -> None:
        try:
            while True:
                self.screen += os.read(self.fd, 65536)
        except OSError:
            pass

    def events(self, name: str) -> list[dict]:
        return [x for x in read(self.folder) if x["body"]["hook_event_name"] == name]

    def wait(self, name: str, count: int = 1, seconds: float = 45) -> dict:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            found = self.events(name)
            if len(found) >= count:
                return found[count - 1]
            time.sleep(0.05)
        raise TimeoutError(f"no {name} number {count}")

    def type(self, text: str, paste: bool = True) -> None:
        if paste:
            os.write(self.fd, b"\x1b[200~" + text.encode() + b"\x1b[201~")
            time.sleep(0.5)
            text = "\r"
        os.write(self.fd, text.encode())

    def answer(self, number: int, decision: dict) -> None:
        text = json.dumps({"hookSpecificOutput": {
            "hookEventName": "PermissionRequest", "decision": decision}})
        aside = self.folder / f".answer{number}"
        aside.write_text(text)
        aside.rename(self.folder / f"answer{number}")

    def close(self) -> None:
        for number in range(1, 9):  # let every waiting hook go
            if not (self.folder / f"answer{number}").exists():
                (self.folder / f"answer{number}").write_text("")
        try:
            os.kill(self.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        os.waitpid(self.pid, 0)
        # Not left behind, or `claude --continue` in that folder would take it up.
        for x in read(self.folder):
            plan_file = (x["body"].get("tool_input") or {}).get("planFilePath")
            if plan_file:
                Path(plan_file).unlink(missing_ok=True)
        for path in {x["body"].get("transcript_path") for x in read(self.folder)} - {None}:
            Path(path).unlink(missing_ok=True)
            shutil.rmtree(Path(path).with_suffix(""), ignore_errors=True)
        plain = re.sub(rb"\x1b(\[[0-9;?<>=]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)|.)", b" ", self.screen)
        (self.folder / "screen.txt").write_bytes(plain)


def keys(event: dict) -> str:
    return ", ".join(sorted(event["body"]))


def late(s: Session, say) -> None:
    """An answer in the terminal, then a late one from the hook."""
    f = s.folder
    (f / "one.sh").write_text(
        f"ps -o pgid=,tpgid= -p $$ > {f}/group; echo \"pid=${{CLAUDE_PID:-none}}\" > {f}/env; touch {f}/one\n")
    s.type(f"Use the Bash tool to run exactly `bash {f}/one.sh`. When it is done, use the Bash tool "
           f"again, in a separate call, to run exactly `touch {f}/two`. Do nothing else.")
    first = s.wait("PermissionRequest")
    say("question has", keys(first))
    time.sleep(1.5)
    s.type("\r", paste=False)
    s.wait("PermissionRequest", 2)
    say("answered at the terminal while the hook waited", (f / "one").exists())
    done = s.wait("PostToolUse")
    say("same tool_input in PostToolUse", done["body"]["tool_input"] == first["body"]["tool_input"])
    say("same input apart from the description", done["body"]["tool_input"].get("command")
        == first["body"]["tool_input"].get("command"))
    s.answer(1, {"behavior": "allow"})
    time.sleep(5)
    say("a late Allow of question 1 let question 2 through (should be False)", (f / "two").exists())
    notes = s.events("Notification")
    say("notices so far", [n["body"].get("notification_type") for n in notes])
    asked = s.events("PermissionRequest")[1]
    s.answer(2, {"behavior": "deny"})
    s.wait("Stop")
    say("question 2 denied by the hook, file made (should be False)", (f / "two").exists())
    say("after Deny, PostToolUse / PostToolUseFailure",
        (len(s.events("PostToolUse")), len(s.events("PostToolUseFailure"))))
    say("seconds from question 2 to Stop", round(s.events("Stop")[0]["at"] - asked["at"], 1))
    say("command's group and the terminal's", (f / "group").read_text().split())
    say("CLAUDE_PID in a command / in a hook", ((f / "env").read_text().strip(), first["claude_pid"]))


def until(done, seconds: float = 30) -> bool:
    end = time.monotonic() + seconds
    while not done() and time.monotonic() < end:
        time.sleep(0.05)
    return bool(done())


def ask_helper(s: Session, say) -> dict:
    s.type("Use the Agent tool once, with the general-purpose type, telling it to run exactly "
           f"`touch {s.folder}/sub` with its Bash tool. Do not run it yourself.")
    asked = s.wait("PermissionRequest", seconds=60)
    say("question from", (asked["body"]["tool_name"], "agent_id" in asked["body"]))
    until(lambda: s.events("Stop"), 15)
    say("Claude's own turn ended with that question open", len(s.events("Stop")))
    return asked


def helper(s: Session, say) -> None:
    """A question from a helper (subagent), answered by the hook."""
    asked = ask_helper(s, say)
    s.answer(1, {"behavior": "allow"})
    say("the hook's Allow ran it", until((s.folder / "sub").exists))
    until(lambda: s.events("SubagentStop"))
    for x in read(s.folder):
        if x["at"] > asked["at"]:
            say("then", (x["body"]["hook_event_name"], x["body"].get("tool_name"), "agent_id" in x["body"],
                         x["body"].get("prompt", "")[:20], x["body"].get("background_tasks")))


def typed(s: Session, say) -> None:
    """Text and Enter while only a helper's question is open."""
    ask_helper(s, say)
    before = len(s.events("UserPromptSubmit"))
    s.type("hello")
    say("the text's Enter answered Yes", until((s.folder / "sub").exists, 8))
    say("the text was sent as a message", len(s.events("UserPromptSubmit")) - before)


def escape(s: Session, say) -> None:
    """Esc on a question, at the terminal."""
    s.type(f"Use the Bash tool to run exactly `touch {s.folder}/esc`.")
    asked = s.wait("PermissionRequest")
    time.sleep(1.5)
    s.type("\x1b", paste=False)
    time.sleep(6)
    say("reported afterwards", [x["body"]["hook_event_name"] for x in read(s.folder) if x["at"] > asked["at"]])


def several(s: Session, say) -> None:
    """Two questions, one with several answers, by the hook."""
    s.type("Use the AskUserQuestion tool once with two questions: which colour (Red or Blue, one answer), "
           "and which fruits (Apple, Pear, Plum, multiSelect true). Then repeat exactly what I chose.")
    asked = s.wait("PermissionRequest")["body"]["tool_input"]
    first, second = (q["question"] for q in asked["questions"])
    s.answer(1, {"behavior": "allow", "updatedInput": {
        **asked, "answers": {first: "Something of my own", second: "Apple, Plum"}}})
    s.wait("Stop")
    say("Claude said", s.events("Stop")[0]["body"].get("last_assistant_message"))
    say("tool_input afterwards is the same", [x["body"]["tool_input"] == asked for x in s.events("PostToolUse")])


def plan(s: Session, say) -> None:
    """A plan to approve, allowed by the hook."""
    s.type("Plan, in one short line, to create an empty file called x in the temporary folder. Do not "
           "explore and do not ask me anything. Then ask for approval with the ExitPlanMode tool.")
    asked = s.wait("PermissionRequest", seconds=60)["body"]
    say("question from", (asked["tool_name"], sorted(asked["tool_input"])))
    say("mode", asked.get("permission_mode"))
    s.answer(1, {"behavior": "allow", "updatedInput": asked["tool_input"]})
    say("the plan was taken", until(lambda: any(
        x["body"]["tool_name"] == "ExitPlanMode" for x in s.events("PostToolUse")), 15))
    until(lambda: len(s.events("PermissionRequest")) > 1 or s.events("Stop"), 20)
    say("afterwards", [(x["body"]["hook_event_name"], x["body"].get("tool_name"), x["body"].get("permission_mode"))
                       for x in read(s.folder) if x["body"]["hook_event_name"] != "MessageDisplay"][3:])


def options(s: Session, say) -> None:
    """A question with options, answered by the hook."""
    s.type("Use the AskUserQuestion tool to ask me one question: which colour, with the options Red "
           "and Blue. Then say in one word which I chose.")
    asked = s.wait("PermissionRequest")["body"]
    say("question from", asked["tool_name"])
    say("input", json.dumps(asked["tool_input"])[:400])
    question = asked["tool_input"]["questions"][0]["question"]
    s.answer(1, {"behavior": "allow", "updatedInput": {
        **asked["tool_input"], "answers": {question: "Blue"}}})
    try:
        s.wait("Stop", seconds=20)
        say("Claude said", s.events("Stop")[0]["body"].get("last_assistant_message"))
    except TimeoutError:
        say("the hook's answer was taken", False)


def pace(s: Session, say) -> None:
    """How texts arrive, how a pasted prompt looks, and the end."""
    s.type("Write twelve lines about the sea.\nEach line is one full sentence.")
    s.wait("Stop", seconds=60)
    time.sleep(1.5)
    sent, stop = s.events("UserPromptSubmit")[0], s.events("Stop")[0]
    parts = s.events("MessageDisplay")
    say("prompt as the hook sees it", sent["body"]["prompt"])
    say("a part has", keys(parts[0]) if parts else None)
    say("parts, seconds after the prompt", [round(p["at"] - sent["at"], 1) for p in parts])
    say("final part, then Stop, seconds", round(stop["at"] - parts[-1]["at"], 2) if parts else None)
    say("one prompt_id for all", len({x["body"].get("prompt_id") for x in [sent, stop, *parts]}) == 1)
    joined = "".join(p["body"]["delta"] for p in sorted(parts, key=lambda p: p["body"]["index"]))
    say("the parts make Stop's text", joined.split() == stop["body"]["last_assistant_message"].split())
    s.type("/exit")
    time.sleep(3)
    say("SessionEnd arrived", len(s.events("SessionEnd")))


def denied(s: Session, say) -> None:
    """How long the question stays on the screen after a Deny from the hook."""
    f = s.folder
    s.type(f"Use the Bash tool to run exactly `touch {f}/deny`. If that is refused, only say no.")
    s.wait("PermissionRequest")
    s.wait("Notification", seconds=20)
    say("CLAUDE_PID in the notice's hook", s.events("Notification")[0]["claude_pid"] == s.events("PermissionRequest")[0]["claude_pid"])
    time.sleep(1)
    size, at = len(s.screen), time.monotonic()
    say("screen quiet while the question is open", (time.sleep(1.5), len(s.screen) - size)[1])
    size, at = len(s.screen), time.monotonic()
    s.answer(1, {"behavior": "deny"})
    until(lambda: len(s.screen) > size + 200, 10)
    say("seconds until the screen changed", round(time.monotonic() - at, 2))
    s.wait("Stop")
    say("file made", (f / "deny").exists())


def plan_here(s: Session, say) -> None:
    """A plan and options, both answered in the terminal: what is reported."""
    s.type("Plan, in one short line, to create an empty file called x in the temporary folder. Do not "
           "explore and do not ask me anything. Then ask for approval with the ExitPlanMode tool.")
    asked = s.wait("PermissionRequest", seconds=60)["body"]
    time.sleep(2)
    s.type("\r", paste=False)
    until(lambda: any(x["body"]["tool_name"] == "ExitPlanMode" for x in s.events("PostToolUse")), 20)
    done = [x["body"] for x in s.events("PostToolUse") if x["body"]["tool_name"] == "ExitPlanMode"]
    say("plan reported with the same input", [x["tool_input"] == asked["tool_input"] for x in done])
    say("keys", (sorted(asked["tool_input"]), [sorted(x["tool_input"]) for x in done]))


def options_here(s: Session, say) -> None:
    """Options answered in the terminal."""
    s.type("Use the AskUserQuestion tool to ask me one question: which colour, with the options Red "
           "and Blue. Then say in one word which I chose.")
    asked = s.wait("PermissionRequest")["body"]
    time.sleep(2)
    s.type("\r", paste=False)
    s.wait("PostToolUse", 1, 20)
    done = s.events("PostToolUse")[-1]["body"]
    say("keys", (sorted(asked["tool_input"]), sorted(done["tool_input"])))
    say("same questions", done["tool_input"].get("questions") == asked["tool_input"]["questions"])


def files_here(s: Session, say) -> None:
    """A file written, then changed, both allowed in the terminal."""
    f = s.folder
    s.type(f"Use the Write tool to create {f}/note.txt with the text `one`. Then use the Edit tool to replace "
           "`one` by `two` in it. Then use the WebFetch tool on https://example.com and tell me its title.")
    for n in (1, 2, 3):
        s.wait("PermissionRequest", n, 60)
        time.sleep(2)
        s.type("\r", paste=False)
        until(lambda: len([x for x in s.events("PostToolUse") if x["at"] > s.events("PermissionRequest")[n - 1]["at"]]) > 0, 30)
    for q in s.events("PermissionRequest"):
        q = q["body"]
        same = [x["body"]["tool_input"] == q["tool_input"] for x in s.events("PostToolUse") if x["body"]["tool_name"] == q["tool_name"]]
        say(q["tool_name"], (same, sorted(q["tool_input"]), [sorted(x["body"]["tool_input"]) for x in s.events("PostToolUse") if x["body"]["tool_name"] == q["tool_name"]]))


def parallel(s: Session, say) -> None:
    """Two commands asked for at once."""
    f = s.folder
    s.type(f"In one single response, make two parallel Bash tool calls: `mkdir {f}/p1` and `mkdir {f}/p2`.")
    s.wait("PermissionRequest")
    time.sleep(3)
    say("questions reported at once", len(s.events("PermissionRequest")))
    s.type("\r", paste=False)
    s.wait("PermissionRequest", 2, 20)
    time.sleep(1.5)
    say("first command ran before the second was answered", ((f / "p1").exists(), (f / "p2").exists()))
    say("reports by then", [(x["body"]["hook_event_name"], x["body"].get("tool_input", {}).get("command", "")[-2:]) for x in read(f)][2:])
    s.type("\r", paste=False)
    s.wait("Stop")
    say("order", [(x["body"]["hook_event_name"], x["body"].get("tool_input", {}).get("command", "")[-2:]) for x in read(f)
                  if x["body"]["hook_event_name"] != "MessageDisplay"][2:])


def helper_end(s: Session, say) -> None:
    """Which process a helper's end reports."""
    ask_helper(s, say)
    s.answer(1, {"behavior": "allow"})
    until(lambda: s.events("SubagentStop"), 40)
    start = s.events("SessionStart")[0]["claude_pid"]
    say("SubagentStop: CLAUDE_PID same as Claude's", [(x["claude_pid"], x["claude_pid"] == start, "agent_id" in x["body"]) for x in s.events("SubagentStop")])


def background(s: Session, say) -> None:
    """A background command that ends while Claude's own question is open."""
    f = s.folder
    s.type(f"First use the Bash tool with run_in_background true to run exactly `sleep 25`. Right after it has started, "
           f"use the Bash tool, not in the background, to run exactly `touch {f}/fg`. Do nothing else.")
    s.wait("PermissionRequest")
    first = s.events("PermissionRequest")[0]["body"]["tool_input"]
    n = 1
    if "sleep" in first.get("command", ""):
        s.answer(1, {"behavior": "allow"}); n = 2
    asked = s.wait("PermissionRequest", n, 40)
    say("open question", asked["body"]["tool_input"].get("command", "")[-10:])
    time.sleep(35)
    say("file made (should be False)", (f / "fg").exists())
    say("reported while it was open", [(x["body"]["hook_event_name"], x["body"].get("tool_name"), x["body"].get("notification_type"), (x["body"].get("prompt") or "")[:40], round(x["at"] - asked["at"], 1)) for x in read(f) if x["at"] > asked["at"]])


def queued(s: Session, say) -> None:
    """A message typed while Claude works, and then a question."""
    f = s.folder
    s.type(f"Use the Bash tool to run exactly `sleep 6; touch {f}/q1`. When it is done, use the Bash tool again, in a "
           f"separate call, to run exactly `touch {f}/q2`. Do nothing else.")
    s.wait("PermissionRequest")
    s.answer(1, {"behavior": "allow"})
    time.sleep(2)
    s.type("When all of that is done, say thanks.")
    asked = s.wait("PermissionRequest", 2, 40)
    time.sleep(9)
    say("q2 made (should be False)", (f / "q2").exists())
    say("all", [(x["body"]["hook_event_name"], x["body"].get("tool_name"), (x["body"].get("prompt") or "")[:30], round(x["at"] - asked["at"], 1)) for x in read(f) if x["body"]["hook_event_name"] != "MessageDisplay"])


SCENARIOS = {
    one.__name__: one for one in (
        late, helper, typed, escape, denied, parallel, files_here, options, several, options_here,
        plan, plan_here, pace, helper_end, background, queued)
}


def run(name: str, base: Path, cwd: str) -> list[str]:
    folder = base / name
    folder.mkdir()
    lines = [f"== {name}: {SCENARIOS[name].__doc__}"]
    session = Session(folder, cwd, "plan" if name.startswith("plan") else "default")
    try:
        session.wait("SessionStart")
        time.sleep(1.5)
        SCENARIOS[name](session, lambda what, value: lines.append(f"  {what}: {value}"))
    except Exception as exc:
        lines.append(f"  STOPPED: {type(exc).__name__}: {exc} (see {folder}/screen.txt)")
    finally:
        session.close()
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--hook", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--cwd", default=os.getcwd())
    parser.add_argument("scenarios", nargs="*", metavar="SCENARIO", help=", ".join(SCENARIOS))
    args = parser.parse_args()
    if args.hook:
        hook(args.hook)
        return 0
    base = Path(tempfile.mkdtemp(prefix="claude-hooks-"))
    print(subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip(), base)
    results: dict[str, list[str]] = {}
    names = args.scenarios or list(SCENARIOS)
    threads = [threading.Thread(target=lambda n=n: results.update({n: run(n, base, args.cwd)})) for n in names]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for name in names:
        print("\n".join(results[name]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
