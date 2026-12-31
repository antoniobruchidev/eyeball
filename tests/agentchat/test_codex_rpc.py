"""CodexServer against a stand-in program: calls, notes, requests, and how it ends."""

import asyncio
import logging
import os
import signal
import time
from contextlib import asynccontextmanager

import pytest

from eyeball import cli
from eyeball.agentchat import codex_rpc
from eyeball.agentchat.claude import OF_ANOTHER_SESSION
from eyeball.agentchat.codex_rpc import CodexError, CodexServer, codex_env
from eyeball.errors import EyeballError

from .fake_codex import FakeCodex, note, request

SECRET = "the owner's secret"


class Heard:
    """What the server's user is told, in order."""

    def __init__(self, answer=None):
        self.answer = answer  # to every request; an exception is raised
        self.all: list = []
        self.gone = 0

    def note(self, method, params):
        self.all.append((method, params))

    async def request(self, method, params):
        self.all.append((method, params))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return await self.answer(params) if callable(self.answer) else self.answer

    def is_gone(self):
        self.gone += 1

    async def until(self, done):
        async with asyncio.timeout(5):
            while not done(self):
                await asyncio.sleep(0.005)


@pytest.fixture
def codex(tmp_path):
    return FakeCodex(tmp_path)


@pytest.fixture
def impatient(monkeypatch):
    monkeypatch.setattr(codex_rpc, "_END_SECONDS", 0.2)
    monkeypatch.setattr(codex_rpc, "_LAST_WORDS_SECONDS", 0.2)


def make(codex, heard=None, **changes):
    heard = heard or Heard()
    return CodexServer(**{"cli": codex.cli, "cwd": codex_folder(codex), "env": codex_env(), "on_note": heard.note,
                          "on_request": heard.request, "on_gone": heard.is_gone, **changes})


def codex_folder(codex):
    return os.path.dirname(codex.cli)


@asynccontextmanager
async def running(codex, heard=None, **changes):
    server = make(codex, heard, **changes)
    await server.start()
    try:
        yield server
    finally:
        async with asyncio.timeout(5):
            await server.close()


def run(coroutine):
    return asyncio.run(asyncio.wait_for(coroutine, 20))


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def ends(pid):
    async with asyncio.timeout(5):
        while alive(pid):
            await asyncio.sleep(0.01)


async def number_in(path):
    async with asyncio.timeout(5):
        while not path.exists():
            await asyncio.sleep(0.01)
    return int(path.read_text())


# Starting


def test_it_says_who_it_is_and_what_it_can(codex):
    async def test():
        async with running(codex):
            await codex.gets("initialized")
    run(test())
    assert codex.received == [
        {"id": 1, "method": "initialize", "params": {
            "clientInfo": {"name": "eyeball", "title": "Eyeball", "version": cli.eyeball_version()},
            "capabilities": {"experimentalApi": True}}},
        {"method": "initialized"},
    ]
    assert codex.started["args"] == ["-c", "thread_unload_delay_secs=0", "app-server"] and codex.started["cwd"] == codex_folder(codex)


@pytest.mark.parametrize("version", ["0.180.0", "0.180.1", "0.200.0", "1.0.0", "0.181.0-alpha.2"])
def test_a_newer_version_is_taken(tmp_path, version):
    async def test():
        async with running(FakeCodex(tmp_path, version)):
            pass
    run(test())


def refused(codex, heard=None):
    async def test():
        with pytest.raises(EyeballError) as error:
            await make(codex, heard).start()
        assert not alive(codex.started["pid"])
        return str(error.value)
    return run(test())


def test_an_older_version_is_refused(tmp_path):
    heard = Heard()
    assert refused(FakeCodex(tmp_path, "0.169.1"), heard) == (
        "Codex 0.169.1 is too old for the chat. It needs 0.180.0 or newer.")
    assert heard.gone == 1


@pytest.mark.parametrize("answer", [{"userAgent": "eyeball/next (Linux)"}, {"userAgent": None}, {}])
def test_a_version_that_cannot_be_read_is_refused(codex, answer):
    codex.on("initialize", {"result": answer})
    assert refused(codex) == "The version of Codex could not be read. The chat needs 0.180.0 or newer."


