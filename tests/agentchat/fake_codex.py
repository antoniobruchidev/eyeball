"""A stand-in for the program `codex`: it notes what it receives, and answers and sends what the test puts in.

    codex = FakeCodex(tmp_path)
    codex.on("thread/start", {"result": {...}}, {"send": note("thread/started", ...)})
    CodexServer(codex.cli, ...)
    codex.then("thread/start", {"result": {...}})  # from its second call on
    codex.play({"send": note("turn/completed", ...)})  # at any time

What it can be told to do, one key each:

    {"result": {...}}, {"error": {...}}   answers the call that this is for; with "to": the last call of that method
    {"pages": {"th-1": {...}, "th-1 c2": {...}}}
                                          answers a call for a list: by the thread and the cursor it names, "" for none
    {"send": {...}}                       a line of its own: a notification, a request
    {"raw": "..."}                        a line that is no JSON
    {"big": 5_000_000}                    a notification "big" with a text that long
    {"write": "..."}                      some text without the end of its line
    {"child": "path", "apart": bool}      starts a program that holds stdout, and writes its number there; `apart`: in a
                                          group of its own
    {"close_stdout": True}
    {"close_stdin": True}                 and runs on, with `ignores_end`; as a rule, not by play()
    {"exit": 3}

A call without a rule gets an error. One with an empty rule gets no answer. What comes in answer to a request of its own
has the rule "answer".
"""

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

USER_AGENT = "eyeball/{} (Ubuntu 26.4.0; x86_64) xterm-256color (eyeball; 0)"


def note(method: str, **params) -> dict:
    return {"method": method, "params": params}


def request(id, method: str, **params) -> dict:
    return {"id": id, "method": method, "params": params}


# What a Codex 0.180.0 answers and tells.

WRITE = {"type": "workspaceWrite", "writableRoots": [], "networkAccess": False, "excludeTmpdirEnvVar": False,
         "excludeSlashTmp": False}
