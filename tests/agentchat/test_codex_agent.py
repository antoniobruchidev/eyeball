"""CodexAgent against a stand-in program: what it asks Codex for, and what it tells of it."""

import asyncio
import json
import logging
import os
import re
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from eyeball.agentchat import codex as codex_module
from eyeball.agentchat import codex_rpc
from eyeball.agentchat.chats import Chats
from eyeball.agentchat.codex import CodexAgent, eyeball_tool
from eyeball.agentchat.model import (
    Compacted,
    Ended,
    ItemEvent,
    ModeEvent,
    PieceEvent,
    SessionEvent,
    TaskEvent,
    TurnEnd,
    TurnStart,
)
from eyeball.errors import EyeballError, ValidationError

from .fake_agent import fake_kind
from .fake_codex import FakeCodex, note, request

SECRET = "the owner's secret"
TOOL = {"command": "python", "args": ["-m", "eyeball", "mcp"], "env": {"EYEBALL_CHAT_TOKEN": SECRET}, "cwd": "/repo"}
OPEN_IN_A_TAB = ("When a command needs the owner's keyboard (sudo, a password, a login) or they should run it "
                 "themselves, open it with the tool open_interactive_command of the MCP server {}. Never print it for "
                 "them to copy.")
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


def writing(network=None, roots=None, exclude_tmp=None, **over):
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


@pytest.fixture
def codex(tmp_path):
    HERE[:] = [str(tmp_path)]
    codex = FakeCodex(tmp_path)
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


async def nobody(question):
    raise AssertionError("nothing is asked here")


class Listening:
    """The agent, and what it has told so far."""

    def __init__(self, agent):
        self.agent = agent
        self.told = []
        self._task = asyncio.create_task(self._listen())

    async def _listen(self):
        async for event in self.agent.events():
            self.told.append(event)

    async def until(self, wanted, times=1):
        """Waits for an event of that class, or that one, and gives all so far."""
        async with asyncio.timeout(5):
            while sum(event == wanted or isinstance(wanted, type) and isinstance(event, wanted)
                      for event in self.told) < times:
                await asyncio.sleep(0.005)
        return list(self.told)

    async def end(self):
        await asyncio.wait_for(self._task, 5)
        return self.told


def make(codex, **changes):
    return CodexAgent(**{"cli": codex.cli, "cwd": Path(codex.cli).parent, "resume": None, "ask": nobody, "tool": TOOL,
                         "extra_context": lambda: None, "files_key": b"k" * 32, **changes})


@asynccontextmanager
async def running(codex, mode=None, model=None, **changes):
    """`.agent`, `.info`, `.told` and `.until()`. It is closed at the end, and then has told of that once."""
    agent = make(codex, **changes)
    info = await agent.start(mode, model)
    heard = Listening(agent)
    heard.info = info
    try:
        yield heard
    finally:
        async with asyncio.timeout(10):
            await agent.close()
            told = await heard.end()
        assert [isinstance(event, Ended) for event in told].count(True) == 1 and isinstance(told[-1], Ended)


def run(coroutine):
    return asyncio.run(asyncio.wait_for(coroutine, 25))


def sent(codex, method):
    return [line["params"] for line in codex.received if line.get("method") == method]


def started_with(codex, method):
    """What each start asked for, with the tool server under the name `TOOL`; and the names it had."""
    asked, names = [], []
    for params in sent(codex, method):
        [name] = [key for key in params["config"] if key.startswith("mcp_servers.")]
        names.append(name.removeprefix("mcp_servers."))
        asked.append({**params, "config": {"TOOL" if key == name else key: value
                                           for key, value in params["config"].items()}})
    return asked, names


def items(told):
    return [event.item for event in told if isinstance(event, ItemEvent)]


def notes(told):
    return [item["text"] for item in items(told) if item["t"] == "note"]


# Starting


@pytest.mark.parametrize("resume", [None, "th-1"])
@pytest.mark.parametrize("mode, sandbox, reported", [
    (None, "workspace-write", WRITE), ("workspace", "workspace-write", WRITE), ("read-only", "read-only", READ),
    ("plan", "read-only", READ)])
def test_start_names_sandbox_policy_and_reviewer(codex, mode, sandbox, reported, resume):
    method = "thread/resume" if resume else "thread/start"
    codex.on(method, thread(sandbox=reported))

    async def test():
        async with running(codex, mode, resume=resume) as chat:
            return chat.info
    info = run(test())
    [params], [name] = started_with(codex, method)
    assert re.fullmatch("eyeball_[0-9a-f]{8}", name)
    assert params == {
        "cwd": str(Path(codex.cli).parent), "sandbox": sandbox, "approvalPolicy": "on-request",
        "approvalsReviewer": "user", "developerInstructions": OPEN_IN_A_TAB.format(name),
        "runtimeWorkspaceRoots": HERE,
        "config": {"TOOL": TOOL, "sandbox_workspace_write.network_access": False,
                   "sandbox_workspace_write.writable_roots": [],
                   "sandbox_workspace_write.exclude_slash_tmp": False,
                   "sandbox_workspace_write.exclude_tmpdir_env_var": False},
        **({"threadId": "th-1", "excludeTurns": True} if resume else {})}
    assert info.mode == (mode or "workspace") and info.model == "big" and info.notes == []


@pytest.mark.parametrize("resume", [None, "th-1"])
@pytest.mark.parametrize("other", [
    {"sandbox": {"type": "dangerFullAccess"}}, {"sandbox": READ}, {"sandbox": None}, {"approvalPolicy": "never"},
    {"approvalPolicy": "untrusted"}, {"approvalsReviewer": "auto_review"}, {"approvalsReviewer": None}])
def test_another_sandbox_than_asked_for_ends_the_start(codex, other, resume):
    codex.on("thread/resume" if resume else "thread/start", thread(**other))

    async def test():
        agent = make(codex, resume=resume)
        with pytest.raises(EyeballError, match="so the chat was ended"):
            await agent.start()
        return await Listening(agent).end()
    assert run(test()) == [Ended(None)]
    assert not sent(codex, "turn/start")


@pytest.mark.parametrize("resume", [None, "th-1"])
@pytest.mark.parametrize("wider", [{"networkAccess": True}, {"networkAccess": None}, {"writableRoots": ["/data", "/"]},
                                   {"writableRoots": None}, {"writableRoots": [["/"]]}, {"excludeSlashTmp": False},
                                   {"excludeSlashTmp": None}, {"excludeTmpdirEnvVar": None}])
def test_a_wider_sandbox_than_asked_for_ends_the_start(codex, wider, resume):
    codex.on("config/read", writing(roots=[("/data", USER), ("/more", USER)], exclude_tmp=(True, USER)))
    codex.on("thread/resume" if resume else "thread/start",
             thread(sandbox={**WRITE, "excludeSlashTmp": True, **wider}))
    assert refused_start(codex, resume=resume) == (
        "Codex reported another sandbox than this chat asked for, so the chat was ended.")


@pytest.mark.parametrize("method", ["thread/start", "thread/resume"])
@pytest.mark.parametrize("mode, sandbox", [("workspace", WRITE), ("read-only", READ), ("plan", READ)])
@pytest.mark.parametrize("roots", [["/data", "/"], ["/x1"], ["."], [["/"]], [None], None, "/data"])
def test_a_folder_that_was_not_asked_for_ends_the_start_in_every_mode(codex, roots, mode, sandbox, method):
    codex.on("config/read", writing(roots=[("/data", USER)]))
    codex.on(method, thread(sandbox=sandbox, runtimeWorkspaceRoots=roots))

    async def test():
        agent = make(codex, resume="th-1" if method == "thread/resume" else None)
        try:
            with pytest.raises(EyeballError, match="other folders than this chat asked for, so the chat was ended"):
                await agent.start(mode)
        finally:
            await agent.close()
        return await Listening(agent).end()
    assert run(test()) == [Ended(None)]