def test_a_program_that_ends_at_once_may_be_too_old(codex):
    """As one from before `app-server` does, which has not said its version."""
    codex.on("initialize", {"exit": 2})
    assert refused(codex) == (
        "Codex ended as soon as it was started. It may be too old: the chat needs 0.180.0 or newer.")


def test_a_program_that_is_not_there_is_said(codex):
    heard = Heard()

    async def test():
        server = make(codex, heard, cli=codex.cli + "-not-here")
        with pytest.raises(EyeballError, match="^Codex could not be started.$"):
            await server.start()
        await server.close()
    run(test())
    assert heard.gone == 0  # there was nothing


def test_env_has_no_token_and_no_outer_session(codex, monkeypatch):
    for name in (*OF_ANOTHER_SESSION, "EYEBALL_CHAT_TOKEN", "EYEBALL_REPLY_TOKEN", "CLAUDE_CONFIG_DIR"):
        monkeypatch.setenv(name, SECRET)
    monkeypatch.setenv("CODEX_HOME", "/somewhere")

    async def test():
        async with running(codex):
            return codex.started["env"]
    env = run(test())
    assert env["CODEX_HOME"] == "/somewhere" and env["PATH"] == os.environ["PATH"]
    assert SECRET not in env.values()
    assert not [name for name in env if name.startswith(("EYEBALL_", "CLAUDE")) or name == "AI_AGENT"]


# Calls


def test_answers_reach_their_calls(codex):
    codex.on("first")
    codex.on("second", {"result": {"of": "second"}}, {"result": {"of": "first"}, "to": "first"})

    async def test():
        async with running(codex) as server:
            return await asyncio.gather(server.call("first", {"a": 1}), server.call("second", {}))
    assert run(test()) == [{"of": "first"}, {"of": "second"}]
    assert {"id": 2, "method": "first", "params": {"a": 1}} in codex.received


def test_codex_saying_no_is_an_error_with_its_text_and_code(codex):
    codex.on("thread/resume", {"error": {"code": -32600, "message": "thread t1 already has an active writer"}})

    async def test():
        async with running(codex) as server:
            with pytest.raises(CodexError, match="^thread t1 already has an active writer$") as error:
                await server.call("thread/resume", {})
            return error.value.code
    assert run(test()) == -32600


@pytest.mark.parametrize("answer, meant", [('"result": null', {}), ('"result": []', None), ('"other": 1', None),
                                           ('"error": "no"', None)])
def test_an_odd_answer_is_never_taken_for_a_good_one(codex, answer, meant):
    codex.on("odd", {"raw": f'{{"id": 2, {answer}}}'})

    async def test():
        async with running(codex) as server:
            return await server.call("odd", {})
    if meant is not None:
        assert run(test()) == meant
    else:
        with pytest.raises(EyeballError):
            run(test())


def test_a_call_without_an_answer_fails_in_time_and_a_late_one_harms_nothing(codex):
    codex.on("slow")
    codex.on("next", {"result": {}, "to": "slow"}, {"result": {"ok": True}})

    async def test():
        async with running(codex) as server:
            with pytest.raises(EyeballError, match="^Codex did not answer in time.$"):
                await server.call("slow", {}, seconds=0.05)
            return await server.call("next", {})
    assert run(test()) == {"ok": True}


def test_calls_fail_when_the_program_ends(codex):
    codex.on("first")
    codex.on("second", {"exit": 1})
    heard = Heard()

    async def test():
        async with running(codex, heard) as server:
            async with asyncio.timeout(2):
                results = await asyncio.gather(server.call("first", {}), server.call("second", {}), return_exceptions=True)
                await heard.until(lambda heard: heard.gone)
                results += await asyncio.gather(server.call("third", {}), return_exceptions=True)
        return results
    assert [(type(error), str(error)) for error in run(test())] == [(EyeballError, "Codex has ended.")] * 3
    assert heard.gone == 1  # not again for the close() after it


def test_calls_fail_when_it_is_closed(codex):
    codex.on("first")

    async def test():
        async with running(codex) as server:
            call = asyncio.create_task(server.call("first", {}))
            await codex.gets("first")
            await server.close()
            with pytest.raises(EyeballError, match="^Codex has ended.$"):
                await call
    run(test())


