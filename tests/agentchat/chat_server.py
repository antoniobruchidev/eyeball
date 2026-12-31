"""A server with chats, for tests: how to reach it and what they do with it. Its fixtures are in conftest.py."""

import asyncio
import json
import time
from dataclasses import replace

from fastapi.testclient import TestClient

from eyeball import api

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
HOST = "localhost:7317"
PASSWORD = "correct horse"
SESSION = "11111111-2222-4333-8444-555555555555"
OTHER = "66666666-7777-4888-9999-000000000000"


class Pusher:
    def notify(self, kind):
        pass


def stand_in(app, agents):
    """Claude, but for its program."""
    kinds = app.state.chat_kinds
    kinds["claude"] = replace(kinds["claude"], make=agents)


def open_client(app, **options):
    client = TestClient(app, base_url=f"http://{HOST}", headers=DASHBOARD, follow_redirects=False, **options)
    dial = client.websocket_connect
    client.websocket_connect = lambda url, headers=None: dial(url, headers={"host": HOST, **(headers or {})})
    return client


def write_session(home, cwd, id=SESSION, texts=("hello",), first=0):
    folder = home / "projects" / "".join(c if c.isalnum() else "-" for c in str(cwd))
    folder.mkdir(parents=True, exist_ok=True)
    lines, parent = [], None
    for number, text in enumerate(texts, first):
        role = "assistant" if number % 2 else "user"
        content = [{"type": "text", "text": text}] if number % 2 else text
        entry = {"type": role, "uuid": f"00000000-0000-4000-8000-{number:012}", "parentUuid": parent, "sessionId": id,
                 "cwd": str(cwd), "gitBranch": "main", "message": {"role": role, "id": f"m{number}", "content": content}}
        parent = entry["uuid"]
        lines.append(json.dumps(entry, separators=(",", ":")))
    (folder / f"{id}.jsonl").write_text("\n".join(lines) + "\n")


def new_chat(client, **body):
    answer = client.post("/api/chats", json={"agent": "claude", **body})
    assert answer.status_code == 201, answer.text
    return answer.json()["id"]


def digest(client):
    """What a yes to the trust question names: the list that was shown."""
    return client.post("/api/chats", json={"agent": "claude"}).json()["starts"]["digest"]


def on_loop(client, function, *args):
    """Runs an async function where the server runs."""
    return client.portal.call(function, *args)


def ask(client, agent, **changes):
    """Claude asks; returns once the question is open. The future holds the answer."""
    question = {"id": "q1", "kind": "permission", "tool": "Bash", "title": "Claude wants to run a command",
                "input": {"command": "npm test"}, "why": None, "always": None, "state": "open", "answer": None}
    future = client.portal.start_task_soon(agent.ask, {**question, **changes})
    wait_for(lambda: agent.chat.state()["status"] == "asking")
    return future


def wait_for(true, seconds=5):
    deadline = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.01)