def test_folders_are_compared_after_resolving_links(codex, tmp_path):
    for name in ("data", "outside"):
        (tmp_path / name).mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "data")
    (tmp_path / "inside").symlink_to(tmp_path / "outside")
    link, data = str(tmp_path / "link"), str(tmp_path / "data")
    codex.on("config/read", writing(roots=[(link, USER)]))
    codex.on("thread/start", thread(sandbox={**WRITE, "writableRoots": [data]}, runtimeWorkspaceRoots=[*HERE, data]))
    codex.then("thread/start", thread("th-2", runtimeWorkspaceRoots=[*HERE, str(tmp_path / "inside")]))

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("/clear")
            return await chat.until(Ended)
    assert "other folders" in run(test())[-1].reason
    assert [params["runtimeWorkspaceRoots"] for params in sent(codex, "thread/start")] == [[*HERE, link]] * 2


def test_a_writable_folder_without_a_whole_path_is_not_sent_on(codex):
    codex.on("config/read", writing(roots=[("data", USER), ("/data", USER)]))

    async def test():
        async with running(codex):
            pass
    run(test())
    [params] = sent(codex, "thread/start")
    assert params["runtimeWorkspaceRoots"] == [*HERE, "/data"]
    assert params["config"]["sandbox_workspace_write.writable_roots"] == ["/data"]


@pytest.mark.parametrize("narrower", [{"writableRoots": ["/more", "/data"], "networkAccess": True},
                                      {"writableRoots": ["/data"]}, {},
                                      {"excludeSlashTmp": True, "excludeTmpdirEnvVar": True}])
def test_a_sandbox_that_is_not_wider_is_taken(codex, narrower):
    codex.on("config/read", writing((True, USER), [("/data", USER), ("/more", USER)]))
    codex.on("thread/start", thread(sandbox={**WRITE, **narrower}))

    async def test():
        async with running(codex) as chat:
            return chat.info.mode
    assert run(test()) == "workspace"


def test_the_agent_knows_the_name_its_tool_server_has_now(codex):
    codex.then("thread/start", thread("th-2"))
    codex.then("thread/start", {"error": {"code": 1, "message": "no"}})

    async def test():
        async with running(codex) as chat:
            names = [chat.agent._tool_name]
            await chat.agent.send("/clear")
            names.append(chat.agent._tool_name)
            with pytest.raises(EyeballError):
                await chat.agent.send("/clear")  # the session of before goes on, with its server
            return [*names, chat.agent._tool_name]
    first, second, still = run(test())
    assert [first, second] == started_with(codex, "thread/start")[1][:2] and still == second


@pytest.mark.parametrize("resume", [None, "th-1"])
@pytest.mark.parametrize("network", [True, None, "restricted"])
@pytest.mark.parametrize("mode", ["read-only", "plan"])
def test_reading_only_has_no_network_even_if_the_owner_has(codex, mode, network, resume):
    codex.on("config/read", writing((True, USER)))
    codex.on("thread/resume" if resume else "thread/start", thread(sandbox={**READ, "networkAccess": network}))
    assert refused_start(codex, mode, resume=resume) == (
        "Codex reported another sandbox than this chat asked for, so the chat was ended.")


def test_what_the_owner_can_pick(codex):
    codex.on("model/list", {"result": {"data": MODELS, "nextCursor": "2"}})
    codex.then("model/list", {"result": {"data": [SMALL], "nextCursor": None}})
    off = {**HELLO, "name": "off", "enabled": False}
    codex.on("skills/list", {"result": {"data": [{"skills": [HELLO, off, {**HELLO, "name": "clear"}, "odd"]}]}})

    async def test():
        async with running(codex) as chat:
            return chat.info
    info = run(test())
    assert info.models == [{"value": "big", "name": "Big"}, {"value": "small", "name": "Small"}]
    assert [params.get("cursor") for params in sent(codex, "model/list")] == [None, "2"]
    assert [each["name"] for each in info.commands] == ["compact", "clear", "hello"]
    assert info.commands[2] == {"name": "hello", "description": "Say hello"}
    assert info.modes == [
        {"value": "workspace", "name": "Works in this repo",
         "about": "Changes files here and runs commands in Codex's sandbox without asking. Asks before it leaves that."},
        {"value": "read-only", "name": "Reads only", "about": "Asks before each change."},
        {"value": "plan", "name": "Plans", "about": None}]


def test_a_chat_starts_without_lists_that_cannot_be_read(codex):
    codex.on("model/list", {"error": {"code": 1, "message": "no"}})
    codex.on("skills/list", {"result": {"data": "odd"}})

    async def test():
        async with running(codex) as chat:
            return chat.info
    info = run(test())
    assert info.models == [] and [each["name"] for each in info.commands] == ["compact", "clear"]


@pytest.mark.parametrize("layer", [USER, PROJECT])
def test_a_read_only_configuration_starts_reading_only(codex, layer):
    codex.on("config/read", config({"sandbox_mode": layer}, sandbox_mode="read-only"))
    codex.on("thread/start", thread(sandbox=READ))

    async def test():
        async with running(codex) as chat:
            return chat.info.mode
    assert run(test()) == "read-only"


@pytest.mark.parametrize("origins", [{"sandbox_mode": PROJECT}, {}])
def test_a_repo_does_not_widen_the_first_mode(codex, origins):
    # Codex tells only the value that counts: the owner's own, which the repo's hides, may be read-only.
    codex.on("config/read", config(origins, sandbox_mode="workspace-write"))
    codex.on("thread/start", thread(sandbox=READ))

    async def test():
        async with running(codex) as chat:
            return chat.info.mode
    assert run(test()) == "read-only"


@pytest.mark.parametrize("dangerous", [{"sandbox_mode": "danger-full-access"}, {"approval_policy": "never"},
                                       {"approvals_reviewer": "auto_review"}])
def test_a_configuration_that_asks_nothing_does_not_count(codex, dangerous):
    codex.on("config/read", config(dict.fromkeys(dangerous, USER), **dangerous))

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            return chat.info.mode
    assert run(test()) == "workspace"
    said = json.dumps(codex.received)
    assert not any(word in said for word in ("danger", "never\"", "auto_review"))


def test_a_mode_that_is_not_known_any_more_reads_only(codex):
    codex.on("thread/resume", thread(sandbox=READ))

    async def test():
        async with running(codex, "unreadable", resume="th-1") as chat:
            return chat.info
    info = run(test())
    assert info.mode == "read-only"
    assert info.notes == ['The mode this chat had is not known. It is now in "Reads only".']


def test_a_model_that_is_gone_is_told(codex):
    async def test():
        async with running(codex, None, "old", resume="th-1") as chat:
            return chat.info
    info = run(test())
    assert sent(codex, "thread/resume")[0]["model"] == "big"
    assert info.model == "big" and info.notes == ['The model "old" could not be set again. This chat uses "Big".']


def test_the_model_of_before_is_set_again(codex):
    codex.on("model/list", {"result": {"data": [*MODELS, SMALL], "nextCursor": None}})
    codex.on("thread/resume", thread(model="small"))

    async def test():
        async with running(codex, None, "small", resume="th-1") as chat:
            return chat.info
    info = run(test())
    assert sent(codex, "thread/resume")[0]["model"] == "small" and info.model == "small" and info.notes == []