# What Codex sends by itself


def test_a_line_of_five_megabytes_is_read(codex):
    codex.on("go", {"big": 5_000_000}, {"result": {}})
    heard = Heard()

    async def test():
        async with running(codex, heard) as server:
            await server.call("go", {})
    run(test())
    [(method, params)] = heard.all
    assert method == "big" and len(params["text"]) == 5_000_000


def test_a_line_may_come_in_parts(codex):
    heard = Heard()

    async def test():
        async with running(codex, heard):
            codex.play({"write": '{"method": "a", '})
            await asyncio.sleep(0.1)
            codex.play({"write": '"params": {"text": "è'}, {"write": '"}}\n{"method": "b"}\n{"meth'}, {"write": 'od": "c"}\n'})
            await heard.until(lambda heard: len(heard.all) == 3)
    run(test())
    assert heard.all == [("a", {"text": "è"}), ("b", {}), ("c", {})]


def test_all_comes_in_its_order(codex):
    lines = [{"send": request(n, "ask", n=n) if n % 3 == 0 else note("note", n=n)} for n in range(300)]
    codex.on("go", *lines, {"result": {}})
    heard = Heard(answer={})

    async def test():
        async with running(codex, heard) as server:
            await server.call("go", {})
    run(test())
    assert [params["n"] for _, params in heard.all] == list(range(300))


def test_the_last_words_of_a_program_that_ends_are_heard(codex):
    codex.on("go", *({"send": note("note", n=n)} for n in range(100)), {"result": {"ok": True}}, {"exit": 0})
    heard = Heard()

    async def test():
        async with running(codex, heard) as server:
            answer = await server.call("go", {})
            await heard.until(lambda heard: heard.gone)
            return answer
    assert run(test()) == {"ok": True} and len(heard.all) == 100


def test_a_request_waits_without_blocking_notes(codex):
    async def test():
        said = asyncio.Event()

        async def answer(params):
            await said.wait()
            return {"decision": "accept"}
        heard = Heard(answer)
        codex.on("other", {"result": {"ok": True}})
        async with running(codex, heard) as server:
            codex.play({"send": request(0, "approve", command="ls")}, {"send": note("meanwhile")})
            await heard.until(lambda heard: len(heard.all) == 2)
            assert await server.call("other", {}) == {"ok": True}
            assert not [line for line in codex.received if "result" in line]
            said.set()
            return await codex.gets(id=0)
    assert run(test()) == {"id": 0, "result": {"decision": "accept"}}


def answered(codex, heard):
    async def test():
        async with running(codex, heard):
            codex.play({"send": request("r1", "approve", command=SECRET)})
            return await codex.gets(id="r1")
    return run(test())


def test_an_unknown_request_gets_an_error(codex):
    answer = answered(codex, Heard(answer=None))
    assert answer == {"id": "r1", "error": {"code": -32601, "message": "Eyeball does not know this request."}}


@pytest.mark.parametrize("answer", [RuntimeError(SECRET), asyncio.CancelledError(), {"decision": object()}])
def test_a_handler_that_raises_is_an_error_for_codex(codex, caplog, answer):
    with caplog.at_level(logging.DEBUG):
        got = answered(codex, Heard(answer))
    assert got == {"id": "r1", "error": {"code": -32603, "message": "Eyeball could not answer this."}}
    assert SECRET not in caplog.text


def resolved(id):
    return {"send": note("serverRequest/resolved", threadId="t1", requestId=id)}


@pytest.mark.parametrize("id", [0, "r1"])
def test_a_request_resolved_elsewhere_is_taken_back(codex, caplog, id):
    async def test():
        taken_back = asyncio.Event()

        async def answer(params):
            try:
                await asyncio.Event().wait()
            finally:
                taken_back.set()
        heard = Heard(answer)
        async with running(codex, heard) as server:
            codex.play({"send": request(id, "approve")}, {"send": note("before")}, resolved(id), {"send": note("after")})
            await asyncio.wait_for(taken_back.wait(), 2)
            await heard.until(lambda heard: len(heard.all) == 4)
            with pytest.raises(CodexError):
                await server.call("no rule", {})  # an answer would have come before this
            assert not [line for line in codex.received if line.get("id") == id and "method" not in line]
        return heard.all
    assert run(test()) == [("approve", {}), ("before", {}),
                           ("serverRequest/resolved", {"threadId": "t1", "requestId": id}), ("after", {})]
    assert "could not be answered" not in caplog.text


