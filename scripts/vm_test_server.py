"""Runs in the virtual machine of scripts/vm-test.sh, and stands in for GitHub and antoniobruchi.dev there: it
gives out the releases that vm-test.sh made, and fetches anything else on github.com from there. It also
passes on what uv downloads, and keeps those files for the next machine: some lines are slow.

In /srv/release, `current` holds the version whose script the site has now. While `slow` is there, files whose
address contains its text come slowly. Requests are listed in `requests.log`."""
import hashlib
import http.client
import http.server
import json
import os
import socket
import ssl
import tempfile
import time
from pathlib import Path

HERE = Path("/srv/release")
RELEASES = "/antoniobruchidev/eyeball/releases/download/"
SCRIPT = "/install/eyeball.sh"
NOT_PASSED_ON = {"connection", "transfer-encoding", "keep-alive", "host"}
KEPT = {"releases.astral.sh", "files.pythonhosted.org"}  # an address there always means the same file


def text_of(name: str) -> str:
    try:
        return (HERE / name).read_text().strip()
    except FileNotFoundError:
        return ""


def fetch(host: str, method: str, path: str, headers: dict, body: bytes | None) -> http.client.HTTPResponse:
    """From the real one, whose address was looked up before this took its name."""
    connection = http.client.HTTPSConnection(host, timeout=60)
    plain = socket.create_connection((json.loads(text_of("addresses"))[host], 443), timeout=60)
    connection.sock = ssl.create_default_context().wrap_socket(plain, server_hostname=host)
    connection.request(method, path, body, headers)
    return connection.getresponse()


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        host = self.headers.get("Host", "")
        with (HERE / "requests.log").open("a") as log:
            log.write(f"{self.command} https://{host}{self.path}\n")
        if host == "antoniobruchi.dev":
            version = text_of("current") or "0.2.0"
            self.send_file(HERE / "served" / f"v{version}" / "install.sh" if self.path == SCRIPT else None)
        elif host == "github.com" and self.path.startswith(RELEASES):
            file = (HERE / "served" / self.path.removeprefix(RELEASES)).resolve()
            self.send_file(file if file.is_relative_to(HERE / "served") else None)
        elif host in KEPT and self.command == "GET" and "Range" not in self.headers:
            kept = HERE / "kept" / hashlib.sha256(f"{host}{self.path}".encode()).hexdigest()
            if kept.is_file():
                self.send_file(kept)
            else:
                self.pass_on(host, kept)
        else:
            self.pass_on(host)

    do_HEAD = do_POST = do_GET

    def send_file(self, file: Path | None) -> None:
        if file is None or not file.is_file():
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(file.stat().st_size))
        self.end_headers()
        if self.command == "HEAD":
            return
        slow = text_of("slow")
        slow = bool(slow) and slow in self.path
        with file.open("rb") as source:
            while data := source.read(2000 if slow else 1 << 20):
                self.wfile.write(data)
                if slow:
                    time.sleep(0.1)

    def pass_on(self, host: str, keep: Path | None = None) -> None:
        size = int(self.headers.get("Content-Length") or 0)
        headers = {name: value for name, value in self.headers.items() if name.lower() not in NOT_PASSED_ON}
        if keep:
            headers = {name: value for name, value in headers.items() if name.lower() != "accept-encoding"}
        answer = fetch(host, self.command, self.path, headers, self.rfile.read(size) if size else None)
        self.send_response(answer.status)
        for name, value in answer.getheaders():
            if name.lower() not in NOT_PASSED_ON:
                self.send_header(name, value)
        self.end_headers()  # this speaks HTTP/1.0: the end of the connection is the end of the answer
        if not keep or answer.status != 200 or not answer.headers.get("Content-Length"):
            while data := answer.read1(65536):
                self.wfile.write(data)
            return
        keep.parent.mkdir(exist_ok=True)
        wanted, got = int(answer.headers["Content-Length"]), 0
        with tempfile.NamedTemporaryFile(dir=keep.parent, prefix=".part-") as part:
            while data := answer.read1(65536):
                self.wfile.write(data)  # ends this when the other side has gone
                part.write(data)
                got += len(data)
            part.flush()
            if got == wanted and not keep.exists():
                os.link(part.name, keep)

    def log_message(self, *_) -> None:
        pass


if __name__ == "__main__":
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 443), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(HERE / "cert.pem", HERE / "key.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    server.serve_forever()