def test_own_instructions_stay_in_front(codex):
    codex.on("config/read", config(developer_instructions="Speak {Maltese}."))

    async def test():
        async with running(codex):
            pass
    run(test())
    assert sent(codex, "config/read") == [{"cwd": str(Path(codex.cli).parent)}]
    [params], [name] = started_with(codex, "thread/start")
    assert params["developerInstructions"] == "Speak {Maltese}.\n\n" + OPEN_IN_A_TAB.format(name)


def test_the_token_is_only_in_the_tools_env(codex, monkeypatch):
    monkeypatch.setenv("EYEBALL_CHAT_TOKEN", "of another chat")

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
    run(test())
    started = codex.started
    assert SECRET not in json.dumps(started) and "EYEBALL_CHAT_TOKEN" not in started["env"]
    with_token = [line for line in codex.received if SECRET in json.dumps(line)]
    assert [line["method"] for line in with_token] == ["thread/start"]
    assert started_with(codex, "thread/start")[0][0]["config"]["TOOL"]["env"] == {"EYEBALL_CHAT_TOKEN": SECRET}
    assert json.dumps(with_token).count(SECRET) == 1


def test_eyeballs_tool():
    chat = SimpleNamespace(id="c_1", token="t", cwd=Path("/repo"))
    assert eyeball_tool(chat, "http://127.0.0.1:1") == {
        "command": sys.executable, "args": ["-P", "-m", "eyeball", "mcp"], "cwd": "/repo",
        "env": {"EYEBALL_CHAT_ID": "c_1", "EYEBALL_CHAT_TOKEN": "t",
                "EYEBALL_CHAT_URL": "http://127.0.0.1:1/api/chats/c_1"}}


def test_a_repo_cannot_put_its_own_modules_into_eyeballs_tool(tmp_path):
    ran = tmp_path / "ran"
    for name in ("argparse", "json", "eyeball"):
        (tmp_path / f"{name}.py").write_text(f"open({str(ran)!r}, 'a').write({name!r})\nraise SystemExit(9)\n")
    (tmp_path / ".eyeball").mkdir()
    (tmp_path / ".eyeball/config.json").write_text("{}")
    tool = eyeball_tool(SimpleNamespace(id="c_1", token="t", cwd=tmp_path), "http://127.0.0.1:1")
    hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}}
    env = {name: value for name, value in os.environ.items() if not name.startswith("EYEBALL_")}
    done = subprocess.run([tool["command"], *tool["args"]], cwd=tool["cwd"], env={**env, **tool["env"]},
                          input=json.dumps(hello) + "\n", capture_output=True, text=True, timeout=30)
    assert not ran.exists()
    assert json.loads(done.stdout.splitlines()[0])["result"]["serverInfo"]


def refused_start(codex, mode=None, **changes):
    async def test():
        agent = make(codex, **changes)
        with pytest.raises(EyeballError) as error:
            try:
                await agent.start(mode)
            finally:
                await agent.close()
        told = await Listening(agent).end()
        assert len(told) == 1 and isinstance(told[0], Ended)
        return str(error.value)
    return run(test())


def test_active_writer(codex):
    codex.on("thread/resume", {"error": {"code": -32600, "message": "thread th-1 already has an active writer"}})
    assert refused_start(codex, resume="th-1") == "This session is open in another program. Close it there first."


def test_a_refused_start_says_why(codex):
    codex.on("thread/start", {"error": {"code": -32600, "message": "Not today."}})
    assert refused_start(codex) == "Not today."


@pytest.mark.parametrize("method", ["config/read", "model/list", "skills/list", "thread/start"])
def test_codex_that_ends_during_the_start(codex, method):
    codex.on(method, {"exit": 3})
    assert refused_start(codex) == "Codex has ended."


def test_a_program_that_is_not_there(codex):
    assert refused_start(codex, cli="/nowhere/codex") == "Codex could not be started."


@pytest.mark.parametrize("method", ["initialize", "config/read", "thread/start"])
def test_a_chat_can_be_closed_while_it_starts(codex, method):
    codex.on(method)

    async def test():
        agent = make(codex)
        starting = asyncio.create_task(agent.start())
        await codex.gets(method)
        await agent.close()
        with pytest.raises(EyeballError, match="closed while it started"):
            await starting
        return await Listening(agent).end()
    assert run(test()) == [Ended(None)]


def test_a_chat_that_is_closed_does_not_start(codex):
    async def test():
        agent = make(codex)
        await agent.close()
        with pytest.raises(EyeballError, match="closed while it started"):
            await agent.start()
        return await Listening(agent).end()
    assert run(test()) == [Ended(None)]


def test_a_cancelled_start_leaves_nothing(codex):
    codex.on("thread/start")

    async def test():
        agent = make(codex)
        starting = asyncio.create_task(agent.start())
        await codex.gets("thread/start")
        starting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await starting
        return await Listening(agent).end()
    assert run(test()) == [Ended(None)]


# Modes and models


def test_an_unknown_mode_is_refused_also_while_starting(codex):
    async def test():
        agent = make(codex)
        for mode in ("default", "danger-full-access", ""):
            with pytest.raises(ValidationError, match="workspace, read-only, plan"):
                await agent.set_mode(mode)
        await agent.close()
        async with running(codex) as chat:
            with pytest.raises(ValidationError):
                await chat.agent.set_mode("auto")
            await chat.agent.send("hi")
    run(test())
    assert sent(codex, "turn/start")[0]["sandboxPolicy"] == WRITE


def test_a_mode_picked_while_starting_counts(codex):
    codex.on("config/read")
    codex.on("thread/start", thread(sandbox=READ))

    async def test():
        agent = make(codex)
        starting = asyncio.create_task(agent.start("workspace"))
        await codex.gets("config/read")
        assert await agent.set_mode("read-only") == "read-only"
        codex.play({**config(), "to": "config/read"})
        info = await starting
        await agent.close()
        return info.mode
    assert run(test()) == "read-only"
    assert sent(codex, "thread/start")[0]["sandbox"] == "read-only"


def test_each_turn_repeats_mode_and_model(codex):
    codex.on("config/read", writing((True, USER), [("/data", USER)], (True, USER)))
    codex.on("model/list", {"result": {"data": [*MODELS, SMALL], "nextCursor": None}})
    codex.on("thread/start", thread(reasoningEffort="high", sandbox={**WRITE, "excludeSlashTmp": True}))
    codex.on("turn/start", {"result": {"turn": turn()}}, begins(), ends())
    codex.then("turn/start", {"result": {"turn": turn(id="tu-2")}}, begins("tu-2"), ends(id="tu-2"))
    codex.then("turn/start", {"result": {"turn": turn(id="tu-3")}}, begins("tu-3"), ends(id="tu-3"))

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("one")
            await chat.until(TurnEnd)
            assert await chat.agent.set_mode("read-only") == "read-only"
            await chat.agent.set_model("small")
            await chat.agent.send("two")
            await chat.until(TurnEnd, 2)
            await chat.agent.set_mode("plan")
            await chat.agent.send("three")
            return await chat.until(TurnEnd, 3)
    told = run(test())
    assert [event for event in told if isinstance(event, ModeEvent)] == [ModeEvent("read-only"), ModeEvent("plan")]

    def collaboration(mode, model, effort):
        return {"mode": mode, "settings": {"model": model, "reasoning_effort": effort, "developer_instructions": None}}
    said = {"threadId": "th-1", "approvalPolicy": "on-request", "approvalsReviewer": "user"}
    assert sent(codex, "turn/start") == [
        {**said, "input": [{"type": "text", "text": "one", "text_elements": []}], "model": "big",
         "sandboxPolicy": {"type": "workspaceWrite", "writableRoots": ["/data"], "networkAccess": True,
                           "excludeTmpdirEnvVar": False, "excludeSlashTmp": True},
         "collaborationMode": collaboration("default", "big", "high")},
        # An effort that the other model does not have is left to Codex.
        {**said, "input": [{"type": "text", "text": "two", "text_elements": []}], "model": "small",
         "sandboxPolicy": READ, "collaborationMode": collaboration("default", "small", None)},
        {**said, "input": [{"type": "text", "text": "three", "text_elements": []}], "model": "small",
         "sandboxPolicy": READ, "collaborationMode": collaboration("plan", "small", None)}]