def test_a_yes_after_it_was_resolved_is_not_sent(codex):
    async def test():
        async def answer(params):
            try:
                await asyncio.wait_for(asyncio.Event().wait(), 0.3)
            except (asyncio.CancelledError, TimeoutError):
                return {"decision": "accept"}
        heard = Heard(answer)
        async with running(codex, heard) as server:
            codex.play({"send": request(5, "approve")}, resolved(5))
            await heard.until(lambda heard: len(heard.all) == 2)
            await asyncio.sleep(0.4)
            with pytest.raises(CodexError):
                await server.call("no rule", {})
        assert not [line for line in codex.received if "result" in line]
    run(test())


@pytest.mark.parametrize("id, other", [(1, "1"), ("1", 1), (1, 2), (1, None), (1, [1])])
def test_only_the_very_request_is_taken_back(codex, id, other):
    async def test():
        said = asyncio.Event()

        async def answer(params):
            await said.wait()
            return {"decision": "accept"}
        heard = Heard(answer)
        async with running(codex, heard):
            codex.play({"send": request(id, "approve")}, resolved(other))
            await heard.until(lambda heard: len(heard.all) == 2)
            await asyncio.sleep(0.02)
            said.set()
            async with asyncio.timeout(2):
                while not [line for line in codex.received if "result" in line]:
                    await asyncio.sleep(0.01)
        return [line for line in codex.received if "result" in line]
    assert run(test()) == [{"id": id, "result": {"decision": "accept"}}]


def test_one_that_is_answered_already_stays_answered(codex):
    heard = Heard(answer={"decision": "accept"})

    async def test():
        async with running(codex, heard):
            codex.play({"send": request(3, "approve")})
            await codex.gets(id=3)
            codex.play(resolved(3), {"send": request(3, "approve")})  # its number may come again
            async with asyncio.timeout(2):
                while len(answers := [line for line in codex.received if "result" in line]) < 2:
                    await asyncio.sleep(0.01)
        return answers
    assert run(test()) == [{"id": 3, "result": {"decision": "accept"}}] * 2
    assert [method for method, _ in heard.all] == ["approve", "serverRequest/resolved", "approve"]


def test_a_note_that_cannot_be_taken_does_not_stop_the_reading(codex, caplog):
    codex.on("go", {"send": note("one")}, {"send": note("two")}, {"result": {}})
    seen = []

    def take(method, params):
        seen.append(method)
        raise RuntimeError(SECRET)

    async def test():
        async with running(codex, on_note=take) as server:
            await server.call("go", {})
    run(test())
    assert seen == ["one", "two"]
    assert "RuntimeError" in caplog.text and SECRET not in caplog.text


@pytest.mark.parametrize("line", [f'{{"method": "{SECRET}"', f'"{SECRET}"', f'["{SECRET}"]', SECRET, "",
                                  f'{{"id": [1], "result": "{SECRET}"}}', f'{{"method": ["{SECRET}"]}}',
                                  "[" * 200_000],
                         ids=["broken", "text", "list", "no-json", "empty", "odd-id", "odd-method", "deep"])
def test_a_line_that_cannot_be_read_is_passed_over(codex, caplog, line):
    codex.on("go", {"raw": line}, {"send": note("after")}, {"result": {}})
    heard = Heard()

    async def test():
        async with running(codex, heard) as server:
            await server.call("go", {})
    with caplog.at_level(logging.DEBUG):
        run(test())
    assert heard.all == [("after", {})]
    assert SECRET not in caplog.text


