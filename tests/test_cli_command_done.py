import io
import json

import pytest

from eyeball import cli
from test_cli_reply import _Recorder, server  # noqa: F401  (fixture)

# Field names captured from a real `claude -p` run (Claude Code hooks):
# PostToolUse carries tool_response.{stdout,stderr}; PostToolUseFailure carries
# a top-level "error" string that starts "Exit code N\n".
SESSION = "9ff16ea8-620e-41ef-a827-ab4326ee3d6d"


def _success(command="echo hi", stdout="hi", stderr="", interrupted=False, **tool_input):
    return json.dumps({
        "session_id": SESSION, "hook_event_name": "PostToolUse", "tool_name": "Bash",
        "tool_input": {"command": command, "description": "x", **tool_input},
        "tool_response": {"stdout": stdout, "stderr": stderr, "interrupted": interrupted},
    })


def _failure(error="Exit code 2\nls: cannot access '/x': No such file or directory",
             command="ls /x", tool_name="Bash"):
    return json.dumps({
        "session_id": SESSION, "hook_event_name": "PostToolUseFailure", "tool_name": tool_name,
        "tool_input": {"command": command, "description": "x"}, "error": error, "is_interrupt": False,
    })


def _env(url):
    return {"EYEBALL_TERMINAL_SESSION": "abc", "EYEBALL_REPLY_URL": f"{url}/api/terminal/sessions/abc/replies",
            "EYEBALL_REPLY_TOKEN": "tok"}


def _body():
    (path, headers, body), = _Recorder.received
    assert path == "/api/terminal/sessions/abc/commands/outcome"
    assert {k.lower(): v for k, v in headers.items()}["x-eyeball-reply-token"] == "tok"
    return json.loads(body)


def test_success_posts_ok_zero(server):  # noqa: F811
    cli._send_command_done(_success(stdout="hi", stderr="err"), _env(server))
    assert _body() == {"conversation_id": SESSION, "command": "echo hi", "state": "ok",
                       "exit_code": 0, "output": "hi\nerr"}


def test_output_joins_with_newline_only_when_both_present(server):  # noqa: F811
    cli._send_command_done(_success(stdout="", stderr="err"), _env(server))
    assert _body()["output"] == "err"


def test_output_is_cut_to_one_mib_on_a_utf8_boundary(server):  # noqa: F811
    cli._send_command_done(_success(stdout="é" * (1024 * 1024)), _env(server))
    output = _body()["output"]
    assert len(output.encode()) == 1024 * 1024  # 2-byte chars: the cut lands on a boundary


def test_an_interrupted_call_is_failed_without_a_code(server):  # noqa: F811
    # Finding 3: PostToolUse fires for a call the user interrupted too; its
    # output is real but nothing exited 0.
    cli._send_command_done(_success(stdout="partial", interrupted=True), _env(server))
    body = _body()
    assert (body["state"], body["exit_code"], body["output"]) == ("failed", None, "partial")


def test_failure_parses_exit_code(server):  # noqa: F811
    cli._send_command_done(_failure(), _env(server))
    body = _body()
    assert (body["state"], body["exit_code"], body["command"]) == ("failed", 2, "ls /x")
    assert body["output"] == "ls: cannot access '/x': No such file or directory"


def test_failure_without_code_posts_none(server):  # noqa: F811
    cli._send_command_done(_failure(error="Command interrupted"), _env(server))
    body = _body()
    assert (body["state"], body["exit_code"]) == ("failed", None)
    assert body["output"] == "Command interrupted"


def test_background_sends_nothing(server):  # noqa: F811
    cli._send_command_done(_success(run_in_background=True), _env(server))
    assert _Recorder.received == []


@pytest.mark.parametrize("stdin", [_failure(tool_name="Read"), "", "{{{", "[]",
                                   json.dumps({"tool_name": "Bash", "tool_input": {}})])
def test_other_tools_and_junk_send_nothing(server, stdin):  # noqa: F811
    cli._send_command_done(stdin, _env(server))
    assert _Recorder.received == []


@pytest.mark.parametrize("drop", ["EYEBALL_TERMINAL_SESSION", "EYEBALL_REPLY_URL", "EYEBALL_REPLY_TOKEN"])
def test_outside_eyeball_sends_nothing(server, drop):  # noqa: F811
    env = _env(server)
    del env[drop]
    cli._send_command_done(_success(), env)
    assert _Recorder.received == []


def test_never_raises_and_prints_nothing(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(_success()))
    monkeypatch.setenv("EYEBALL_TERMINAL_SESSION", "abc")
    monkeypatch.setenv("EYEBALL_REPLY_TOKEN", "tok")
    monkeypatch.setenv("EYEBALL_REPLY_URL", "http://127.0.0.1:9/replies")  # nothing listens: server down
    assert cli.main(["command-done"]) == 0
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""