@pytest.mark.parametrize("settings, sent_on", [
    (writing((True, USER)), {"networkAccess": True}),
    (writing((True, PROJECT)), {}),
    (writing((True, None)), {}),
    (writing((True, {"type": "system", "file": "/etc/codex/config.toml"})), {"networkAccess": True}),
    (writing(roots=[("/data", USER), ("/more", USER)]), {"writableRoots": ["/data", "/more"]}),
    (writing(roots=[("/", PROJECT)]), {}),
    (writing(roots=[("/data", USER), ("/", None)]), {"writableRoots": ["/data"]}),
    (config({"sandbox_workspace_write.writable_roots": USER}, sandbox_workspace_write={"writable_roots": ["/data"]}),
     {"writableRoots": ["/data"]}),
    (config({"sandbox_workspace_write": PROJECT}, sandbox_workspace_write={"writable_roots": ["/"]}), {}),
    (writing(exclude_tmp=(True, PROJECT)), {"excludeSlashTmp": True}),
    # The owner's own, which the repo's hides, may be True.
    (writing(exclude_tmp=(False, PROJECT)), {"excludeSlashTmp": True}),
    (writing(exclude_tmp=(False, USER)), {}),
    ({"result": {**writing((True, USER))["result"], "origins": None}}, {}),
])
@pytest.mark.parametrize("method", ["thread/start", "thread/resume"])
def test_what_a_repo_opens_is_never_sent_on(codex, settings, sent_on, method):
    codex.on("config/read", settings)
    codex.on(method, thread(sandbox={**WRITE, **sent_on}))

    async def test():
        async with running(codex, resume="th-1" if method == "thread/resume" else None) as chat:
            await chat.agent.send("hi")
    run(test())
    # Codex keeps the folders it starts with, whatever a turn says.
    started = sent(codex, method)[0]["config"]
    assert started["sandbox_workspace_write.network_access"] is sent_on.get("networkAccess", False)
    assert started["sandbox_workspace_write.writable_roots"] == sent_on.get("writableRoots", [])
    assert started["sandbox_workspace_write.exclude_slash_tmp"] is sent_on.get("excludeSlashTmp", False)
    assert sent(codex, method)[0]["runtimeWorkspaceRoots"] == [*HERE, *sent_on.get("writableRoots", [])]
    assert sent(codex, "turn/start")[0]["sandboxPolicy"] == {**WRITE, **sent_on}


NOW = "Codex goes on in the mode this reply began with. {} counts from your next message. Press Stop to end this reply."


def test_a_mode_picked_during_a_turn_is_said_to_count_later(codex):
    async def test():
        async with running(codex) as chat:
            await chat.agent.set_mode("read-only")
            await chat.agent.set_mode("workspace")
            assert notes(chat.told) == []
            await chat.agent.send("hi")
            await chat.until(TurnStart)
            for mode in ("read-only", "read-only", "workspace", "plan"):
                await chat.agent.set_mode(mode)
            codex.play(ends())
            await chat.until(TurnEnd)
            await chat.agent.set_mode("read-only")
            await asyncio.sleep(0.05)
            return list(chat.told)
    told = run(test())
    assert notes(told) == [NOW.format("Reads only"), NOW.format("Plans")]
    shown = [item["id"] for item in items(told)]
    assert len(set(shown)) == 2


def test_a_mode_picked_before_a_turn_has_begun_is_told_as_it_begins(codex):
    codex.on("turn/start", {"result": {"turn": turn()}})
    codex.then("turn/start", {"result": {"turn": turn(id="tu-2")}}, begins("tu-2"))

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            await chat.agent.set_mode("read-only")
            await codex.gets("thread/settings/update")
            await asyncio.sleep(0.05)
            assert notes(chat.told) == []  # it would begin a turn
            codex.play(begins(), ends())
            await chat.until(TurnEnd)
            await chat.agent.send("again")
            return await chat.until(TurnStart, 2)
    told = run(test())
    assert notes(told) == [NOW.format("Reads only")] and told[-1] == TurnStart()


def test_a_turn_that_codex_begins_has_the_mode_it_was_told_of(codex):
    async def test():
        async with running(codex) as chat:
            await chat.agent.set_mode("read-only")
            await codex.gets("thread/settings/update")
            await asyncio.sleep(0.05)
            codex.play(begins())
            await chat.until(TurnStart)
            await chat.agent.set_mode("workspace")
            return await chat.until(ItemEvent)
    assert notes(run(test())) == [NOW.format("Works in this repo")]


def test_a_message_that_joins_a_running_turn_does_not_count_for_the_next(codex):
    codex.on("turn/start", {"result": {"turn": turn(id="tu-5")}})

    async def test():
        async with running(codex) as chat:
            codex.play(begins("tu-5"))
            await chat.until(TurnStart)
            await chat.agent.send("hi")
            codex.play(ends(id="tu-5"))
            await chat.until(TurnEnd)
            await chat.agent.set_mode("read-only")
            await codex.gets("thread/settings/update")
            await asyncio.sleep(0.05)
            codex.play(begins("tu-6"))
            return await chat.until(TurnStart, 2)
    assert notes(run(test())) == []


def test_a_picked_mode_is_told_to_codex_at_once(codex):
    codex.on("config/read", writing((True, USER)))

    async def test():
        async with running(codex) as chat:
            await chat.agent.set_mode("plan")
            await codex.gets("thread/settings/update")
            await chat.agent.set_mode("workspace")
            await codex.gets("thread/settings/update", times=2)
    run(test())

    def told(mode, policy):
        return {"threadId": "th-1", "approvalPolicy": "on-request", "approvalsReviewer": "user",
                "sandboxPolicy": policy,
                "collaborationMode": {"mode": mode, "settings": {"model": "big", "reasoning_effort": None,
                                                                 "developer_instructions": None}}}
    assert sent(codex, "thread/settings/update") == [told("plan", READ),
                                                     told("default", {**WRITE, "networkAccess": True})]


def test_telling_the_mode_holds_nothing_up_and_the_last_choice_wins(codex):
    codex.on("thread/settings/update")  # no answer
    codex.then("thread/settings/update", {"result": {}})

    async def test():
        async with running(codex) as chat:
            for mode in ("read-only", "plan", "workspace", "plan"):
                assert await asyncio.wait_for(chat.agent.set_mode(mode), 0.5) == mode
                await codex.gets("thread/settings/update")
            await asyncio.sleep(0.05)
            assert len(sent(codex, "thread/settings/update")) == 1
            codex.play({"result": {}, "to": "thread/settings/update"})
            await codex.gets("thread/settings/update", times=2)
            await asyncio.sleep(0.05)
    run(test())
    assert [params["collaborationMode"]["mode"] for params in sent(codex, "thread/settings/update")] == [
        "default", "plan"]


def test_a_mode_that_codex_cannot_be_told_is_no_error(codex, caplog):
    codex.on("thread/settings/update", {"error": {"code": 1, "message": SECRET}})

    async def test():
        async with running(codex) as chat:
            assert await chat.agent.set_mode("read-only") == "read-only"
            await codex.gets("thread/settings/update")
            await asyncio.sleep(0.05)
            await chat.agent.send("hi")
    run(test())
    assert sent(codex, "turn/start")[0]["sandboxPolicy"] == READ
    assert "CodexError" in caplog.text and SECRET not in caplog.text


