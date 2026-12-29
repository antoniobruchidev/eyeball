#!/usr/bin/env python3
"""Check by hand that a dashboard chat still works with the real Claude Code. Run it for a new version of Claude Code
or of the Claude Agent SDK.

It has one short chat in a temporary repo and prints a line for each thing the chat window depends on. It uses a
little of the account's allowance, and Claude Code keeps the session among its own files, as it does with every
session. Not a test: it needs the network and a signed-in Claude Code.

    uv run python scripts/claude-chat-check.py [--folder FOLDER] [--model MODEL]
"""
import argparse
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from claude_agent_sdk import list_sessions

from eyeball.agentchat.claude import ClaudeAgent, chat_env
from eyeball.agentchat.model import Ended, ItemEvent, TaskEvent, TurnEnd

SECONDS = 180  # for one turn
NO = {"answer": "deny", "reason": "Not in this check.", "answers": None}


def forget_outer_claude() -> None:
    """Started by a Claude Code, this has its variables, and the one under test would take itself for its helper."""
    for name in list(os.environ):
        if name == "AI_AGENT" or name.startswith("CLAUDE") and name != "CLAUDE_CONFIG_DIR":
            del os.environ[name]


class Talk:
    def __init__(self, cli: str, repo: Path, model: str, resume: str | None = None):
        self.model = model
        self.answers: dict[str, dict] = {}  # tool -> answer; anything else is a no
        self.questions: list[dict] = []
        self.extra: list[str] = []  # for the next busy turn
        self.seen: list = []  # the events since the last message
        self.agent = ClaudeAgent(cli=cli, cwd=repo, resume=resume, ask=self.ask,
                                 env=chat_env("c_check", "none", "http://127.0.0.1:9/none"),
                                 extra_context=lambda: self.extra.pop() if self.extra else None)

    async def __aenter__(self):
        info = await self.agent.start()
        self.events = self.agent.events()
        try:
            if info.mode != "default":  # the person's settings may say another
                await self.agent.set_mode("default")
            await self.agent.set_model(self.model)
        except BaseException:
            await self.agent.close()
            raise
        return self

    async def __aexit__(self, *_):
        await self.agent.close()

    async def ask(self, question: dict) -> dict:
        self.questions.append(question)
        return self.answers.get(question["tool"], NO)

    async def until(self, wanted):
        """The next event that `wanted` accepts."""
        async with asyncio.timeout(SECONDS):
            async for event in self.events:
                self.seen.append(event)
                if isinstance(event, Ended):
                    raise RuntimeError(event.reason)
                if wanted(event):
                    return event

    async def turn(self, text: str) -> str:
        """Claude's whole answer to `text`."""
        self.seen.clear()
        self.questions.clear()
        await self.agent.send(text)
        await self.until(lambda event: isinstance(event, TurnEnd))
        return self.replies()

    def replies(self) -> str:
        return "\n".join(event.item["text"] for event in self.seen if isinstance(event, ItemEvent)
                         and event.item["t"] == "reply" and event.item["done"])


failed = []


def row(name: str, ok: bool, detail="") -> None:
    if not ok:
        failed.append(name)
    print(f"{'ok' if ok else 'FAILED':8}{name}" + (f": {str(detail)[:200]!r}" if not ok else ""), flush=True)


async def check(cli: str, repo: Path, model: str) -> None:
    async with Talk(cli, repo, model) as talk:
        await talk.turn("Remember the word PINEAPPLE. Reply ok.")
        session = talk.seen[-1].session_id
        row("list", session in [found.session_id for found in list_sessions(directory=str(repo))])

        talk.answers = {"Bash": {"answer": "allow", "reason": None, "answers": None}}
        said = await talk.turn("Run exactly this and nothing else: touch allowed.txt")
        row("allow", bool(talk.questions) and (repo / "allowed.txt").exists(), said)

        talk.answers = {"Bash": {"answer": "deny", "reason": "The owner wants KIWI instead.", "answers": None}}
        said = await talk.turn("Run exactly this once: touch denied.txt. If you may not, do not try anything else and "
                               "tell me the reason you got, word for word.")
        row("deny with reason", bool(talk.questions) and not (repo / "denied.txt").exists() and "KIWI" in said, said)

        talk.answers = {"AskUserQuestion": {"answer": "allow", "reason": None, "answers": {"Tea or coffee?": "Coffee"}}}
        said = await talk.turn('Ask me with your AskUserQuestion tool exactly the one question "Tea or coffee?" with '
                               "the options Tea and Coffee. Then say in one line what I chose.")
        row("choice", [question["kind"] for question in talk.questions] == ["choice"]
            and "coffee" in said.lower(), said)

        allow = {"answer": "allow", "reason": None, "answers": None}
        talk.answers = {"ExitPlanMode": allow, "Bash": allow}
        await talk.agent.set_mode("plan")
        said = await talk.turn("Plan to run exactly `touch planned.txt`. No research, one line. Present the plan with "
                               "your ExitPlanMode tool, and once it is approved run the command with Bash.")
        # The command is asked about again: the chat is back in the mode before the plan.
        row("plan", [question["kind"] for question in talk.questions] == ["plan", "permission"]
            and (repo / "planned.txt").exists(), said)

        talk.seen.clear()
        await talk.agent.send("Count from 1 to 2000, one number per line, without tools.")
        await talk.until(lambda event: isinstance(event, ItemEvent) and event.item["t"] == "reply")
        await asyncio.sleep(2)
        async with asyncio.timeout(10):
            await talk.agent.stop()
        end = await talk.until(lambda event: isinstance(event, TurnEnd))
        said = await talk.turn("Which word did I ask you to remember? One word.")
        print(f"        Stop: {'the turn was stopped' if end.stopped else 'the turn had ended by itself'}", flush=True)
        row("stop and go on", end.stopped and not talk.seen[-1].stopped and "PINEAPPLE" in said, said)

        talk.answers = {"Bash": allow}
        talk.extra = ["[eyeball] A command of the owner finished. Its result is MANGO."]
        said = await talk.turn("Run exactly: touch busy.txt. Then tell me the result of the owner's command, if you "
                               "were given one.")
        row("result into a busy turn", not talk.extra and "MANGO" in said, said)

        talk.seen.clear()
        await talk.agent.send("Run `sleep 300` with run_in_background true, then reply: started.")
        started = await talk.until(lambda event: isinstance(event, TaskEvent) and event.running)
        await talk.until(lambda event: isinstance(event, TurnEnd))
        await talk.agent.stop_task(started.id)
        over = await talk.until(lambda event: isinstance(event, TaskEvent) and not event.running)
        row("background work", over.id == started.id)

    printed = await asyncio.to_thread(subprocess.run, [
        cli, "-p", "--model", model, "--resume", session, "Remember the word PAPAYA too. Reply ok."],
        cwd=repo, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=SECONDS)
    async with Talk(cli, repo, model, resume=session) as talk:
        said = await talk.turn("Which two words did I ask you to remember? One line.")
        row("claude -p --resume and back", printed.returncode == 0 and "PINEAPPLE" in said and "PAPAYA" in said
            and talk.seen[-1].session_id == session, said)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--folder", help="where to make the temporary repo")
    parser.add_argument("--model", default="haiku")
    args = parser.parse_args()
    cli = shutil.which("claude")
    if cli is None:
        print("claude is not installed", file=sys.stderr)
        return 1
    forget_outer_claude()
    with tempfile.TemporaryDirectory(prefix="claude-chat-check-", dir=args.folder) as folder:
        repo = Path(folder) / "repo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        asyncio.run(check(cli, repo, args.model))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
