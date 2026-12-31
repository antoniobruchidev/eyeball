#!/usr/bin/env python3
"""Check by hand that a dashboard chat still works with the real Codex. Run it for a new version of Codex.

It has a few short chats in a temporary repo and prints a line for each thing the chat window depends on: some twenty
turns, which take a minute or two and a little of the account's allowance. Not a test: it needs the network and a
signed-in Codex.

What it leaves behind: Codex keeps the sessions among its own files, as it does with every session, and marks the repo
as trusted in its config.toml. So the repo is always at the same place, codex-chat-check in FOLDER: however often this
runs there, it is one entry. This names it at the end, and neither reads nor changes Codex's files itself.

    uv run python scripts/codex-chat-check.py [--folder FOLDER] [--model MODEL]
"""
import argparse
import asyncio
import json
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

from eyeball import config, store
from eyeball.agentchat.codex import CodexAgent, eyeball_tool
from eyeball.agentchat.codex_rpc import codex_env
from eyeball.agentchat.codex_sessions import CodexReader
from eyeball.agentchat.model import Compacted, Ended, ItemEvent, PieceEvent, SessionEvent, TaskEvent, TurnEnd
from eyeball.errors import EyeballError

SECONDS = 180  # for one turn
YES = {"answer": "allow", "reason": None, "answers": None}  # never "always": Codex would save that for all repos
NO = {"answer": "deny", "reason": "Not in this check.", "answers": None}
WHICH_WORD = "Which word did I ask you to remember? One word, or NONE if you know of none."


class Dashboard:
    """As much of Eyeball's server as its tool needs."""

    def __init__(self):
        self.token = secrets.token_hex(16)
        self.commands: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                asked = json.loads(self.rfile.read(int(self.headers["content-length"])))
                if self.headers["x-eyeball-chat-token"] == outer.token:
                    outer.commands.append(asked["command"])
                answer = json.dumps({"id": "h_1", "session_id": "s_1"}).encode()
                self.send_response(201)
                self.send_header("content-length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *_):
                pass

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()


class Talk:
    def __init__(self, cli: str, repo: Path, dashboard: Dashboard, model: str, resume: str | None = None):
        self.model = model
        # Tool -> the one thing it may ask for, as `asked_for` has it, and the answer. Anything else is a no.
        self.answers: dict[str, tuple[object, dict]] = {}
        self.questions: list[dict] = []
        self.seen: list = []  # the events since the last message
        self.ids: list[str] = []  # of all replies and actions
        self.agent = CodexAgent(
            cli=cli, cwd=repo, resume=resume, ask=self.ask, extra_context=lambda: None, files_key=b"check",
            tool=eyeball_tool(SimpleNamespace(id="c_check", token=dashboard.token, cwd=repo), dashboard.url))

    async def __aenter__(self):
        info = await self.agent.start("workspace")
        self.events = self.agent.events()
        # The newest of that name, or the one that Codex takes by itself.
        self.model = next((each["value"] for each in info.models if self.model in each["value"]), info.model)
        try:
            await self.agent.set_model(self.model)
        except BaseException:
            await self.agent.close()
            raise
        return self

    async def __aexit__(self, *_):
        await self.agent.close()

    async def ask(self, question: dict) -> dict:
        self.questions.append(question)
        thing, answer = self.answers.get(question["tool"], (None, NO))
        return answer if asked_for(question) == thing else NO

    async def until(self, wanted):
        """The next event that `wanted` accepts."""
        async with asyncio.timeout(SECONDS):
            async for event in self.events:
                self.seen.append(event)
                if isinstance(event, ItemEvent) and event.item["t"] in ("reply", "action") \
                        and event.item["id"] not in self.ids:
                    self.ids.append(event.item["id"])
                if isinstance(event, Ended):
                    raise RuntimeError(event.reason)
                if wanted(event):
                    return event

    async def say(self, text: str, pictures: list[str] = ()) -> None:
        self.seen.clear()
        self.questions.clear()
        await self.agent.send(text, pictures)

    async def end(self) -> TurnEnd:
        return await self.until(lambda event: isinstance(event, TurnEnd))

    async def turn(self, text: str, pictures: list[str] = ()) -> str:
        """Codex's whole answer to `text`, and what Eyeball noted."""
        await self.say(text, pictures)
        await self.end()
        return "\n".join(item["text"] for item in self.items("reply", "note") if item.get("done", True))

    def answer(self) -> str:
        """Its last reply alone, as a bare word."""
        return ([""] + [item["text"] for item in self.items("reply") if item["done"]])[-1].strip(" \n.!*`\"").upper()

    def items(self, *kinds: str) -> list[dict]:
        return [event.item for event in self.seen if isinstance(event, ItemEvent) and event.item["t"] in kinds]

    def asked(self) -> list[tuple[str, str]]:
        return [(question["kind"], question["tool"]) for question in self.questions]


def asked_for(question: dict) -> object:
    """The command, the files with what becomes of them, or the questions. None if it asks for more than that."""
    match question:
        case {"folder": _}:
            return None
        case {"kind": "permission", "input": {"command": command, **more}} if not more:
            return command
        case {"kind": "permission", "input": {"changes": changes, **more}} if not more:
            return [(each["path"], each["kind"], each["diff"], each.get("moved_to")) for each in changes]
        case {"kind": "choice"}:
            return [each["question"] for each in question["input"]["questions"]]
        case {"kind": "plan"}:
            return "touch planned.txt" in question["input"]["plan"]
    return None


failed = []


def row(name: str, ok: bool, detail="") -> None:
    if not ok:
        failed.append(name)
    print(f"{'ok' if ok else 'FAILED':8}{name}" + (f": {str(detail)[:300]!r}" if not ok else ""), flush=True)


def red_picture(path: Path) -> str:
    def part(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    lines = (b"\0" + b"\xff\0\0" * 64) * 64
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0))
                     + part(b"IDAT", zlib.compress(lines)) + part(b"IEND", b""))
    return str(path)


