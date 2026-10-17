from __future__ import annotations

import json
import logging
import os
import secrets
from pathlib import Path

from .errors import NotFound, ValidationError

log = logging.getLogger(__name__)

DIRNAME = ".eyeball"
DEFAULTS = {
    "base_url": "http://localhost:3000",
    "port": 7317,
    "preview_port": 7318,
    "roles": [],
    "buzz": True,
}

# Settings `eyeball serve` reads at startup and the dashboard never writes:
# `voice.python` names a program the server runs and `tls_*` name key files
# it reads, so an HTTP request must not be able to change them. They live
# in the same config.json but outside DEFAULTS, which is what keeps them
# out of load() (and so out of GET /api/config) and out of save()'s
# accepted keys.
SERVER_KEYS = ("voice", "tls_cert", "tls_key")
VOICE_DEFAULTS = {
    "python": "~/.pyenv/versions/backend/bin/python",
    "model": "Systran/faster-whisper-large-v3",
    "device": "cpu",
    "compute_type": "int8",
    "language": None,
    # Detect the language; anything but `expect_language` is transcribed
    # again forced to `fallback_language`. Both or neither. `language` wins.
    "expect_language": None,
    "fallback_language": None,
}
_OPTIONAL_VOICE = ("language", "expect_language", "fallback_language")


def find_dir(start: Path) -> Path | None:
    current = Path(start).resolve()
    for candidate in [current, *current.parents]:
        found = candidate / DIRNAME
        if found.is_dir():
            return found
    return None


def require_dir(start: Path) -> Path:
    found = find_dir(start)
    if found is None:
        raise NotFound(
            f"no {DIRNAME}/ directory found from {start}. "
            "Run `eyeball init` in the repository root first."
        )
    return found


def db_path(eyeball_dir: Path) -> Path:
    return Path(eyeball_dir) / "db.sqlite"


def _config_path(eyeball_dir: Path) -> Path:
    return Path(eyeball_dir) / "config.json"


def _stored(eyeball_dir: Path) -> dict:
    """The file as written, or {} when it is missing or not a JSON object."""
    try:
        stored = json.loads(_config_path(eyeball_dir).read_text())
    except (json.JSONDecodeError, OSError):
        return {}
    return stored if isinstance(stored, dict) else {}


def server_id(eyeball_dir: Path) -> str:
    """This server's identity for the phone, minted on first ask and then kept.

    The phone holds several servers and must tell them apart even when a
    tunnel URL changes, so the identity lives in a file next to the data
    rather than being derived from the address. It is not a secret, but it is
    written 0600 like the other files here so it never widens access.
    """
    path = Path(eyeball_dir) / "server_id"
    try:
        existing = path.read_text().strip()
    except OSError:
        existing = ""
    if existing:
        return existing
    new = secrets.token_hex(8)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(new)
    return new


def project_name(eyeball_dir: Path) -> str:
    """The label for this server's tab: the configured name, else the repo folder."""
    name = _stored(eyeball_dir).get("project")
    if isinstance(name, str) and name.strip():
        return name.strip()
    return Path(eyeball_dir).resolve().parent.name


def load_server(eyeball_dir: Path) -> dict:
    """The server-only settings (see SERVER_KEYS), with voice defaults filled in.

    Unlike load(), a wrong type here is an error rather than a silent
    default: these are read once at serve startup, where a clean message is
    better than a voice button that runs the wrong program.
    """
    stored = _stored(eyeball_dir)
    raw_voice = stored.get("voice", {})
    if not isinstance(raw_voice, dict):
        raise ValidationError('"voice" in config.json must be an object')
    voice = dict(VOICE_DEFAULTS)
    voice.update({k: v for k, v in raw_voice.items() if k in VOICE_DEFAULTS})
    for key, value in voice.items():
        if key in _OPTIONAL_VOICE and value is None:
            continue
        if not isinstance(value, str) or not value.strip():
            raise ValidationError(f'"voice.{key}" in config.json must be non-empty text')
    if (voice["expect_language"] is None) != (voice["fallback_language"] is None):
        raise ValidationError(
            '"voice.expect_language" and "voice.fallback_language" in config.json go together'
        )
    for key in ("tls_cert", "tls_key"):
        value = stored.get(key)
        if value is not None and not isinstance(value, str):
            raise ValidationError(f'"{key}" in config.json must be a file path')
    return {"voice": voice, "tls_cert": stored.get("tls_cert"), "tls_key": stored.get("tls_key")}


