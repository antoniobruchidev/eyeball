"""The server of `chats-check.mts`: `eyeball serve`, with the fake agent of the tests in Claude's place.

Only for that trial, which starts it in a throwaway repo and home. A loopback bind has no remote access, so this
turns it on, and a request whose Host is 127.0.0.1 counts as one from another device (`localhost`: this computer).
It ends when its stdin closes, so that it never outlives the trial.
"""

import asyncio
import os
import signal
import sys
import threading
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SOURCE / "src"), str(SOURCE / "tests")]

from agentchat.fake_agent import FakeAgent, FakeAgents  # noqa: E402
from agentchat.chat_server import stand_in, write_session  # noqa: E402

from eyeball import api, cli, push, termlock  # noqa: E402
from eyeball.agentchat.model import Ended, ItemEvent, PieceEvent, TurnEnd, TurnStart  # noqa: E402
from eyeball.agentchat.trust import Trust  # noqa: E402

REMOTE = "192.0.2.7"  # an address for documentation, nobody's
LONG_SESSION = "11111111-2222-4333-8444-555555555555"
LONG_MESSAGES = 500


def question(id: str, command: str) -> dict:
    return {"id": id, "kind": "permission", "tool": "Bash", "title": "Claude wants to run a command",
            "input": {"command": command}, "why": None, "always": None, "mode_after": None,
            "state": "open", "answer": None}


class Scripted(FakeAgent):
    """Does what the message says: `say ...`, `ask`, `two`, `long`, `die`."""

    turns = 0

    def __init__(self, chat, ask):
        super().__init__(chat, ask)
        self.work: set[asyncio.Task] = set()

    async def send(self, text, pictures=()):
        await super().send(text, pictures)
        task = asyncio.create_task(self._turn(text))
        self.work.add(task)
        task.add_done_callback(self.work.discard)

    async def stop(self):
        await super().stop()
        for task in self.work:
            task.cancel()
        self._events.put_nowait(TurnEnd(None, True))

    async def _reply(self, text: str) -> None:
        Scripted.turns += 1
        id = f"reply-{os.getpid()}-{Scripted.turns}"
        self._events.put_nowait(ItemEvent({"id": id, "t": "reply", "text": "", "done": False}))
        for word in text.split(" "):
            await asyncio.sleep(0.02)
            self._events.put_nowait(PieceEvent(id, word + " "))
        self._events.put_nowait(ItemEvent({"id": id, "t": "reply", "text": text + " ", "done": True}))

    async def _turn(self, text: str) -> None:
        self._events.put_nowait(TurnStart())
        word, _, rest = text.partition(" ")
        if word == "die":
            self.running = False
            self._events.put_nowait(Ended("The program stopped by itself."))
            return
        if word == "long":
            await self._reply("Still at it")
            await asyncio.Event().wait()
        if word == "ask":
            answer = await self.ask(question(f"q-{rest}", f"echo secret-{rest}"))
            await self._reply(f"The answer for {rest} was {answer['answer']} {answer['reason'] or ''}".strip())
        elif word == "two":
            async def one(name: str) -> None:
                answer = await self.ask(question(f"q-{name}", f"echo secret-{name}"))
                await self._reply(f"The answer for {name} was {answer['answer']}")

            await asyncio.gather(one(f"{rest}-a"), one(f"{rest}-b"))
        else:
            await self._reply(f"You said {rest or word}")
        self._events.put_nowait(TurnEnd(None, False))


class Agents(FakeAgents):
    def __call__(self, chat, ask):
        agent = Scripted(chat, ask)
        self.made.append(agent)
        return agent


class FromElsewhere:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        host = dict(scope.get("headers") or ()).get(b"host", b"")
        if scope["type"] in ("http", "websocket") and host.startswith(b"127.0.0.1:"):
            scope = {**scope, "client": (REMOTE, 40000)}
        await self.app(scope, receive, send)


def main() -> int:
    port, preview_port, buzzes = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    repo = Path.cwd()

    def notify(self, kind):
        with buzzes.open("a") as out:
            out.write(f"{kind}\n")

    push.Pusher.notify = notify
    machine_for = cli._machine_for
    cli._machine_for = lambda host, eyeball_dir: machine_for("192.0.2.1", eyeball_dir)

    create_app = api.create_app

    def with_the_fake(*args, **kwargs):
        app = create_app(*args, **kwargs)
        stand_in(app, Agents())
        kinds = app.state.chat_kinds
        del kinds["codex"]  # so that no real one is looked for

        def viewers():
            return {state["id"]: len(app.state.chats.get(state["id"])._viewers) for state in app.state.chats.list()}

        app.add_api_route("/trial/viewers", viewers)
        app.router.routes.insert(0, app.router.routes.pop())  # before the dashboard's files, which take every path
        app.add_middleware(FromElsewhere)
        return app

    api.create_app = with_the_fake
    Trust(termlock.config_dir() / "trusted_repos.json").add(repo)
    home = Path(os.environ["CLAUDE_CONFIG_DIR"])
    if not (home / "projects").exists():
        write_session(home, repo.resolve(), id=LONG_SESSION,
                      texts=[f"message {number}" for number in range(LONG_MESSAGES)])

    def until_the_trial_is_gone():
        sys.stdin.read()
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=until_the_trial_is_gone, daemon=True).start()
    return cli.main(["serve", "--terminal", "--no-window", "--host", "127.0.0.1",
                     "--port", port, "--preview-port", preview_port])


if __name__ == "__main__":
    sys.exit(main())