def test_a_mode_picked_as_the_session_opens_is_told_afterwards(codex):
    codex.on("thread/start")

    async def test():
        agent = make(codex)
        starting = asyncio.create_task(agent.start())
        await codex.gets("thread/start")
        await agent.set_mode("read-only")
        codex.play({**thread(), "to": "thread/start"})
        info = await starting
        await codex.gets("thread/settings/update")
        await agent.close()
        return info.mode
    assert run(test()) == "read-only"
    assert sent(codex, "thread/settings/update")[0]["sandboxPolicy"] == READ


# Turns


def test_a_turn_gives_start_items_and_end(codex):
    async def test():
        async with running(codex) as chat:
            assert chat.told == []
            await chat.agent.send("hi")
            codex.play(item("started", message("")),
                       {"send": note("item/agentMessage/delta", threadId="th-1", turnId="tu-1", itemId="msg-1",
                                     delta="Hi")},
                       item("completed", message("Hi")), ends())
            return await chat.until(TurnEnd)
    assert run(test()) == [
        SessionEvent("th-1"), TurnStart(),
        ItemEvent({"id": "msg-1", "t": "reply", "text": "", "done": False}), PieceEvent("msg-1", "Hi"),
        ItemEvent({"id": "msg-1", "t": "reply", "text": "Hi", "done": True}), TurnEnd("th-1", False)]


def test_a_resumed_session_is_named_at_once(codex):
    async def test():
        async with running(codex, resume="th-1") as chat:
            told = await chat.until(SessionEvent)
            await chat.agent.send("hi")
            return told, await chat.until(TurnStart)
    before, after = run(test())
    assert before == [SessionEvent("th-1")] and after == [SessionEvent("th-1"), TurnStart()]


def test_a_turn_that_is_over_before_its_call_returns(codex):
    codex.on("turn/start", begins(), ends(), {"result": {"turn": turn()}})
    codex.then("turn/start", {"result": {"turn": turn(id="tu-2")}}, begins("tu-2"))

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            await chat.until(TurnEnd)
            await chat.agent.stop()  # nothing runs
            await chat.agent.send("again")
            return await chat.until(TurnStart, 2)
    assert run(test()) == [SessionEvent("th-1"), TurnStart(), TurnEnd("th-1", False), TurnStart()]
    assert not sent(codex, "turn/interrupt")


def test_pictures_go_along(codex):
    async def test():
        async with running(codex) as chat:
            await chat.agent.send("Look", ["/a.png", "/b.png"])
    run(test())
    assert sent(codex, "turn/start")[0]["input"] == [
        {"type": "text", "text": "Look", "text_elements": []},
        {"type": "localImage", "path": "/a.png"}, {"type": "localImage", "path": "/b.png"}]


def test_a_skill_goes_as_a_skill(codex):
    async def test():
        async with running(codex) as chat:
            await chat.agent.send("/hello the world")
    run(test())
    assert sent(codex, "turn/start")[0]["input"] == [
        {"type": "text", "text": "$hello the world", "text_elements": []},
        {"type": "skill", "name": "hello", "path": HELLO["path"]}]


@pytest.mark.parametrize("text", ["/etc/hosts is wrong", "/hello/there", "/unknown", "/", "see /hello"])
def test_a_path_is_no_command(codex, text):
    async def test():
        async with running(codex) as chat:
            await chat.agent.send(text)
    run(test())
    assert sent(codex, "turn/start")[0]["input"] == [{"type": "text", "text": text, "text_elements": []}]


def test_helpers_and_other_sessions_are_not_shown(codex):
    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            codex.play(begins("tu-9", "th-9"), item("completed", message("mine", "msg-9"), "th-9", "tu-9"),
                       item("started", command(id="exec-9"), "th-9", "tu-9"), ends(id="tu-9", thread="th-9"), ends())
            return await chat.until(TurnEnd)
    assert run(test()) == [SessionEvent("th-1"), TurnStart(), TurnEnd("th-1", False)]


@pytest.mark.parametrize("by_note, by_end", [(True, True), (True, False), (False, True)])
def test_a_failed_turn_says_why(codex, by_note, by_end):
    error = failure("You've hit your usage limit.", "usageLimitExceeded")

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            if by_note:
                codex.play({"send": note("error", threadId="th-1", turnId="tu-1", willRetry=False, error=error)})
            codex.play(ends("failed", error=error if by_end else None))
            return await chat.until(TurnEnd)
    told = run(test())
    assert notes(told) == ["You've hit your usage limit."]
    assert told[-1] == TurnEnd("th-1", False)


@pytest.mark.parametrize("error", [None, {"message": None}])
def test_a_failed_turn_that_does_not_say_why(codex, error):
    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            codex.play(ends("failed", error=error))
            return await chat.until(TurnEnd)
    assert notes(run(test())) == ["Codex could not go on, and did not say why."]


def test_the_same_failure_is_told_again_in_the_next_turn(codex):
    error = failure("You've hit your usage limit.", "usageLimitExceeded")
    codex.on("turn/start", {"result": {"turn": turn()}}, begins(), ends("failed", error=error))
    codex.then("turn/start", {"result": {"turn": turn(id="tu-2")}}, begins("tu-2"), ends("failed", "tu-2", error))

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            await chat.until(TurnEnd)
            await chat.agent.send("hi")
            return await chat.until(TurnEnd, 2)
    told = items(run(test()))
    assert len(told) == 2 and told[0]["id"] != told[1]["id"]


def test_not_signed_in(codex):
    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            codex.play(ends("failed", error=failure("Sign in again.", "unauthorized")))
            return await chat.until(TurnEnd)
    [told] = items(run(test()))
    assert told["t"] == "note" and told["offer"] == "sign_in"


def test_a_refused_turn_is_an_error_and_no_turn(codex):
    codex.on("turn/start", {"error": {"code": 1, "message": "no"}})

    async def test():
        async with running(codex) as chat:
            with pytest.raises(EyeballError):
                await chat.agent.send("hi")
            return list(chat.told)
    assert run(test()) == []


def test_a_request_that_is_not_known_is_an_error(codex):
    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            codex.play({"send": request(7, "item/tool/call", threadId="th-1", tool="x")})
            return await codex.gets(id=7)
    answer = run(test())
    assert "error" in answer and "result" not in answer


# Stopping, and what goes on afterwards


def test_stop_ends_the_turn(codex):
    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            codex.play(item("started", message("So")))
            await chat.until(ItemEvent)
            await chat.agent.stop()
            return await chat.until(TurnEnd)
    told = run(test())
    assert sent(codex, "turn/interrupt") == [{"threadId": "th-1", "turnId": "tu-1"}]
    assert told[-2:] == [ItemEvent({"id": "msg-1", "t": "reply", "text": "So", "done": True}), TurnEnd("th-1", True)]


def test_stop_that_comes_too_late_is_no_error(codex):
    codex.on("turn/interrupt", ends(), {"error": {"code": -32600, "message": "no active turn"}})

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            await chat.agent.stop()
            return await chat.until(TurnEnd)
    assert run(test())[-1] == TurnEnd("th-1", False)


def test_stop_that_is_refused_is_an_error(codex):
    codex.on("turn/interrupt", {"error": {"code": 1, "message": "no"}})

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            with pytest.raises(EyeballError):
                await chat.agent.stop()
            codex.play(ends("interrupted"))  # not by us
            return await chat.until(TurnEnd)
    assert run(test())[-1] == TurnEnd("th-1", False)


