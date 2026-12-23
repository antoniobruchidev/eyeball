import base64
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from eyeball import api, cli, config, pairall, store
from eyeball.hostservers import Entry

A = Entry("alpha", 7400, 11)
B = Entry("beta", 7402, 12)


def body(token, pair="P", hosts=("devbox.ts.net", "192.168.1.5"), secure=True, port=7400):
    b = {"hosts": list(hosts), "port": port, "secure": secure, "token": token}
    if pair is not None:
        b["pair"] = pair
    return b


def fake(responses):
    def fetch(port):
        r = responses[port]
        if isinstance(r, BaseException):
            raise r
        return r
    return fetch


def test_collect_packs_each_server():
    result = pairall.collect(
        [A, B],
        fake({7400: (200, body("TA", "PA")), 7402: (200, body("TB", "PB", port=7402))}),
    )
    assert result["host"] == "devbox.ts.net"
    assert result["skipped"] == []
    assert result["servers"] == [
        {"repo": "alpha", "port": 7400, "secure": True, "token": "TA", "pair": "PA"},
        {"repo": "beta", "port": 7402, "secure": True, "token": "TB", "pair": "PB"},
    ]


def test_collect_skips_loopback_only():
    result = pairall.collect([A], fake({7400: (409, {"detail": "x"})}))
    assert result["servers"] == []
    assert result["skipped"] == [
        {"repo": "alpha", "port": 7400, "reason": "listens on this machine only"}
    ]


def test_collect_skips_without_device_gate():
    result = pairall.collect([A], fake({7400: (200, body("TA", pair=None))}))
    assert result["skipped"] == [
        {"repo": "alpha", "port": 7400, "reason": "device approval is off"}
    ]


def test_collect_skips_unreachable_sibling():
    result = pairall.collect(
        [A, B], fake({7400: TimeoutError(), 7402: (200, body("TB", "PB"))})
    )
    assert [s["repo"] for s in result["servers"]] == ["beta"]
    assert result["skipped"] == [{"repo": "alpha", "port": 7400, "reason": "not answering"}]
    assert result["host"] == "devbox.ts.net"


def test_collect_other_status_is_not_answering():
    result = pairall.collect([A], fake({7400: (500, {})}))
    assert result["skipped"][0]["reason"] == "not answering"


def test_collect_without_common_host_reports_none():
    result = pairall.collect(
        [A, B],
        fake({
            7400: (200, body("TA", hosts=("a.ts.net",))),
            7402: (200, body("TB", hosts=("b.ts.net",))),
        }),
    )
    assert result["host"] is None and len(result["servers"]) == 2


def test_collect_picks_first_common_name_of_first_server():
    result = pairall.collect(
        [A, B],
        fake({
            7400: (200, body("TA", hosts=("only-a", "shared", "also"))),
            7402: (200, body("TB", hosts=("also", "shared"))),
        }),
    )
    assert result["host"] == "shared"


@pytest.mark.parametrize("address", ["100.64.0.7", None])
def test_servers_on_tailscale_share_its_name(tmp_path, monkeypatch, address):
    monkeypatch.setattr(cli, "tailscale_address", lambda: address)
    clients = {}
    for entry in (A, B):
        d = tmp_path / entry.repo / ".eyeball"
        d.mkdir(parents=True)
        store.init_db(config.db_path(d))
        app = api.create_app(
            d, remote_token="T" * 43, live_ports=(entry.port, entry.port + 1), host_guard=True,
            bind_host="tailscale", allowed_hosts=["my-box.example.ts.net"])
        clients[entry.port] = TestClient(
            app, base_url=f"http://127.0.0.1:{entry.port}", client=("127.0.0.1", 1))

    def fetch(port):
        answer = clients[port].get("/api/phone-link", headers={api.DASHBOARD_HEADER: "1"})
        return answer.status_code, {"pair": "P", **answer.json()}

    result = pairall.collect([A, B], fetch)
    assert result["host"] == "my-box.example.ts.net" and result["skipped"] == []
    assert [s["port"] for s in result["servers"]] == [7400, 7402]
    assert pairall.link(result).count("my-box.example.ts.net") == 1


def test_collect_explicit_host_wins():
    result = pairall.collect(
        [A], fake({7400: (200, body("TA"))}), host="box.example"
    )
    assert result["host"] == "box.example"


def test_link_round_trips():
    result = pairall.collect(
        [A, B],
        fake({7400: (200, body("TA", "PA")), 7402: (200, body("TB", "PB"))}),
    )
    url = pairall.link(result)
    parts = urlsplit(url)
    assert parts.scheme == "eyeball" and parts.netloc == "connect"
    q = parse_qs(parts.query)
    assert q["host"] == ["devbox.ts.net"]
    raw = q["all"][0]
    assert "=" not in raw
    decoded = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    assert json.loads(decoded) == result["servers"]


@pytest.mark.parametrize("host", ["my-box.example.ts.net", "100.64.0.7", "fd7a::1"])
def test_the_computer_link_names_the_manager_and_no_repo(host):
    url = pairall.computer_link(host, 7307, True, "T-1_x", "P-1_x")
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc) == ("eyeball", "connect")
    q = parse_qs(parts.query)
    assert set(q) == {"host", "manager"} and q["host"] == [host]
    [raw] = q["manager"]
    assert not set(raw) & set("+/=")
    assert json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))) == {
        "port": 7307, "secure": True, "token": "T-1_x", "pair": "P-1_x"}


def test_loopback_fetch_sends_dashboard_header(monkeypatch):
    seen = {}

    class Resp:
        status = 200

        def read(self):
            return b'{"ok": 1}'

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_open(request, timeout):
        seen["url"] = request.full_url
        seen["headers"] = dict(request.header_items())
        seen["timeout"] = timeout
        return Resp()

    monkeypatch.setattr(pairall._OPENER, "open", fake_open)
    assert pairall.loopback_fetch(7400) == (200, {"ok": 1})
    assert seen["url"] == "http://127.0.0.1:7400/api/phone-link"
    assert any(k.lower() == "x-eyeball-dashboard" for k in seen["headers"])
    assert seen["timeout"] == 5.0


def test_collect_skips_non_string_token_or_pair():
    result = pairall.collect(
        [A, B, Entry("gamma", 7404, 13)],
        fake({
            7400: (200, body(None, "PA")),
            7402: (200, body("TB", pair=123)),
            7404: (200, body("TC", "PC")),
        }),
    )
    assert [s["repo"] for s in result["servers"]] == ["gamma"]
    assert result["skipped"] == [
        {"repo": "alpha", "port": 7400, "reason": "not answering"},
        {"repo": "beta", "port": 7402, "reason": "not answering"},
    ]