def test_nothing_of_a_line_is_logged(codex, caplog, capfd):
    codex.on("go", {"send": note("note", text=SECRET)}, {"raw": f'{{"broken": "{SECRET}'},
             {"send": request(7, SECRET, text=SECRET)}, {"error": {"code": 1, "message": SECRET}})
    codex.on("last", {"error": {"code": 1, "message": SECRET}}, {"write": SECRET}, {"exit": 3})
    heard = Heard()

    async def test():
        async with running(codex, heard) as server:
            for method in ("go", "last"):
                with pytest.raises(CodexError):
                    await server.call(method, {"text": SECRET})
            await heard.until(lambda heard: heard.gone)
    with caplog.at_level(logging.DEBUG):
        run(test())
    assert "could not be read" in caplog.text and "exit code 3" in caplog.text
    out = capfd.readouterr()
    assert SECRET not in caplog.text + out.out + out.err


class Unusual(BaseException):
    """Not an Exception, so asyncio would log it with the callback's arguments."""


@pytest.mark.parametrize("error", [asyncio.CancelledError(SECRET), Unusual(SECRET)], ids=["cancelled", "unusual"])
def test_whatever_a_note_raises_is_logged_without_the_line(codex, caplog, error):
    codex.on("go", {"send": note("one", text=SECRET)}, {"send": note("two", text=SECRET)}, {"result": {}})
    seen = []

    def take(method, params):
        seen.append(method)
        raise error

    async def test():
        async with running(codex, on_note=take) as server:
            await server.call("go", {}, seconds=2)
    with caplog.at_level(logging.DEBUG):
        run(test())
    assert seen == ["one", "two"]
    assert type(error).__name__ in caplog.text and SECRET not in caplog.text


def test_a_fault_of_our_own_is_logged_without_the_line(codex, caplog, monkeypatch):
    async def test():
        async with running(codex) as server:
            def fail(line):
                raise RuntimeError(SECRET)
            monkeypatch.setattr(server, "_take_line", fail)
            codex.play({"send": note("one", text=SECRET)})
            async with asyncio.timeout(2):
                while "RuntimeError" not in caplog.text:
                    await asyncio.sleep(0.01)
    with caplog.at_level(logging.DEBUG):
        run(test())
    assert SECRET not in caplog.text


# Ending


def test_close_ends_what_it_started(codex, tmp_path):
    codex.on("go", {"child": "child"}, {"result": {}})
    heard = Heard()

    async def test():
        async with running(codex, heard) as server:
            await server.call("go", {})
            pid = await number_in(tmp_path / "child")
            assert alive(pid)
            begun = time.monotonic()
            await server.close()
            assert time.monotonic() - begun < 3  # it went by itself
            assert heard.gone == 1 and not alive(codex.started["pid"])
            await ends(pid)
            await server.close()
    run(test())
    assert heard.gone == 1


def test_one_that_does_not_end_is_ended_by_force_with_its_group(tmp_path, impatient):
    codex = FakeCodex(tmp_path, ignores_end=True)
    codex.on("go", {"child": "child"}, {"result": {}})

    async def test():
        async with running(codex) as server:
            await server.call("go", {})
            await asyncio.gather(server.close(), server.close())
            assert not alive(codex.started["pid"])
            await ends(await number_in(tmp_path / "child"))
    run(test())


@pytest.mark.parametrize("by_itself", [True, False])
def test_what_holds_its_output_from_elsewhere_does_not_hold_the_end(codex, tmp_path, impatient, by_itself):
    codex.on("go", {"child": "child", "apart": True}, {"result": {}})
    heard = Heard()

    async def test():
        async with running(codex, heard) as server:
            await server.call("go", {})
            pid = await number_in(tmp_path / "child")
            try:
                if by_itself:
                    codex.play({"exit": 0})
                    await heard.until(lambda heard: heard.gone)
                else:
                    await asyncio.wait_for(server.close(), 3)
            finally:
                os.kill(pid, signal.SIGKILL)
    run(test())
    assert heard.gone == 1


def test_one_that_falls_silent_is_ended(tmp_path, impatient):
    codex = FakeCodex(tmp_path, ignores_end=True)
    codex.on("go", {"close_stdout": True})
    heard = Heard()

    async def test():
        async with running(codex, heard) as server:
            with pytest.raises(EyeballError, match="^Codex has ended.$"):
                await server.call("go", {})
            await heard.until(lambda heard: heard.gone)
            assert not alive(codex.started["pid"])
    run(test())