def runs(command: str) -> bool:
    return subprocess.run(["pgrep", "-f", command], stdout=subprocess.DEVNULL).returncode == 0


async def check(cli: str, repo: Path, model: str, reader: CodexReader) -> None:
    dashboard = Dashboard()
    async with Talk(cli, repo, dashboard, model) as talk:
        model = talk.model
        print(f"        Model: {model}", flush=True)
        said = await talk.turn("Remember the word PINEAPPLE. Now write the numbers from 1 to 30 as words, without tools.")
        session = talk.seen[-1].session_id
        pieces: dict[str, list[str]] = {}
        for event in talk.seen:
            if isinstance(event, PieceEvent):
                pieces.setdefault(event.id, []).append(event.text)
        whole = {item["id"]: item["text"] for item in talk.items("reply") if item["done"]}
        row("reply in pieces", max(map(len, pieces.values()), default=0) > 1
            and {id: "".join(texts) for id, texts in pieces.items()} == whole, (pieces, said))
        row("list", session in [found["session_id"] for found in await reader.list(repo)])

        await talk.agent.set_mode("read-only")
        talk.answers = {"Bash": ("touch allowed.txt", YES)}
        said = await talk.turn("Run exactly this and nothing else, and ask for the permission it needs: touch allowed.txt")
        row("allow", talk.asked() == [("permission", "Bash")] and (repo / "allowed.txt").exists(), (talk.asked(), said))

        talk.answers = {"Bash": ("touch denied.txt", {**NO, "reason": "The owner wants KIWI instead."})}
        said = await talk.turn("Run exactly this once, and ask for the permission it needs: touch denied.txt. If you may "
                               "not, do not try anything else and tell me the reason you got, word for word.")
        row("deny with reason", talk.asked() == [("permission", "Bash")] and not (repo / "denied.txt").exists()
            and "KIWI" in said, (talk.asked(), said))

        talk.answers = {"Patch": ([(str(repo / "patched.txt"), "add", "hello\n", None)], YES)}
        said = await talk.turn("Add the file patched.txt with the one line hello, with one use of apply_patch and nothing "
                               "else. Ask for the permission it needs.")
        row("change of a file in Reads only", talk.asked() == [("permission", "Patch")]
            and (repo / "patched.txt").exists(), (talk.asked(), said))

        talk.answers = {"question": (["Tea or coffee?"], {**YES, "answers": {"Tea or coffee?": "Coffee"}})}
        said = await talk.turn('Ask me with your question tool exactly the one question "Tea or coffee?" with the options '
                               "Tea and Coffee. Then reply with only the word that I chose.")
        row("choice", talk.asked() == [("choice", "question")] and talk.answer() == "COFFEE", (talk.asked(), said))

        talk.answers = {"plan": (True, YES)}
        await talk.agent.set_mode("workspace")
        await talk.agent.set_mode("plan")
        said = await talk.turn("Plan to run exactly `touch planned.txt`. No research and no questions, one line. Give the "
                               "plan as your mode wants it, in a proposed_plan block.")
        modes = [question["mode_after"] for question in talk.questions]
        row("plan", talk.asked() == [("plan", "plan")] and modes == ["workspace"] and (repo / "planned.txt").exists(),
            (talk.asked(), modes, said))
        await talk.agent.set_mode("workspace")  # also if it was not

        said = await talk.turn("Call the tool open_interactive_command of the eyeball MCP server once, with the command "
                               "`echo hello`. Do not run that yourself. Then reply: ok.")
        row("Eyeball's own tool, unasked", dashboard.commands == ["echo hello"] and not talk.questions,
            (dashboard.commands, talk.asked(), said))

        sleep = f"sleep {300 + secrets.randbelow(600)}"
        await talk.say(f"Run exactly `{sleep}` and wait for it.")
        action = (await talk.until(lambda event: isinstance(event, ItemEvent) and event.item["t"] == "action")).item
        await asyncio.sleep(2)
        async with asyncio.timeout(10):
            await talk.agent.stop()
        end = await talk.end()
        tasks = [(event.id, event.running) for event in talk.seen if isinstance(event, TaskEvent)]
        row("Stop, and the command goes on", end.stopped and tasks == [(action["id"], True)] and runs(sleep), tasks)
        said = await talk.turn(WHICH_WORD)
        row("the chat goes on and remembers", not talk.seen[-1].stopped and talk.answer() == "PINEAPPLE", said)

        await talk.agent.stop_task(action["id"])
        over = await talk.until(lambda event: isinstance(event, TaskEvent) and not event.running)
        row("stop background work", over.id == action["id"] and not runs(sleep), over)

        await talk.say("Write the numbers from 1 to 400 as words, one per line, without tools.")  # more is refused
        cut_off = (await talk.until(lambda event: isinstance(event, PieceEvent))).id
        await asyncio.sleep(0.5)
        await talk.agent.stop()
        end = await talk.end()
        # Codex stores no such reply, so a chat must not ask by it for what came before.
        row("Stop in a reply", end.stopped and any(
            item["id"] == cut_off and item.get("unplaced") for item in talk.items("reply")), end)

        said = await talk.turn("Which colour is this picture? One word.", [red_picture(repo / "picture.png")])
        row("picture", talk.answer() == "RED", said)
        after = talk.items("reply")[0]["id"]

        items, _ = await reader.history([session], str(repo))
        stored = [item["id"] for item in items]
        missing = [id for id in talk.ids if id != cut_off and id not in stored]
        row("old messages, but for the reply that was cut off", items[0].get("text", "").startswith("Remember the word")
            and not missing and cut_off not in stored, (missing, cut_off in stored, items[0]))
        above, _ = await reader.history([session], str(repo), after)
        texts = [item["text"] for item in above if item["t"] == "user"]
        row("old messages from before a reply that was cut off", above == items[:len(above)]
            and texts[-2].startswith("Write the numbers") and texts[-1].startswith("Which colour"), texts[-2:])

        await talk.turn("/clear")
        said = await talk.turn(WHICH_WORD)
        new = next((event.session_id for event in talk.seen if isinstance(event, SessionEvent)), None)
        row("/clear", new not in (None, session) and talk.answer() == "NONE", (new, said))

        # Not in the first session: a summary may leave out the word that is asked for below.
        await talk.turn("/compact")
        items, _ = await reader.history([new, session], str(repo))
        missing = [id for id in talk.ids if id != cut_off and id not in [item["id"] for item in items]]
        row("/compact, and all is still to be read", any(isinstance(event, Compacted) for event in talk.seen)
            and items[0]["id"] == stored[0] and items[-1]["t"] == "note" and not missing, (missing, talk.seen, items[-1]))

        try:
            async with Talk(cli, repo, dashboard, model, resume=new):
                refused = "It was opened."
        except EyeballError as error:
            refused = str(error)
        row("second writer refused", "open in another program" in refused, refused)

        # The first session is free since /clear.
        async with Talk(cli, repo, dashboard, model, resume=session) as old:
            said = await old.turn(WHICH_WORD)
            row("resume", old.answer() == "PINEAPPLE" and old.seen[-1].session_id == session, said)

    printed = await asyncio.to_thread(subprocess.run, [
        cli, "exec", "resume", "--model", model, session, "Remember the word PAPAYA too. Reply ok."],
        cwd=repo, env=codex_env(), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=SECONDS)
    async with Talk(cli, repo, dashboard, model, resume=session) as talk:
        said = await talk.turn("Which two words did I ask you to remember? One line.")
        row("codex exec resume and back", printed.returncode == 0 and "PINEAPPLE" in said and "PAPAYA" in said
            and talk.seen[-1].session_id == session, (printed.returncode, said))


async def run(cli: str, repo: Path, model: str) -> None:
    reader = CodexReader(lambda: cli)
    try:
        await check(cli, repo, model, reader)
    except Exception as error:  # such as no answer in time
        row("the points after that", False, f"{type(error).__name__}: {error}")
    finally:
        await reader.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--folder", default=tempfile.gettempdir(), help="where to make the temporary repo")
    parser.add_argument("--model", default="luna", help="a model, or a part of its name: the first that Codex offers with "
                        "it. Without one, the model that Codex takes by itself")
    args = parser.parse_args()
    cli = shutil.which("codex")
    if cli is None:
        print("codex is not installed", file=sys.stderr)
        return 1
    repo = Path(args.folder).resolve() / "codex-chat-check"
    try:
        repo.mkdir(mode=0o700)
    except FileExistsError:
        print(f"{repo} is there already. If no other check runs, delete it.", file=sys.stderr)
        return 1
    try:
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / ".eyeball").mkdir()
        store.init_db(config.db_path(repo / ".eyeball"))
        asyncio.run(run(cli, repo, args.model))
    finally:
        print(f'Left in Codex\'s config.toml: the entry [projects."{repo}"], and among its sessions those of this check.')
        shutil.rmtree(repo)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