READ = {"type": "readOnly", "networkAccess": False}
MODELS = [{"model": "big", "displayName": "Big", "hidden": False, "isDefault": True,
           "supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "high"}]},
          {"model": "secret", "displayName": "Secret", "hidden": True, "isDefault": False}]
SMALL = {"model": "small", "displayName": "Small", "hidden": False, "isDefault": False,
         "supportedReasoningEfforts": [{"reasoningEffort": "low"}]}
HELLO = {"name": "hello", "description": "Say hello", "path": "/repo/.agents/skills/hello/SKILL.md", "enabled": True}


HERE: list[str] = []  # the chat's folder, in the test that runs


def thread(id="th-1", **over):
    return {"result": {"thread": {"id": id}, "model": "big", "reasoningEffort": None, "approvalPolicy": "on-request",
                       "approvalsReviewer": "user", "sandbox": WRITE, "runtimeWorkspaceRoots": list(HERE), **over}}


USER = {"type": "user", "file": "/home/someone/.codex/config.toml", "profile": None}
PROJECT = {"type": "project", "dotCodexFolder": "/repo/.codex"}


def config(origins=(), **settings):
    """`origins`: the layer of each value that is set, by the value's path."""
    origins = {path: {"name": layer, "version": "1"} for path, layer in dict(origins).items()}
    return {"result": {"config": settings, "origins": origins, "layers": None}}


def writing(network=None, roots=None, exclude_tmp=None, exclude_tmpdir=None):
    """A configuration as Codex tells it. Each value comes with its layer: that of each folder, for the folders."""
    settings, origins = {"writable_roots": [], "network_access": False, "exclude_tmpdir_env_var": False,
                         "exclude_slash_tmp": False}, {}
    if network:
        settings["network_access"], origins["sandbox_workspace_write.network_access"] = network
    for place, (root, layer) in enumerate(roots or []):
        settings["writable_roots"].append(root)
        origins[f"sandbox_workspace_write.writable_roots.{place}"] = layer
    if exclude_tmp:
        settings["exclude_slash_tmp"], origins["sandbox_workspace_write.exclude_slash_tmp"] = exclude_tmp
    if exclude_tmpdir:
        name = "exclude_tmpdir_env_var"
        settings[name], origins[f"sandbox_workspace_write.{name}"] = exclude_tmpdir
    return config({path: layer for path, layer in origins.items() if layer}, sandbox_workspace_write=settings)


def turn(status="inProgress", id="tu-1", error=None):
    return {"id": id, "items": [], "status": status, "error": error}


def begins(id="tu-1", thread="th-1"):
    return {"send": note("turn/started", threadId=thread, turn=turn(id=id))}


def ends(status="completed", id="tu-1", error=None, thread="th-1"):
    return {"send": note("turn/completed", threadId=thread, turn=turn(status, id, error))}


def item(method, item, thread="th-1", turn="tu-1"):
    return {"send": note(f"item/{method}", threadId=thread, turnId=turn, item=item)}


def message(text, id="msg-1"):
    return {"type": "agentMessage", "id": id, "text": text, "questions": None}


def command(status="inProgress", id="exec-1", process="42", output=None, code=None):
    return {"type": "commandExecution", "id": id, "command": "/bin/bash -lc 'sleep 300'", "cwd": "/repo",
            "processId": process, "status": status, "aggregatedOutput": output, "exitCode": code}


def failure(message, info=None):
    return {"message": message, "codexErrorInfo": info, "additionalDetails": None, "misalignment": None}


def with_a_session(codex: "FakeCodex", folder: Path) -> "FakeCodex":
    """It has the answers for a chat in that folder."""
    HERE[:] = [str(folder)]
    codex.on("config/read", config())
    codex.on("model/list", {"result": {"data": MODELS, "nextCursor": None}})
    codex.on("skills/list", {"result": {"data": [{"cwd": "/repo", "errors": [], "skills": [HELLO]}]}})
    codex.on("thread/start", thread())
    codex.on("thread/resume", thread())
    codex.on("thread/unsubscribe", {"result": {"status": "unsubscribed"}})
    codex.on("thread/settings/update", {"result": {}})
    codex.on("turn/start", {"result": {"turn": turn()}}, begins())
    codex.on("turn/steer", {"result": {"turnId": "tu-1"}})
    codex.on("turn/interrupt", {"result": {}}, ends("interrupted"))
    codex.on("thread/backgroundTerminals/terminate", {"result": {"terminated": True}})
    return codex


class FakeCodex:
    """The test's side."""

    def __init__(self, folder: Path, version: str = "0.180.0", ignores_end: bool = False):
        self._folder = folder
        self._rules = {}
        self._played = folder / "played"
        self._played.touch()
        self._setup = {"ignores_end": ignores_end}
        self.cli = str(folder / "codex")
        Path(self.cli).write_text(f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(Path(__file__).parent)!r})\n"
                                  f"import fake_codex\nfake_codex.main({str(folder)!r})\n")
        os.chmod(self.cli, 0o755)
        self.on("initialize", {"result": {"userAgent": USER_AGENT.format(version), "codexHome": "/home/someone/.codex",
                                          "platformFamily": "unix", "platformOs": "linux"}})

    def on(self, method: str, *actions: dict) -> None:
        """What it does whenever this comes. To be said before it is started."""
        self._rules[method] = [actions]
        self._save()

    def then(self, method: str, *actions: dict) -> None:
        """What it does the next time, after what was said so far."""
        self._rules[method].append(actions)
        self._save()

    def _save(self) -> None:
        (self._folder / "setup").write_text(json.dumps({**self._setup, "rules": self._rules}))

    def play(self, *actions: dict) -> None:
        with self._played.open("a") as file:
            file.writelines(json.dumps(action) + "\n" for action in actions)

    @property
    def received(self) -> list[dict]:
        """The whole lines so far."""
        path = self._folder / "received"
        return [json.loads(line) for line in path.read_text().splitlines(True) if line.endswith("\n")] if path.exists() else []

    @property
    def started(self) -> dict:
        """Its `pid`, `args`, `cwd` and `env`."""
        return json.loads((self._folder / "started").read_text())

    @property
    def starts(self) -> list[dict]:
        """`started`, of each time it was."""
        path = self._folder / "starts"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    async def gets(self, method: str | None = None, id=None, times: int = 1) -> dict:
        """Waits for a line with that method, or for the answer to its request with that id. The last of so many."""
        async with asyncio.timeout(5):
            while True:
                found = [message for message in self.received
                         if message.get("method") == method and (method or message.get("id") == id)]
                if len(found) >= times:
                    return found[times - 1]
                await asyncio.sleep(0.01)