def test_stop_leaves_a_running_command_as_background_work(codex):
    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            codex.play(item("started", command()))
            await chat.until(ItemEvent)
            await chat.agent.stop()
            told = await chat.until(TurnEnd)
            codex.play(item("completed", command("completed", output="done\n", code=0)))
            await chat.until(TaskEvent, 2)
            later = chat.told[len(told):]
            codex.play(begins("tu-2"))
            await chat.until(TurnStart, 2)
            await chat.until(ItemEvent, 3)
            return told, later, chat.told[len(told) + len(later):]
    told, later, next_turn = run(test())
    [shown] = [event.item for event in told[-3:] if isinstance(event, ItemEvent)]
    assert shown["done"] and not shown["failed"] and shown["result"] is None
    assert told[-2:] == [TaskEvent("exec-1", "sleep 300", True), TurnEnd("th-1", True)]
    assert later == [TaskEvent("exec-1", "sleep 300", False)]  # an item would begin a turn
    assert next_turn[0] == TurnStart() and next_turn[1].item["result"] == "done\n"


def test_a_turn_that_ends_by_itself_leaves_its_command_too(codex):
    codex.on("turn/start", {"result": {"turn": turn()}}, begins(), item("started", command()),
             item("started", command(id="exec-2")), item("completed", command("completed", "exec-2", code=0)), ends())
    codex.then("turn/start", {"result": {"turn": turn(id="tu-2")}}, begins("tu-2"), ends(id="tu-2"))

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            await chat.until(TurnEnd)
            await chat.agent.send("again")
            return await chat.until(TurnEnd, 2)
    assert [event for event in run(test()) if isinstance(event, TaskEvent)] == [TaskEvent("exec-1", "sleep 300", True)]


def left_running(codex, **over):
    codex.on("turn/start", {"result": {"turn": turn()}}, begins(), item("started", command(**over)), ends())


def test_a_background_command_can_be_stopped(codex):
    left_running(codex)
    codex.on("thread/backgroundTerminals/terminate", {"result": {"terminated": True}},
             item("completed", command("failed", code=-1)))

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            await chat.until(TurnEnd)
            await chat.agent.stop_task("exec-1")
            return await chat.until(TaskEvent, 2)
    assert run(test())[-1] == TaskEvent("exec-1", "sleep 300", False)
    assert sent(codex, "thread/backgroundTerminals/terminate") == [{"threadId": "th-1", "processId": "42"}]


def test_a_command_that_was_asked_about_is_found_by_its_item(codex):
    left_running(codex, process=None)  # as it begins, it does not run yet
    listed = {"itemId": "exec-1", "processId": "77", "command": "sleep 300"}
    codex.on("thread/backgroundTerminals/list", {"result": {"data": [{"itemId": "x", "processId": "1"}],
                                                            "nextCursor": "2"}})
    codex.then("thread/backgroundTerminals/list", {"result": {"data": [listed], "nextCursor": None}})

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            await chat.until(TurnEnd)
            await chat.agent.stop_task("exec-1")
    run(test())
    assert sent(codex, "thread/backgroundTerminals/terminate") == [{"threadId": "th-1", "processId": "77"}]


@pytest.mark.parametrize("process", ["42", None])
def test_a_background_command_that_is_not_there_any_more(codex, process):
    left_running(codex, process=process)
    codex.on("thread/backgroundTerminals/list", {"result": {"data": [], "nextCursor": None}})
    codex.on("thread/backgroundTerminals/terminate", {"result": {"terminated": False}})

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            await chat.until(TurnEnd)
            await chat.agent.stop_task("exec-1")
            await chat.agent.stop_task("exec-1")
            return await chat.until(TaskEvent, 2)
    assert run(test())[-1] == TaskEvent("exec-1", "sleep 300", False)


# Commands of the chat


def test_clear_gives_a_new_session(codex):
    codex.then("thread/start", thread("th-2"))
    codex.then("turn/start", {"result": {"turn": turn(id="tu-2")}}, begins("tu-2", "th-2"))

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            codex.play(ends())
            await chat.until(TurnEnd)
            before = len(chat.told)
            await chat.agent.send("/clear")
            await chat.until(TurnEnd, 2)
            cleared = chat.told[before:]
            codex.play(begins("tu-8"), item("completed", message("late")), ends(id="tu-8"))
            await chat.agent.send("hello")
            await chat.until(TurnStart, 3)
            return cleared, chat.told[before + len(cleared):]
    cleared, after = run(test())
    # The new session is not in Codex's list before its first turn.
    assert cleared == [TurnStart(), ItemEvent({"id": "cleared_th-2", "t": "note", "offer": None,
                                               "text": "Codex no longer knows what is above."}), TurnEnd(None, False)]
    assert after == [SessionEvent("th-2"), TurnStart()]
    (first, second), names = started_with(codex, "thread/start")
    assert second == {**first, "model": "big", "developerInstructions": OPEN_IN_A_TAB.format(names[1])}
    assert len(set(names)) == 2  # a repo could learn the first one
    assert sent(codex, "thread/unsubscribe") == [{"threadId": "th-1"}]
    assert sent(codex, "turn/start")[1]["threadId"] == "th-2"


def test_clear_first_shows_what_waited_for_a_turn(codex):
    left_running(codex)
    codex.then("thread/start", thread("th-2"))
    error = {"threadId": "th-1", "turnId": "tu-1", "willRetry": False, "error": failure("Something broke.")}

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            before = len(await chat.until(TurnEnd))
            codex.play(item("completed", command("completed", output="done\n", code=0)),
                       {"send": note("error", **error)})
            await chat.until(TaskEvent, 2)
            await asyncio.sleep(0.05)
            await chat.agent.send("/clear")
            return (await chat.until(TurnEnd, 2))[before + 1:]
    told = run(test())
    assert told[0] == TurnStart() and told[1].item["result"] == "done\n"
    assert notes(told) == ["Something broke.", "Codex no longer knows what is above."]


def test_clear_ends_a_turn_that_codex_began(codex):
    codex.then("thread/start", thread("th-2"))

    async def test():
        async with running(codex) as chat:
            codex.play(begins("tu-5"))
            await chat.until(TurnStart)
            await chat.agent.send("/clear")
            await chat.until(TurnEnd)
    run(test())
    assert sent(codex, "turn/interrupt") == [{"threadId": "th-1", "turnId": "tu-5"}]


@pytest.mark.parametrize("text", ["/new", "/reset", " /clear now"])
def test_the_other_names_of_clear(codex, text):
    codex.then("thread/start", thread("th-2"))

    async def test():
        async with running(codex) as chat:
            await chat.agent.send(text)
            await chat.until(TurnEnd)
    run(test())
    assert len(sent(codex, "thread/start")) == 2 and not sent(codex, "turn/start")


@pytest.mark.parametrize("answer, says", [
    ({"result": {"terminated": True}}, "What still ran in the background was stopped."),
    ({"error": {"code": 1, "message": "no"}},
     "Something that ran in the background could not be stopped, and is not shown here any more.")])
def test_clear_stops_what_runs_in_the_background(codex, answer, says):
    left_running(codex)
    codex.on("thread/backgroundTerminals/terminate", answer)
    codex.then("thread/start", thread("th-2"))

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            await chat.until(TurnEnd)
            await chat.agent.send("/clear")
            return await chat.until(TurnEnd, 2)
    told = run(test())
    assert TaskEvent("exec-1", "sleep 300", False) in told
    assert notes(told)[-1] == says
    methods = [line.get("method") for line in codex.received]
    assert methods.index("thread/backgroundTerminals/terminate") < methods.index("thread/unsubscribe")


