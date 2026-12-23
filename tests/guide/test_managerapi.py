import socket

import pytest

from eyeball.access import DASHBOARD_HEADER
from eyeball.guide.managerapi import ApiError, ManagerApi

from .fakes import FakeManager, nothing_real  # noqa: F401

pytestmark = pytest.mark.usefixtures("nothing_real")


@pytest.fixture
def manager():
    with FakeManager() as fake:
        yield fake


def _refused(manager, *call):
    with pytest.raises(ApiError) as caught:
        ManagerApi(manager.port).call(*call)
    return caught.value


def test_a_call_sends_and_gives_json(manager):
    manager.answers["POST /api/repos"] = (201, {"slug": "my-app"})
    assert ManagerApi(manager.port).call(
        "POST", "/api/repos", {"path": "/srv/my-app"}) == {"slug": "my-app"}
    assert manager.requests == [("POST /api/repos", {"path": "/srv/my-app"})]
    assert manager.headers[0][DASHBOARD_HEADER.lower()]
    assert manager.headers[0]["content-type"] == "application/json"


def test_an_answer_without_a_body_is_empty(manager):
    manager.answers["DELETE /api/repos/my-app"] = (204, {})
    assert ManagerApi(manager.port).call("DELETE", "/api/repos/my-app") == {}
    assert manager.requests == [("DELETE /api/repos/my-app", None)]


def test_a_refusal_says_why(manager):
    body = {"detail": "open terminal sessions would end; confirm to go on", "sessions": 2}
    manager.answers["POST /api/repos/my-app/restart"] = (409, body)
    error = _refused(manager, "POST", "/api/repos/my-app/restart", {})
    assert (error.status, error.detail, error.body) == (409, body["detail"], body)
    assert str(error) == body["detail"]


@pytest.mark.parametrize("sent", [b"<h1>no</h1>", b"[1]", b"\xff", {"detail": None}])
def test_a_refusal_without_a_reason_is_still_one(manager, sent):
    manager.answers["GET /api/settings"] = (500, sent)
    error = _refused(manager, "GET", "/api/settings")
    assert error.status == 500 and "500" in error.detail


@pytest.mark.parametrize("sent", [b"<h1>hello</h1>", b"[1]"])
def test_another_program_on_the_port_is_said(manager, sent):
    manager.answers["GET /api/repos"] = (200, sent)
    error = _refused(manager, "GET", "/api/repos")
    assert str(manager.port) in error.detail and "manager" in error.detail


def test_a_redirect_is_not_followed(manager):
    manager.answers["GET /api/repos"] = (303, {})
    assert _refused(manager, "GET", "/api/repos").status == 303
    assert len(manager.requests) == 1


def test_no_manager_is_an_error_like_the_others(manager):
    with socket.socket() as taken:  # bound and not listening: it refuses
        taken.bind(("127.0.0.1", 0))
        with pytest.raises(ApiError, match="not answering") as caught:
            ManagerApi(taken.getsockname()[1]).call("GET", "/api/repos")
    assert (caught.value.status, caught.value.body) == (0, {})


def test_a_proxy_is_never_asked(manager, monkeypatch):
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    manager.answers["GET /api/repos"] = (200, {"repos": []})
    assert ManagerApi(manager.port).call("GET", "/api/repos") == {"repos": []}


def test_waiting_ends_when_the_list_is_as_wanted(manager):
    answers = iter([(502, {"detail": "not yet"}), (200, {"repos": []}), (200, {"repos": [1]})])
    manager.answers["GET /api/repos"] = lambda _: next(answers)
    assert ManagerApi(manager.port).wait_for(lambda listed: bool(listed["repos"]), 20) == {
        "repos": [1]}


def test_waiting_gives_up_but_asks_at_least_once(manager):
    manager.answers["GET /api/repos"] = (200, {"repos": []})
    assert ManagerApi(manager.port).wait_for(lambda listed: False, 0) is None
    assert len(manager.requests) == 1
