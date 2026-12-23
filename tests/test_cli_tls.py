import argparse
import json
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

from eyeball import api, cli, config, remoteauth, store, termlock
from eyeball.machine import Machine
from eyeball.machinegate import MachineGate


def _args(**overrides):
    values = dict(host="0.0.0.0", tls_cert=None, tls_key=None, allowed_host=["box.tail.ts.net"],
                  managed=None)
    values.update(overrides)
    return argparse.Namespace(**values)


@pytest.fixture
def files(tmp_path):
    cert, key = tmp_path / "c.crt", tmp_path / "c.key"
    cert.write_text("cert")
    key.write_text("key")
    return str(cert), str(key)


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    return d


def test_no_tls_is_none(eyeball_dir):
    assert cli._tls_files(_args(), eyeball_dir) is None


def test_flags_give_the_pair(eyeball_dir, files):
    assert cli._tls_files(_args(tls_cert=files[0], tls_key=files[1]), eyeball_dir) == files


def test_config_file_gives_the_pair_and_flags_win(eyeball_dir, files, tmp_path):
    (eyeball_dir / "config.json").write_text(json.dumps({"tls_cert": "/nope.crt", "tls_key": files[1]}))
    assert cli._tls_files(_args(tls_cert=files[0]), eyeball_dir) == files