ROLE_MAX = 32


def normalize_roles(value: object) -> list[str]:
    """The app roles tasks may be filed under, trimmed, in the order given.

    Distinct ignoring case, so `Admin` and `admin` can never both be
    declared — the picker would show two chips for one role.
    """
    if not isinstance(value, list) or not all(isinstance(r, str) for r in value):
        raise ValidationError("roles must be a list of strings")
    roles: list[str] = []
    seen: set[str] = set()
    for raw in value:
        role = raw.strip()
        if not role:
            raise ValidationError("roles must not contain an empty name")
        if len(role) > ROLE_MAX:
            raise ValidationError(
                f"role {role!r} is longer than {ROLE_MAX} characters"
            )
        if role.casefold() in seen:
            raise ValidationError(f"role {role!r} is declared twice")
        seen.add(role.casefold())
        roles.append(role)
    return roles


def load(eyeball_dir: Path) -> dict:
    values = dict(DEFAULTS)
    path = _config_path(eyeball_dir)
    if path.exists():
        try:
            stored = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            stored = {}
        if isinstance(stored, dict):
            values.update({k: v for k, v in stored.items() if k in DEFAULTS})
    if not isinstance(values["buzz"], bool):
        values["buzz"] = DEFAULTS["buzz"]
    try:
        values["roles"] = normalize_roles(values["roles"])
    except ValidationError:
        # A hand edit gone wrong switches the feature off; it must not take
        # the dashboard down with it.
        log.warning(
            "ignoring malformed %s \"roles\" — roles are switched off until "
            "it is fixed",
            path,
        )
        values["roles"] = []
    return values


def save(eyeball_dir: Path, values: dict) -> dict:
    unknown = [k for k in values if k not in DEFAULTS]
    if unknown:
        raise ValidationError(f"unknown config keys {unknown!r}")
    for key in ("port", "preview_port"):
        if key in values and (
            not isinstance(values[key], int) or isinstance(values[key], bool)
        ):
            raise ValidationError(f"{key} must be an integer")
    if "base_url" in values and not str(values["base_url"]).strip():
        raise ValidationError("base_url must be non-empty")
    if "buzz" in values and not isinstance(values["buzz"], bool):
        raise ValidationError("buzz must be true or false")
    if "roles" in values:
        values = {**values, "roles": normalize_roles(values["roles"])}

    merged = load(eyeball_dir)
    if "roles" not in values:
        # Keep what is on disk, even malformed: load() normalised it to [] and
        # writing that back would silently destroy a hand edit.
        try:
            stored = json.loads(_config_path(eyeball_dir).read_text())
        except (json.JSONDecodeError, OSError):
            stored = None
        if isinstance(stored, dict) and "roles" in stored:
            merged["roles"] = stored["roles"]
    merged.update(values)
    if "base_url" in merged:
        merged["base_url"] = str(merged["base_url"]).rstrip("/")
    # load() never returns the server-only keys, so without this a dashboard
    # save would silently erase a hand-written voice or TLS block.
    on_disk = _stored(eyeball_dir)
    for key in SERVER_KEYS:
        if key in on_disk:
            merged[key] = on_disk[key]
    path = _config_path(eyeball_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(merged, indent=2) + "\n")
    return {k: v for k, v in merged.items() if k not in SERVER_KEYS}