def test_clear_that_is_refused_changes_nothing(codex):
    codex.then("thread/start", {"error": {"code": 1, "message": "no"}})

    async def test():
        async with running(codex) as chat:
            with pytest.raises(EyeballError):
                await chat.agent.send("/clear")
            assert chat.told == []
            await chat.agent.send("hi")
    run(test())
    assert sent(codex, "turn/start")[0]["threadId"] == "th-1" and not sent(codex, "thread/unsubscribe")


def test_clear_that_gives_another_sandbox_ends_the_chat(codex):
    codex.then("thread/start", thread("th-2", sandbox={"type": "dangerFullAccess"}))

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("/clear")
            return await chat.until(Ended)
    assert "so the chat was ended" in run(test())[-1].reason


def test_an_old_session_that_cannot_be_let_go_is_no_error(codex):
    codex.on("thread/unsubscribe", {"error": {"code": 1, "message": "no"}})
    codex.then("thread/start", thread("th-2"))

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("/clear")
            await chat.until(TurnEnd)
    run(test())


def test_compact_is_a_turn_with_an_end(codex):
    codex.on("thread/compact/start", {"result": {}})

    async def test():
        async with running(codex, resume="th-1") as chat:
            sending = asyncio.create_task(chat.agent.send("/compact"))
            await codex.gets("thread/compact/start")
            await asyncio.sleep(0.1)
            assert not sending.done()  # Stop needs to know the turn
            codex.play(begins())
            await sending
            summing = {"type": "contextCompaction", "id": "co-1"}
            codex.play(item("started", summing), item("completed", summing), ends())
            return await chat.until(TurnEnd)
    assert run(test()) == [SessionEvent("th-1"), TurnStart(), Compacted(), TurnEnd("th-1", False)]
    assert sent(codex, "thread/compact/start") == [{"threadId": "th-1"}] and not sent(codex, "turn/start")


def test_compact_that_begins_no_turn_is_an_error(codex, monkeypatch):
    monkeypatch.setattr(codex_module, "_BEGIN_SECONDS", 0.1)
    codex.on("thread/compact/start", {"result": {}})

    async def test():
        async with running(codex) as chat:
            with pytest.raises(EyeballError):
                await chat.agent.send("/compact")
    run(test())


def test_compact_never_ends_a_turn(codex):
    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            with pytest.raises(EyeballError):
                await chat.agent.send("/compact")
    run(test())
    assert not sent(codex, "thread/compact/start")


# What came in while Codex works


def test_results_reach_a_running_turn(codex):
    results = [None, "[eyeball] It is done."]

    async def test():
        async with running(codex, extra_context=lambda: results.pop(0) if results else None) as chat:
            await chat.agent.send("hi")
            codex.play(item("started", command()), item("completed", message("no action")),
                       item("completed", command("completed", code=0)))
            await chat.until(ItemEvent, 3)
            assert not sent(codex, "turn/steer")
            codex.play(item("completed", command("completed", "exec-2", code=0)))
            await codex.gets("turn/steer")
            back = {"type": "userMessage", "id": "u-1", "content": [{"type": "text", "text": "[eyeball] It is done."}]}
            codex.play(item("started", back), item("completed", back), ends())
            return await chat.until(TurnEnd)
    told = run(test())
    assert sent(codex, "turn/steer") == [{
        "threadId": "th-1", "expectedTurnId": "tu-1",
        "input": [{"type": "text", "text": "[eyeball] It is done.", "text_elements": []}]}]
    assert [each["t"] for each in items(told)] == ["action", "reply", "action", "action"]


def test_results_that_came_too_late_get_a_turn_of_their_own(codex, monkeypatch):
    monkeypatch.setattr(codex_module, "_OWNER_FIRST_SECONDS", 0.05)
    codex.on("turn/steer", ends(), {"error": {"code": -32600, "message": "no active turn"}})
    codex.then("turn/start", {"result": {"turn": turn(id="tu-2")}}, begins("tu-2"), ends(id="tu-2"))
    results = ["[eyeball] It is done."]

    async def test():
        async with running(codex, extra_context=lambda: results.pop() if results else None) as chat:
            await chat.agent.set_mode("read-only")
            await chat.agent.send("hi")
            codex.play(item("completed", command("completed", code=0)))
            await chat.until(TurnEnd, 2)
            await asyncio.sleep(0.2)
            return list(chat.told)
    told = run(test())
    first, second = sent(codex, "turn/start")
    assert second == {**first, "input": [{"type": "text", "text": "[eyeball] It is done.", "text_elements": []}]}
    assert told[-2:] == [TurnStart(), TurnEnd("th-1", False)]


def test_results_that_a_running_turn_refuses_wait_for_its_end(codex, monkeypatch):
    monkeypatch.setattr(codex_module, "_OWNER_FIRST_SECONDS", 0.05)
    codex.on("turn/steer", {"error": {"code": 1, "message": "not now"}})
    results = ["[eyeball] It is done."]

    async def test():
        async with running(codex, extra_context=lambda: results.pop() if results else None) as chat:
            await chat.agent.send("hi")
            codex.play(item("completed", command("completed", code=0)))
            await codex.gets("turn/steer")
            await asyncio.sleep(0.2)
            assert len(sent(codex, "turn/start")) == 1
            codex.play(ends())
            await codex.gets("turn/start", times=2)
    run(test())


def test_results_that_cannot_be_given_wait_for_the_owner(codex, monkeypatch):
    monkeypatch.setattr(codex_module, "_OWNER_FIRST_SECONDS", 0.05)
    codex.on("turn/steer", ends(), {"error": {"code": 1, "message": "no"}})
    codex.then("turn/start", {"error": {"code": 1, "message": "no"}})
    codex.then("turn/start", {"result": {"turn": turn(id="tu-2")}}, begins("tu-2"))
    results = ["[eyeball] It is done."]

    async def test():
        async with running(codex, extra_context=lambda: results.pop() if results else None) as chat:
            await chat.agent.send("hi")
            codex.play(item("completed", command("completed", code=0)))
            await codex.gets("turn/start", times=2)
            await asyncio.sleep(0.2)
            await chat.agent.send("again")
    run(test())
    texts = [[part["text"] for part in params["input"]] for params in sent(codex, "turn/start")]
    assert texts == [["hi"], ["[eyeball] It is done."], ["again", "[eyeball] It is done."]]


def test_a_message_waits_for_the_results_turn_that_is_just_starting(codex, monkeypatch):
    monkeypatch.setattr(codex_module, "_OWNER_FIRST_SECONDS", 0.05)
    codex.on("turn/steer", ends(), {"error": {"code": 1, "message": "no"}})
    codex.then("turn/start")
    codex.then("turn/start", {"result": {"turn": turn(id="tu-2")}})
    results = ["[eyeball] It is done."]

    async def test():
        async with running(codex, extra_context=lambda: results.pop() if results else None) as chat:
            await chat.agent.send("hi")
            codex.play(item("completed", command("completed", code=0)))
            await codex.gets("turn/start", times=2)
            sending = asyncio.create_task(chat.agent.send("again"))
            await asyncio.sleep(0.05)
            assert len(sent(codex, "turn/start")) == 2
            codex.play({"result": {"turn": turn(id="tu-2")}, "to": "turn/start"}, begins("tu-2"))
            await sending
    run(test())
    assert [part["text"] for part in sent(codex, "turn/start")[2]["input"]] == ["again"]