def test_home_is_expanded(eyeball_dir, files, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli._tls_files(_args(tls_cert="~/c.crt", tls_key="~/c.key"), eyeball_dir) == files


@pytest.mark.parametrize("overrides,match", [
    (dict(tls_cert="CERT"), "both"),
    (dict(tls_cert="CERT", tls_key="/missing.key"), "cannot read"),
    (dict(tls_cert="CERT", tls_key="KEY", host="127.0.0.1"), "non-loopback"),
    (dict(tls_cert="CERT", tls_key="KEY", allowed_host=None), "--allowed-host"),
])
def test_bad_tls_settings_are_refused(eyeball_dir, files, overrides, match):
    resolved = {k: {"CERT": files[0], "KEY": files[1]}.get(v, v) for k, v in overrides.items()}
    with pytest.raises(ValueError, match=match):
        cli._tls_files(_args(**resolved), eyeball_dir)


def test_tls_address(monkeypatch):
    monkeypatch.setattr(cli, "_tailnet_address", lambda: "100.1.2.3")
    assert cli._tls_address("0.0.0.0") == "100.1.2.3"
    assert cli._tls_address("192.168.1.5") == "192.168.1.5"
    monkeypatch.setattr(cli, "_tailnet_address", lambda: None)
    with pytest.raises(ValueError, match="--host"):
        cli._tls_address("0.0.0.0")


def test_tls_on_tailscale_has_no_address_at_the_start(monkeypatch):
    # follow_tailnet adds the https side; a start never waits or fails for it.
    monkeypatch.setattr(cli, "tailscale_address", lambda: None)
    assert cli._tls_address(cli.TAILSCALE) is None


def test_listeners_without_tls_are_the_old_pair():
    assert cli._listeners("0.0.0.0", 7317, 7318, None) == [
        cli.Listener("dashboard", "0.0.0.0", 7317, False),
        cli.Listener("previews", "0.0.0.0", 7318, False),
    ]


def test_listeners_with_tls_add_loopback_http():
    assert cli._listeners("0.0.0.0", 7317, 7318, "100.1.2.3") == [
        cli.Listener("dashboard", "100.1.2.3", 7317, True),
        cli.Listener("dashboard", "127.0.0.1", 7317, False),
        cli.Listener("previews", "100.1.2.3", 7318, True),
        cli.Listener("previews", "127.0.0.1", 7318, False),
    ]


def test_uvicorn_kwargs_carry_the_cert_and_run_the_lifespan_once():
    tls = ("/c.crt", "/c.key")
    https = cli._uvicorn_config_kwargs(cli.Listener("dashboard", "100.1.2.3", 7317, True), tls)
    loop = cli._uvicorn_config_kwargs(cli.Listener("dashboard", "127.0.0.1", 7317, False), tls)
    plain = cli._uvicorn_config_kwargs(cli.Listener("dashboard", "0.0.0.0", 7317, False), None)
    assert https["ssl_certfile"] == "/c.crt" and https["ssl_keyfile"] == "/c.key"
    assert "lifespan" not in https
    # The same app object is served twice in TLS mode; its lifespan (which
    # closes terminals and the voice worker) must run exactly once.
    assert loop["lifespan"] == "off" and "ssl_certfile" not in loop
    assert plain == {"host": "0.0.0.0", "port": 7317, "log_level": "warning"}


def test_login_lines_follow_the_scheme():
    lines = cli._login_lines("box.tail.ts.net", 7317, "tok", None, None, scheme="https")
    assert lines == ["remote login:        https://box.tail.ts.net:7317/login?token=tok"]


def _lan_address():
    """A non-loopback IPv4 of this machine, or None."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))  # TEST-NET-1: nothing is sent
            address = probe.getsockname()[0]
        except OSError:
            return None
    return None if address.startswith("127.") else address


def _free_port(host):
    with socket.socket() as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def _is_up(port):
    """Whether the dashboard answers on loopback. Until serve has bound the
    port, another test's server may hold it for a moment: its 404 is an open
    response, and left unclosed it fails whatever test runs next."""
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/api/config", timeout=1).close()
        return True
    except urllib.error.HTTPError as answer:
        answer.close()
        return False
    except OSError:
        return False


def _start_tls_serve(tmp_path):
    """A real `eyeball serve` in TLS mode, answering on loopback http.

    Returns (proc, address, port, preview_port, cert, eyeball_dir). The
    caller owns proc: terminate (or signal) and communicate() it in finally.
    """
    if shutil.which("openssl") is None:
        pytest.skip("needs openssl")
    address = _lan_address()
    if address is None:
        pytest.skip("no non-loopback IPv4 address")
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    cert, key = tmp_path / "c.crt", tmp_path / "c.key"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
         "-out", str(cert), "-days", "1", "-subj", "/CN=eyeball-test",
         "-addext", f"subjectAltName=IP:{address}"],
        check=True, capture_output=True,
    )
    port = _free_port(address)
    preview_port = _free_port(address)
    proc = subprocess.Popen(
        [sys.executable, "-m", "eyeball.cli", "serve", "--no-window",
         "--host", address, "--allowed-host", "eyeball-test",
         "--tls-cert", str(cert), "--tls-key", str(key),
         "--port", str(port), "--preview-port", str(preview_port)],
        cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.monotonic() + 15
        while not _is_up(port):
            if time.monotonic() > deadline or proc.poll() is not None:
                raise AssertionError(proc.stderr.read() if proc.poll() is not None else "timeout")
            time.sleep(0.1)
    except BaseException:
        proc.terminate()
        proc.communicate(timeout=15)
        raise
    return proc, address, port, preview_port, cert, d


def test_tls_serves_https_with_the_token_and_loopback_http_as_owner(tmp_path):
    proc, address, port, preview_port, cert, d = _start_tls_serve(tmp_path)
    try:
        context = ssl.create_default_context(cafile=str(cert))
        https = f"https://{address}:{port}/api/config"
        # Loopback http: the owner, no token.
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/config", timeout=5) as r:
            assert json.loads(r.read())["role"] == "owner"
        # https from a non-loopback address: the token is required.
        no_redirect = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context),
            type("NoRedirect", (urllib.request.HTTPRedirectHandler,),
                 {"redirect_request": lambda *a, **k: None}),
        )
        with pytest.raises(urllib.error.HTTPError) as refused:
            no_redirect.open(https, timeout=5)
        assert refused.value.code == 303
        # An unclosed TLS connection holds serve's shutdown for asyncio's
        # 30 s SSL close_notify wait, past the communicate() timeout below.
        refused.value.close()
        token = (termlock.config_dir() / "remote_token").read_text().strip()
        # The token alone is not enough: serve always gates devices, so the
        # first visit waits and is handed a device secret.
        request = urllib.request.Request(https, headers={"cookie": f"{remoteauth.COOKIE}={token}"})
        with pytest.raises(urllib.error.HTTPError) as waiting:
            urllib.request.urlopen(request, context=context, timeout=5)
        assert waiting.value.code == 403
        secret = waiting.value.headers["x-eyeball-device"]
        assert "Secure" in waiting.value.headers["set-cookie"]
        waiting.value.close()
        gate = MachineGate(Machine(), config.db_path(d))
        gate.allow(gate.list()[0]["id"], "Test laptop")
        both = {"cookie": f"{remoteauth.COOKIE}={token}; {remoteauth.DEVICE_COOKIE}={secret}"}
        request = urllib.request.Request(https, headers=both)
        with urllib.request.urlopen(request, context=context, timeout=5) as r:
            assert json.loads(r.read())["role"] == "owner"
        # Previews answer over https too.
        with pytest.raises(urllib.error.HTTPError) as missing:
            urllib.request.urlopen(
                urllib.request.Request(f"https://{address}:{preview_port}/p/999/1",
                                       headers=both),
                context=context, timeout=5)
        assert missing.value.code == 404
        missing.value.close()
    finally:
        proc.terminate()
        proc.communicate(timeout=15)


def test_tls_ctrl_c_shuts_down_cleanly(tmp_path):
    # Four servers in TLS mode. A SIGINT cascades through their nested
    # handlers while run_all asks the survivors to exit; a server that
    # already had should_exit set must not read the cascaded SIGINT as a
    # second Ctrl+C and force-exit past the app's lifespan shutdown (which
    # closes terminals and the voice worker), logging a CancelledError.
    proc, *_ = _start_tls_serve(tmp_path)
    try:
        proc.send_signal(signal.SIGINT)
        _, stderr = proc.communicate(timeout=15)
    finally:
        if proc.returncode is None:
            proc.kill()
            proc.communicate(timeout=15)
    assert proc.returncode == 0
    assert "Traceback" not in stderr and "ERROR" not in stderr, stderr


def test_the_owned_window_dials_loopback_over_http_in_tls_mode():
    assert cli._window_url("0.0.0.0", 7317, tls=True) == "http://127.0.0.1:7317"


def test_the_owned_window_dials_the_bind_host_without_tls():
    assert cli._window_url("127.0.0.1", 7317, tls=False) == "http://127.0.0.1:7317"
    assert cli._window_url("::1", 7317, tls=False) == "http://::1:7317"


def test_the_printed_urls_are_https_in_tls_mode_and_http_otherwise():
    assert cli._serve_url_lines(True, "box.tail.ts.net", 7317, 7318) == [
        "Eyeball dashboard on https://box.tail.ts.net:7317",
        "Previews served on   https://box.tail.ts.net:7318",
    ]
    assert cli._serve_url_lines(False, "127.0.0.1", 7317, 7318) == [
        "Eyeball dashboard on http://127.0.0.1:7317",
        "Previews served on   http://127.0.0.1:7318",
    ]


def test_phone_link_read_over_loopback_says_secure_with_the_tls_flag(tmp_path):
    # The certificate came from --tls-cert, not config.json, and the
    # dashboard is read over the plain loopback listener: the hosts handed
    # to the phone only speak https all the same.
    proc, address, port, preview_port, cert, d = _start_tls_serve(tmp_path)
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/phone-link",
            headers={api.DASHBOARD_HEADER: "1"},
        )
        with urllib.request.urlopen(request, timeout=5) as r:
            body = json.loads(r.read())
        assert body["secure"] is True
    finally:
        proc.terminate()
        proc.communicate(timeout=40)


def test_tls_on_tailscale_is_https_there_and_plain_http_here(tmp_path):
    if shutil.which("openssl") is None:
        pytest.skip("needs openssl")
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    cert, key = tmp_path / "c.crt", tmp_path / "c.key"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
         "-out", str(cert), "-days", "1", "-subj", "/CN=eyeball-test",
         "-addext", "subjectAltName=IP:127.0.0.2"],
        check=True, capture_output=True,
    )
    port, preview_port = _free_port("127.0.0.1"), _free_port("127.0.0.1")
    program = ("import sys; from eyeball import cli; "
               "cli.tailscale_address = lambda: '127.0.0.2'; sys.exit(cli.main(sys.argv[1:]))")
    proc = subprocess.Popen(
        [sys.executable, "-c", program, "serve", "--no-window",
         "--host", "tailscale", "--allowed-host", "eyeball-test",
         "--tls-cert", str(cert), "--tls-key", str(key),
         "--port", str(port), "--preview-port", str(preview_port)],
        cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    context = ssl.create_default_context(cafile=str(cert))

    def status(url):
        deadline = time.monotonic() + 15
        while True:
            try:
                with urllib.request.urlopen(url, context=context, timeout=5) as r:
                    return r.status
            except urllib.error.HTTPError as answer:
                answer.close()
                return answer.code
            except urllib.error.URLError as exc:
                if not isinstance(exc.reason, ConnectionRefusedError) or time.monotonic() > deadline:
                    raise
                time.sleep(0.05)

    try:
        assert status(f"http://127.0.0.1:{port}/api/config") == 200
        assert status(f"https://127.0.0.2:{port}/api/config") == 200
        assert status(f"https://127.0.0.2:{preview_port}/p/999/1") == 404
        proc.send_signal(signal.SIGINT)
        out, err = proc.communicate(timeout=15)
    finally:
        with proc:  # which closes its pipes
            proc.kill()
    assert proc.returncode == 0
    assert "Traceback" not in err and "ERROR" not in err, err
    assert f"Eyeball dashboard on https://eyeball-test:{port}" in out
    assert "on this computer and over Tailscale (eyeball-test)" in out