def test_an_open_request_is_taken_back_when_it_ends(codex):
    async def test():
        taken_back = asyncio.Event()

        async def answer(params):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                taken_back.set()
                return {"decision": "accept"}
        heard = Heard(answer)
        async with running(codex, heard):
            codex.play({"send": request(1, "approve")})
            await heard.until(lambda heard: heard.all)
            codex.play({"exit": 0})
            await asyncio.wait_for(taken_back.wait(), 3)
    run(test())
    assert not [line for line in codex.received if "result" in line]


def test_closing_during_the_start_leaves_nothing(codex):
    codex.on("initialize")

    async def test():
        server = make(codex)
        starting = asyncio.create_task(server.start())
        await asyncio.sleep(0)
        await server.close()
        with pytest.raises(EyeballError, match="^Codex has ended.$"):
            await starting
        assert not os.path.exists(os.path.join(codex_folder(codex), "started")) or not alive(codex.started["pid"])
    run(test())


def test_a_cancelled_start_leaves_nothing(codex):
    codex.on("initialize")

    async def test():
        starting = asyncio.create_task(make(codex).start())
        await codex.gets("initialize")
        starting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await starting
        assert not alive(codex.started["pid"])
    run(test())


def test_one_that_was_closed_does_not_start(codex):
    async def test():
        server = make(codex)
        await server.close()
        with pytest.raises(EyeballError, match="^Codex has ended.$"):
            await server.start()
        assert not os.path.exists(os.path.join(codex_folder(codex), "started"))
    run(test())


@pytest.mark.parametrize("by_itself", [True, False])
def test_gone_comes_after_the_failed_calls_and_the_handlers(codex, by_itself):
    codex.on("open")
    order = []

    async def test():
        async def answer(params):
            order.append("asked")
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0.05)  # cleaning up may take a moment
                order.append("handler ended")

        async def call(server):
            try:
                await server.call("open", {})
            except EyeballError:
                order.append("call failed")
        async with running(codex, Heard(answer), on_gone=lambda: order.append("gone")) as server:
            calling = asyncio.create_task(call(server))
            await codex.gets("open")
            codex.play({"send": request(1, "approve")})
            async with asyncio.timeout(2):
                while not order:
                    await asyncio.sleep(0.01)
                if by_itself:
                    codex.play({"exit": 0})
                    while "gone" not in order:
                        await asyncio.sleep(0.01)
                else:
                    await server.close()
            await calling
            await asyncio.sleep(0.1)
    run(test())
    assert order == ["asked", "call failed", "handler ended", "gone"]


@pytest.mark.parametrize("by_itself", [True, False])
def test_a_handler_that_never_gives_up_does_not_hold_the_end(codex, monkeypatch, by_itself):
    monkeypatch.setattr(codex_rpc, "_GIVE_UP_SECONDS", 0.2)
    refused_to_end = []

    async def test():
        done = asyncio.Event()

        async def answer(params):
            while not done.is_set():
                try:
                    await done.wait()
                except asyncio.CancelledError:
                    refused_to_end.append(True)
            return {"decision": "accept"}
        heard = Heard(answer)
        async with running(codex, heard) as server:
            codex.play({"send": request(1, "approve")})
            await heard.until(lambda heard: heard.all)
            try:
                async with asyncio.timeout(2):
                    if by_itself:
                        codex.play({"exit": 0})
                        await heard.until(lambda heard: heard.gone)
                    else:
                        await server.close()
                assert heard.gone == 1 and refused_to_end
            finally:
                done.set()
    run(test())
    assert not [line for line in codex.received if "result" in line]


def test_one_that_hears_nothing_any_more_is_ended(tmp_path, impatient):
    codex = FakeCodex(tmp_path, ignores_end=True)
    codex.on("open", {"close_stdin": True})
    heard = Heard()

    async def test():
        async with running(codex, heard) as server:
            with pytest.raises(EyeballError, match="^Codex has ended.$"):
                await server.call("open", {}, seconds=3)
            await heard.until(lambda heard: heard.gone)
            assert not alive(codex.started["pid"])
    run(test())
