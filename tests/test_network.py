"""Checking network settings before they are saved or used."""

import re
import shutil
import subprocess

import pytest

from eyeball import cli, network
from eyeball.errors import ValidationError
from eyeball.repobook import Network

NAME = "my-box.example.ts.net"


def make_certificate(folder, stem="box", name=NAME, *options):
    """A self-signed certificate for `name` and its key, as (cert, key)."""
    if shutil.which("openssl") is None:
        pytest.skip("needs openssl")
    cert, key = folder / f"{stem}.crt", folder / f"{stem}.key"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
         "-nodes", "-keyout", str(key), "-out", str(cert), "-subj", "/CN=eyeball-test",
         "-addext", f"subjectAltName=DNS:{name}", *(options or ("-days", "1"))],
        check=True, capture_output=True,
    )
    return str(cert), str(key)


@pytest.fixture(autouse=True)
def tailnet(monkeypatch):
    monkeypatch.setattr(cli, "_tailnet_address", lambda: "127.0.0.1")


@pytest.fixture
def pair(tmp_path):
    return make_certificate(tmp_path)


def test_good_certificate_passes(pair):
    network.check(Network("0.0.0.0", (NAME, "other.example.net"), *pair))


def test_a_certificate_signed_by_an_authority_passes(tmp_path):
    """As `tailscale cert` writes it: the certificate, then its issuer."""
    ca, ca_key = make_certificate(tmp_path, "ca", "ca.example.net")
    cert, key, request = (tmp_path / n for n in ("leaf.crt", "leaf.key", "leaf.csr"))
    extensions = tmp_path / "ext"
    extensions.write_text(f"subjectAltName=DNS:{NAME}\nextendedKeyUsage=serverAuth\n")
    subprocess.run(
        ["openssl", "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
         "-nodes", "-keyout", str(key), "-out", str(request), "-subj", "/CN=leaf"],
        check=True, capture_output=True)
    subprocess.run(
        ["openssl", "x509", "-req", "-in", str(request), "-CA", ca, "-CAkey", ca_key,
         "-CAcreateserial", "-days", "1", "-extfile", str(extensions), "-out", str(cert)],
        check=True, capture_output=True)
    network.check(Network("0.0.0.0", (NAME,), str(cert), str(key)))  # the leaf alone
    cert.write_text(cert.read_text() + (tmp_path / "ca.crt").read_text())
    network.check(Network("0.0.0.0", (NAME,), str(cert), str(key)))