class _Program:
    def __init__(self, folder: Path):
        self._folder = folder
        self._setup = json.loads((folder / "setup").read_text())
        self._ids = {}
        self._times = {}  # how often each rule was used
        self._lock = threading.RLock()

    def run(self) -> None:
        started = json.dumps({"pid": os.getpid(), "args": sys.argv[1:], "cwd": os.getcwd(), "env": dict(os.environ)})
        self._write_whole("started", started)
        with (self._folder / "starts").open("a") as starts:
            starts.write(started + "\n")
        threading.Thread(target=self._play, daemon=True).start()
        with (self._folder / "received").open("a", buffering=1) as received:
            for line in sys.stdin:
                message = json.loads(line)
                if "method" in message:
                    self._ids[message["method"]] = message.get("id")
                received.write(line)
                self._obey(message)
        while self._setup["ignores_end"]:
            time.sleep(1)

    def _obey(self, message: dict) -> None:
        method = message.get("method", "answer")
        rules = self._setup["rules"].get(method)
        self._times[method] = times = self._times.get(method, 0) + 1
        actions = rules[min(times, len(rules)) - 1] if rules else None
        if actions is None and method != "answer" and "id" in message:
            actions = [{"error": {"code": -32600, "message": f"no rule for {method}"}}]
        with self._lock:
            for action in actions or []:
                self._do(action, message.get("id"), message.get("params") or {})

    def _play(self) -> None:
        with (self._folder / "played").open() as file:
            rest = ""
            while True:
                rest += file.readline()
                if rest.endswith("\n"):
                    with self._lock:
                        self._do(json.loads(rest), None)
                    rest = ""
                else:
                    time.sleep(0.01)

    def _do(self, action: dict, id, params: dict | None = None) -> None:
        match action:
            case {"result": _} | {"error": _}:
                if "to" in action:
                    id = self._ids[action.pop("to")]
                self._write(json.dumps({"id": id, **action}) + "\n")
            case {"pages": pages}:
                page = f"{params.get('threadId', '')} {params.get('cursor', '')}".strip()
                answer = {"result": pages[page]} if page in pages else {
                    "error": {"code": -32600, "message": f"no page {page}"}}
                self._write(json.dumps({"id": id, **answer}) + "\n")
            case {"send": message}:
                self._write(json.dumps(message) + "\n")
            case {"raw": text}:
                self._write(text + "\n")
            case {"big": length}:
                self._write(json.dumps(note("big", text="x" * length)) + "\n")
            case {"write": text}:
                self._write(text)
            case {"child": path}:
                child = subprocess.Popen(["sleep", "60"], stdin=subprocess.DEVNULL,
                                         start_new_session=action.get("apart", False))
                self._write_whole(path, str(child.pid))
            case {"close_stdout": True}:
                os.close(1)
            case {"close_stdin": True}:
                os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
            case {"exit": code}:
                os._exit(code)
            case _:
                raise ValueError(action)

    def _write(self, text: str) -> None:
        sys.stdout.write(text)
        sys.stdout.flush()

    def _write_whole(self, path: str, text: str) -> None:
        path = self._folder / path
        new = path.with_name(f"{path.name}.new")
        new.write_text(text)
        new.replace(path)


def main(folder: str) -> None:
    _Program(Path(folder)).run()
