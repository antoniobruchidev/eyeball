"""Checking the address settings a server is to listen with.

Asked before they are saved and again before they are used. Every refusal is
a sentence for the owner, who may be about to lose the page that shows it.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import ssl

from . import cli
from .errors import ValidationError
from .repobook import Network

# X509_V_ERR_* in OpenSSL's x509_vfy.h.
_NOT_YET_VALID, _EXPIRED = 9, 10
_WRONG_NAME = (62, 64)  # a name, an address
_ROUNDS = 10  # more than any handshake takes
_NAME = re.compile(r"[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*")


def check(n: Network) -> None:
    """ValidationError, with the reason, unless a server can use `n` now."""
    _check_host(n.host)
    for name in n.allowed_hosts:
        _check_name(name)
    if n.tls_cert or n.tls_key:
        _check_tls(n)
    if not (cli._is_loopback(n.host) or cli._is_wildcard(n.host)):
        _check_present(n.host)


def tls_files(n: Network) -> tuple[str, str] | None:
    """The certificate and key files, or None for plain http."""
    if not (n.tls_cert and n.tls_key):
        return None
    return os.path.expanduser(n.tls_cert), os.path.expanduser(n.tls_key)


def listening_socket(host: str, port: int) -> socket.socket:
    """A socket that listens there, as uvicorn's own would; OSError if it
    cannot. `host` is an IP address."""
    v6 = ":" in host
    sock = socket.socket(socket.AF_INET6 if v6 else socket.AF_INET, socket.SOCK_STREAM)
    try:
        # Else the port stays taken for a minute after a restart.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if v6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        sock.bind((host, port))
        sock.listen()
        sock.setblocking(False)
    except BaseException:
        sock.close()
        raise
    return sock


# -- the parts -------------------------------------------------------------


def _check_host(host: str) -> None:
    if host == "localhost":
        return
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # A name can mean this computer only, or change, without a word here.
        raise ValidationError(
            f"{host!r} is not an address to listen on: give an IP address, or "
            "0.0.0.0 for every address of this machine"
        ) from None
    # Whoever compares hosts compares text.
    if str(address) != host:
        raise ValidationError(f"write the address {host} as {address}")
    if address.is_loopback and not cli._is_loopback(host):
        raise ValidationError("use 127.0.0.1 to listen on this computer only")
    if address.is_multicast or host == "255.255.255.255":
        raise ValidationError(f"{host} is not the address of one machine")


def _check_name(name: str) -> None:
    if "*" in name:
        raise ValidationError(f"{name!r}: allowed names must be exact, without *")
    try:
        ipaddress.ip_address(name)
        return
    except ValueError:
        pass
    if not _NAME.fullmatch(name):
        raise ValidationError(
            f"{name!r} is not a host name: give the name alone, such as "
            "my-box.example.ts.net, without http:// or a port"
        )


def _check_present(host: str) -> None:
    try:
        listening_socket(host, 0).close()
    except OSError:
        raise ValidationError(f"this machine does not have the address {host}") from None


def _check_tls(n: Network) -> None:
    if not (n.tls_cert and n.tls_key):
        raise ValidationError("https needs both a certificate file and a key file")
    if cli._is_loopback(n.host):
        raise ValidationError(
            "https is for other devices: this address is reached from this computer only"
        )
    if not n.allowed_hosts:
        raise ValidationError("https needs the name on the certificate as the first allowed name")
    if cli._is_wildcard(n.host) and cli._tailnet_address() is None:
        raise ValidationError(
            "https needs one address to listen on: this machine has no Tailscale "
            "address now, so give the address itself"
        )
    cert, key = tls_files(n)
    for what, path in (("certificate", cert), ("key", key)):
        if not os.path.isabs(path):  # each server runs in a folder of its own
            raise ValidationError(f"give the full path of the {what} file, not {path!r}")
        try:
            with open(path, "rb") as file:
                file.read(1)
        except (OSError, ValueError) as exc:
            reason = getattr(exc, "strerror", None) or "not a usable path"
            raise ValidationError(f"cannot read the {what} file {path}: {reason}") from None
    _check_certificate(cert, key, n.allowed_hosts[0])


def _check_certificate(cert: str, key: str, name: str) -> None:
    """That a client that trusts `cert` accepts it for `name`, by doing the
    handshake in memory. Who signed it is not asked: only the phone knows
    whom it trusts."""
    asked = []

    def passphrase() -> str:  # without it, OpenSSL asks on the terminal
        asked.append(True)
        return ""

    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    client_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        client_context.load_verify_locations(cafile=cert)
    except (ssl.SSLError, OSError):
        raise ValidationError(f"{cert} is not a usable certificate") from None
    try:
        server_context.load_cert_chain(cert, key, password=passphrase)
    except (ssl.SSLError, OSError, ValueError) as exc:
        if asked:
            why = f"the key {key} has a passphrase; a server cannot type it"
        elif getattr(exc, "reason", None) == "KEY_VALUES_MISMATCH":
            why = f"the key {key} does not belong to the certificate {cert}"
        else:
            why = f"{cert} and {key} are not a usable certificate and key"
        raise ValidationError(why) from None
    client_context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    try:
        _handshake(server_context, client_context, name)
    except ssl.SSLCertVerificationError as exc:
        if exc.verify_code == _EXPIRED:
            why = f"the certificate {cert} has expired"
        elif exc.verify_code == _NOT_YET_VALID:
            why = f"the certificate {cert} is not valid yet"
        elif exc.verify_code in _WRONG_NAME:
            why = f"the certificate {cert} is not for the name {name}"
        else:
            why = f"browsers would refuse the certificate {cert}: {exc.verify_message}"
        raise ValidationError(why) from None
    except (ssl.SSLError, ValueError) as exc:
        reason = getattr(exc, "reason", None) or "it does not work"
        raise ValidationError(f"cannot use the certificate {cert}: {reason}") from None


def _handshake(server_context: ssl.SSLContext, client_context: ssl.SSLContext, name: str) -> None:
    to_server, to_client = ssl.MemoryBIO(), ssl.MemoryBIO()
    client = client_context.wrap_bio(to_client, to_server, server_hostname=name)
    server = server_context.wrap_bio(to_server, to_client, server_side=True)
    waiting = [client, server]
    for _ in range(_ROUNDS):
        for side in list(waiting):
            try:
                side.do_handshake()
                waiting.remove(side)
            except ssl.SSLWantReadError:
                pass
        if not waiting:
            return
    raise ssl.SSLError("the handshake does not end")