def test_home_is_expanded(pair, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    n = Network("0.0.0.0", (NAME,), "~/box.crt", "~/box.key")
    network.check(n)
    assert network.tls_files(n) == pair


BAD = {
    "key of another certificate": (dict(tls_key="OTHER"), "does not belong"),
    "name not covered": (dict(allowed_hosts=("else.example.net",)), "else.example.net"),
    "missing file": (dict(tls_cert="/nowhere/box.crt"), "/nowhere/box.crt"),
    "one of the pair": (dict(tls_key=None), "both"),
    "tls on loopback": (dict(host="127.0.0.1"), "this computer"),
    "tls without a name": (dict(allowed_hosts=()), "name"),
    "wildcard name": (dict(allowed_hosts=("*.example.net",)), "exact"),
    # TEST-NET-1: nobody has it.
    "address not on this machine": (dict(host="192.0.2.7"), "192.0.2.7"),
    "a relative file": (dict(tls_cert="box.crt"), "full path"),
    "not a certificate": (dict(tls_cert="KEY"), "not a usable certificate"),
}


@pytest.mark.parametrize("bad", BAD)
def test_bad_settings_are_refused_with_a_reason(bad, pair, tmp_path):
    changes, says = BAD[bad]
    values = dict(host="0.0.0.0", allowed_hosts=(NAME,), tls_cert=pair[0], tls_key=pair[1])
    files = {"KEY": pair[1]}
    if "OTHER" in changes.values():
        files["OTHER"] = make_certificate(tmp_path, "other")[1]
    values.update({k: files.get(v, v) if isinstance(v, str) else v for k, v in changes.items()})
    with pytest.raises(ValidationError, match=re.escape(says)):
        network.check(Network(**values))


@pytest.mark.parametrize("dates,says", [
    (("20200101000000Z", "20200102000000Z"), "expired on 2020-01-02"),
    (("20900101000000Z", "20900102000000Z"), "not valid before 2090-01-01"),
])
def test_a_certificate_outside_its_dates_is_refused(tmp_path, dates, says):
    try:
        pair = make_certificate(
            tmp_path, "box", NAME, "-not_before", dates[0], "-not_after", dates[1])
    except subprocess.CalledProcessError:
        pytest.skip("this openssl cannot set dates")
    with pytest.raises(network.OutOfDate, match=says):
        network.check(Network("0.0.0.0", (NAME,), *pair))
    # Any other fault as well, and the date is not what it is refused for.
    for other in (Network("0.0.0.0", ("else.example.net",), *pair),
                  Network("192.0.2.7", (NAME,), *pair)):
        with pytest.raises(ValidationError) as refused:
            network.check(other)
        assert not isinstance(refused.value, network.OutOfDate)


def test_a_key_with_a_passphrase_is_refused_without_asking_for_it(pair, tmp_path):
    locked = tmp_path / "locked.key"
    subprocess.run(["openssl", "pkey", "-in", pair[1], "-aes256", "-passout", "pass:secret",
                    "-out", str(locked)], check=True, capture_output=True)
    with pytest.raises(ValidationError, match="passphrase"):
        network.check(Network("0.0.0.0", (NAME,), pair[0], str(locked)))


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "0.0.0.0", "::"])
def test_loopback_and_wildcards_pass(host):
    network.check(Network(host, (NAME, "my-box", "192.0.2.7")))


@pytest.mark.parametrize("host", [
    "", " ", "my-box", "0", "::0", "[::]", "127.0.0.2", "::ffff:127.0.0.1", "192.0.2.7:7307",
    "http://192.0.2.7", "224.0.0.1", "255.255.255.255",
])
def test_an_address_that_is_not_what_it_seems_is_refused(host):
    """A name can mean loopback or every address; `0` means every address."""
    with pytest.raises(ValidationError):
        network.check(Network(host))


@pytest.mark.parametrize("name", [
    "", "https://my-box", "my-box:7307", "my box", "my-box/", "böx.example.net"])
def test_a_name_no_browser_would_send_is_refused(name):
    with pytest.raises(ValidationError):
        network.check(Network("0.0.0.0", (name,)))


def test_https_on_every_address_needs_a_tailnet_address(pair, monkeypatch):
    monkeypatch.setattr(cli, "_tailnet_address", lambda: None)
    with pytest.raises(ValidationError, match=r'choose "Tailscale only", or "One address"'):
        network.check(Network("0.0.0.0", (NAME,), *pair))
    network.check(Network("0.0.0.0", (NAME,)))


@pytest.mark.parametrize("address", ["100.64.0.7", None])
def test_tailscale_passes_whether_or_not_it_is_connected(pair, monkeypatch, address):
    monkeypatch.setattr(cli, "tailscale_address", lambda: address)
    monkeypatch.setattr(cli, "_tailnet_address", lambda: None)
    network.check(Network("tailscale"))
    network.check(Network("tailscale", (NAME,), *pair))


def test_https_on_tailscale_is_checked_like_any_other(pair):
    with pytest.raises(ValidationError, match="else.example.net"):
        network.check(Network("tailscale", ("else.example.net",), *pair))
    with pytest.raises(ValidationError, match="first allowed name"):
        network.check(Network("tailscale", (), *pair))


@pytest.mark.parametrize("host", ["Tailscale", "tail", "tailscale0", " tailscale"])
def test_what_only_looks_like_tailscale_is_refused(host):
    with pytest.raises(ValidationError, match="not an address to listen on"):
        network.check(Network(host))


def test_an_own_address_passes():
    from test_cli_tls import _lan_address

    address = _lan_address()
    if address is None:
        pytest.skip("no non-loopback IPv4 address")
    network.check(Network(address))