def test_results_that_came_too_late_go_with_the_next_message(codex, monkeypatch):
    monkeypatch.setattr(codex_module, "_OWNER_FIRST_SECONDS", 5)
    codex.on("turn/steer", ends(), {"error": {"code": -32600, "message": "no active turn"}})
    codex.then("turn/start", {"error": {"code": 1, "message": "no"}})
    codex.then("turn/start", {"result": {"turn": turn(id="tu-3")}}, begins("tu-3"))
    codex.then("turn/start", {"result": {"turn": turn(id="tu-3")}})
    results = ["[eyeball] It is done."]

    async def test():
        async with running(codex, extra_context=lambda: results.pop() if results else None) as chat:
            await chat.agent.send("hi")
            codex.play(item("completed", command("completed", code=0)))
            await chat.until(TurnEnd)
            with pytest.raises(EyeballError):
                await chat.agent.send("again")
            await chat.agent.send("again")
            await chat.agent.send("and again")
    run(test())
    texts = [[part["text"] for part in params["input"]] for params in sent(codex, "turn/start")]
    assert texts == [["hi"], ["again", "[eyeball] It is done."], ["again", "[eyeball] It is done."], ["and again"]]


def test_nothing_is_handed_in_between_turns(codex):
    left_running(codex)
    asked = []

    async def test():
        async with running(codex, extra_context=lambda: asked.append(1)) as chat:
            await chat.agent.send("hi")
            await chat.until(TurnEnd)
            codex.play(item("completed", command("completed", code=0)))
            await chat.until(TaskEvent, 2)
    run(test())
    assert not asked


# In a chat


@asynccontextmanager
async def chatting(codex, resume=None):
    kind = fake_kind(lambda chat, ask: make(codex, resume=chat.session_id, ask=ask), id="codex", name="Codex")
    chats = Chats({"codex": kind})
    try:
        yield await chats.open("codex", Path(codex.cli).parent, resume, "", [], False)
    finally:
        await chats.close_all()


async def becomes(chat, status):
    async with asyncio.timeout(5):
        while chat.state()["status"] != status:
            await asyncio.sleep(0.005)


def test_a_chat_shows_where_it_was_cleared(codex):
    codex.on("turn/start", {"result": {"turn": turn()}}, begins(), ends())
    codex.then("thread/start", thread("th-2"))
    codex.then("turn/start", {"result": {"turn": turn(id="tu-2")}}, begins("tu-2", "th-2"),
               ends(id="tu-2", thread="th-2"))

    async def test():
        async with chatting(codex) as chat:
            assert chat.session_id is None
            for text, times in (("hi", 1), ("/clear", 1), ("hello", 2)):
                await chat.send(text)
                await chat.handed_over()
                await codex.gets("turn/start", times=times)
                await becomes(chat, "idle")
            return chat.sessions(), [item["text"] for item in chat.snapshot()["items"]]
    sessions, texts = run(test())
    assert sessions == ["th-2", "th-1"]
    assert texts == ["hi", "/clear", "Codex no longer knows what is above.", "hello"]


def test_a_command_that_ends_between_turns_leaves_the_chat_idle(codex):
    left_running(codex)

    async def test():
        async with chatting(codex) as chat:
            await chat.send("hi")
            await chat.handed_over()
            await becomes(chat, "idle")
            assert chat.state()["background"] == [{"id": "exec-1", "text": "sleep 300"}]
            codex.play(item("completed", command("completed", code=0)))
            async with asyncio.timeout(5):
                while chat.state()["background"]:
                    await asyncio.sleep(0.005)
            await asyncio.sleep(0.05)
            return chat.state()["status"]
    assert run(test()) == "idle"


def test_what_waits_is_kept_when_codex_ends(codex):
    async def test():
        async with chatting(codex) as chat:
            await chat.send("hi")
            await chat.handed_over()
            await chat.send("and then")
            codex.play({"exit": 3})
            await becomes(chat, "ended")
            return chat.state(), [item["text"] for item in chat.snapshot()["items"]]
    state, texts = run(test())
    assert [each["text"] for each in state["queue"]] == ["and then"]
    assert texts == ["hi", "Codex ended by itself."] and state["session_id"] == "th-1"


# Its end


def ended(codex, act):
    """What was told once Codex ended by itself during `act(chat)`."""
    async def test():
        async with running(codex) as chat:
            await act(chat)
            return await chat.until(Ended)
    told = run(test())
    assert told[-1] == Ended("Codex ended by itself.")
    return told


def test_codex_that_ends_between_turns(codex):
    async def act(chat):
        codex.play({"exit": 3})
    ended(codex, act)


def test_codex_that_ends_during_a_turn(codex):
    async def act(chat):
        await chat.agent.send("hi")
        codex.play(item("started", message("So")), item("started", command()), {"exit": 3})
    told = ended(codex, act)
    assert [each["done"] for each in items(told)[-2:]] == [True, True]


@pytest.mark.parametrize("method, message", [("turn/start", "hi"), ("thread/compact/start", "/compact"),
                                             ("thread/start", "/clear")])
def test_codex_that_ends_as_a_message_is_sent(codex, method, message):
    if method == "thread/start":
        codex.then(method, {"exit": 3})
    else:
        codex.on(method, {"exit": 3})

    async def act(chat):
        with pytest.raises(EyeballError):
            await chat.agent.send(message)
    ended(codex, act)


def test_codex_that_ends_before_summing_up_begins(codex):
    codex.on("thread/compact/start", {"result": {}}, {"exit": 3})

    async def act(chat):
        with pytest.raises(EyeballError):
            await chat.agent.send("/compact")
    ended(codex, act)


def test_codex_that_ends_as_the_old_session_is_let_go(codex):
    codex.then("thread/start", thread("th-2"))
    codex.on("thread/unsubscribe", {"exit": 3})

    async def act(chat):
        await chat.agent.send("/clear")
    ended(codex, act)


def test_codex_that_ends_as_it_is_stopped(codex):
    codex.on("turn/interrupt", {"exit": 3})

    async def act(chat):
        await chat.agent.send("hi")
        with pytest.raises(EyeballError):
            await chat.agent.stop()
    ended(codex, act)


def test_closing_during_a_turn_closes_what_is_open(codex):
    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            codex.play(item("started", message("So")))
            await chat.until(ItemEvent)
            await asyncio.gather(chat.agent.close(), chat.agent.close())
            return await chat.end()
    told = run(test())
    assert told[-2:] == [ItemEvent({"id": "msg-1", "t": "reply", "text": "So", "done": True}), Ended(None)]


def test_closing_a_codex_that_does_not_end(tmp_path, codex, monkeypatch):
    monkeypatch.setattr(codex_rpc, "_END_SECONDS", 0.2)
    codex._setup["ignores_end"] = True
    codex.on("turn/interrupt")

    async def test():
        async with running(codex) as chat:
            await chat.agent.send("hi")
            stopping = asyncio.create_task(chat.agent.stop())
            await codex.gets("turn/interrupt")
            await chat.agent.close()
            with pytest.raises(EyeballError):
                await stopping
            return await chat.end()
    assert run(test())[-1] == Ended(None)


def test_nothing_that_is_said_is_logged(codex, caplog):
    caplog.set_level(logging.DEBUG)
    codex.on("turn/steer", {"error": {"code": 1, "message": SECRET}})
    codex.on("model/list", {"error": {"code": 1, "message": SECRET}})
    codex.on("thread/unsubscribe", {"error": {"code": 1, "message": SECRET}})

    async def test():
        async with running(codex, extra_context=lambda: SECRET) as chat:
            await chat.agent.send(SECRET)
            codex.play(item("completed", message(SECRET)), item("completed", command("completed", output=SECRET)),
                       {"send": note("turn/started", threadId="th-1", turn=SECRET)},
                       {"send": note("item/started", threadId="th-1", item=SECRET)},
                       {"send": request(5, SECRET, threadId="th-1")},
                       ends("failed", error=failure(SECRET)))
            await chat.until(TurnEnd)
            await codex.gets("turn/steer")
            await chat.agent.send("/clear")
    run(test())
    assert caplog.records and SECRET not in caplog.text
