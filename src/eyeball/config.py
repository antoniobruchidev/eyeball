from __future__ import annotations

import json
import logging
import os
import secrets
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .atomic import file_lock, replace_text
from .errors import NotFound, ValidationError
from .termlock import config_dir as user_config_dir

log = logging.getLogger(__name__)

DIRNAME = ".eyeball"
DEFAULTS = {
    "base_url": "http://localhost:3000",
    "port": 7317,
    "preview_port": 7318,
    "roles": [],
    "tiers": [],
    "duties": {},
    "buzz": True,
}

# Settings `eyeball serve` reads at startup and the dashboard never writes:
# `voice` holds the transcribe service's address and token, and `tls_*` name
# key files serve reads, so an HTTP request must not be able to change them.
# They live in the same config.json but outside DEFAULTS, which is what keeps
# them out of load() (and so out of GET /api/config) and out of save()'s
# accepted keys.
SERVER_KEYS = ("voice", "tls_cert", "tls_key")


def find_dir(start: Path) -> Path | None:
    """The nearest `.eyeball/` at or above `start` that belongs to a repo."""
    current = Path(start).resolve()
    for candidate in [current, *current.parents]:
        found = candidate / DIRNAME
        # A folder holding neither file is somebody's leftover, not a repo:
        # one in the home directory would otherwise claim everything below it.
        if (found / "config.json").is_file() or (found / "db.sqlite").is_file():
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


def uninstalled_path(eyeball_dir: Path) -> Path:
    """There while Eyeball is taken out of the repo and its history is kept."""
    return Path(eyeball_dir) / "uninstalled"


def _config_path(eyeball_dir: Path) -> Path:
    return Path(eyeball_dir) / "config.json"


def _stored(eyeball_dir: Path) -> dict:
    """The file as written, or {} when it is missing or not a JSON object."""
    try:
        stored = json.loads(_config_path(eyeball_dir).read_text())
    except (json.JSONDecodeError, OSError):
        return {}
    return stored if isinstance(stored, dict) else {}


def known_server_id(eyeball_dir: Path) -> str | None:
    """`server_id` if it was minted already; never writes."""
    try:
        return (Path(eyeball_dir) / "server_id").read_text().strip() or None
    except (OSError, UnicodeDecodeError):
        return None


def server_id(eyeball_dir: Path) -> str:
    """This server's identity for the phone, minted on first ask and then kept.

    The phone holds several servers and must tell them apart even when a
    tunnel URL changes, so the identity lives in a file next to the data
    rather than being derived from the address. It is not a secret, but it is
    written 0600 like the other files here so it never widens access.
    """
    existing = known_server_id(eyeball_dir)
    if existing is not None:
        return existing
    new = secrets.token_hex(8)
    fd = os.open(Path(eyeball_dir) / "server_id", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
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
    """The TLS files named in config.json (voice settings: see load_voice).

    Unlike load(), a wrong type here is an error rather than a silent
    default: these are read once at serve startup, where a clean message is
    better than a server that quietly drops https.
    """
    stored = _stored(eyeball_dir)
    for key in ("tls_cert", "tls_key"):
        value = stored.get(key)
        if value is not None and not isinstance(value, str):
            raise ValidationError(f'"{key}" in config.json must be a file path')
    return {"tls_cert": stored.get("tls_cert"), "tls_key": stored.get("tls_key")}


DEFAULT_VOICE_URL = "http://127.0.0.1:7390"
_LEGACY_VOICE_KEYS = (
    "python",
    "model",
    "device",
    "compute_type",
    "language",
    "expect_language",
    "fallback_language",
)


@dataclass(frozen=True)
class VoiceSettings:
    """Where the transcribe service is and the token that lets us use it."""

    url: str
    token: str


def _voice_block(eyeball_dir: Path) -> dict:
    raw = _stored(eyeball_dir).get("voice", {})
    if not isinstance(raw, dict):
        raise ValidationError('"voice" in config.json must be an object')
    return raw


def legacy_voice_keys(eyeball_dir: Path) -> list[str]:
    """The old in-process Whisper keys still present in the repo's voice block."""
    raw = _stored(eyeball_dir).get("voice")
    if not isinstance(raw, dict):
        return []
    return [k for k in raw if k in _LEGACY_VOICE_KEYS]


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{where} must be non-empty text")
    return value.strip()


def _url(value: object, where: str) -> str:
    """A transcribe address: http(s), a host, and a port that exists."""
    text = _text(value, where)
    problem = f"{where} must be an http:// or https:// address with a host"
    try:
        parts = urlsplit(text)
        parts.port  # raises ValueError when out of range or not a number
    except ValueError:
        raise ValidationError(f"{problem} and a port from 1 to 65535") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValidationError(problem)
    if parts.port == 0:
        raise ValidationError(f"{problem} and a port from 1 to 65535")
    return text


def _token_from(block: dict, where: str) -> str | None:
    """The token a block names inline or by file, or None when it names neither."""
    if block.get("token") is not None:
        return _text(block["token"], f'"{where}.token"')
    if block.get("token_file") is not None:
        name = _text(block["token_file"], f'"{where}.token_file"')
        try:
            token = Path(name).expanduser().read_text().strip()
        except OSError as exc:
            raise ValidationError(f'"{where}.token_file" cannot be read: {exc}') from exc
        except (ValueError, RuntimeError):  # not text, or no path; the reason may quote it
            raise ValidationError(f'"{where}.token_file" names no text file') from None
        return token or None
    return None


def load_voice(eyeball_dir: Path) -> VoiceSettings | None:
    """The transcribe URL and token, or None when no token is configured.

    A token in the repo's `voice` block wins; otherwise the per-user
    `transcribe.json`. Old Whisper keys in the repo block are not url/token
    and are ignored (see legacy_voice_keys).
    """
    repo = _voice_block(eyeball_dir)
    token = _token_from(repo, "voice")
    if token is not None:
        url = _url(repo["url"], '"voice.url"') if "url" in repo else DEFAULT_VOICE_URL
        return VoiceSettings(url.rstrip("/"), token)
    if "url" in repo:
        _url(repo["url"], '"voice.url"')  # a wrong shape is an error even unused
    return load_voice_user()


def load_voice_user() -> VoiceSettings | None:
    """What the per-user `transcribe.json` says, or None without a token."""
    path = user_config_dir() / "transcribe.json"
    try:
        text = path.read_text()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValidationError(f"cannot read {path}: {exc}") from exc
    try:
        user = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"{path} is not valid JSON") from exc
    if not isinstance(user, dict):
        raise ValidationError(f"{path} must be a JSON object")
    token = _token_from(user, path.name)
    if token is None:
        return None
    url = _url(user["url"], f'"{path.name}.url"') if "url" in user else DEFAULT_VOICE_URL
    return VoiceSettings(url.rstrip("/"), token)


def save_voice_user(url: str, token: str) -> Path:
    """Write the per-user transcribe.json atomically, readable by the owner only."""
    return _write_voice_user({"url": url, "token": token})


def save_voice_address(url: str) -> Path:
    """Another address for transcribe. The token stays, or the file it is in."""
    stored = json.loads((user_config_dir() / "transcribe.json").read_text())
    return _write_voice_user({**stored, "url": url})


def _write_voice_user(stored: dict) -> Path:
    directory = user_config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "transcribe.json"
    # mkstemp creates the file 0600, so the token is never world-readable.
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".transcribe-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(stored, indent=2) + "\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


NAME_MAX = 32
ROLE_MAX = NAME_MAX


def _clean_names(names: list, what: str) -> list[str]:
    """Trim `names`, refusing empty, over-long and case-insensitive repeats."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in names:
        name = raw.strip()
        if not name:
            raise ValidationError(f"{what}s must not contain an empty name")
        if len(name) > NAME_MAX:
            raise ValidationError(
                f"{what} {name!r} is longer than {NAME_MAX} characters"
            )
        if name.casefold() in seen:
            raise ValidationError(f"{what} {name!r} is declared twice")
        seen.add(name.casefold())
        cleaned.append(name)
    return cleaned


def normalize_roles(value: object) -> list[str]:
    """The app roles tasks may be filed under, trimmed, in the order given.

    Distinct ignoring case, so `Admin` and `admin` can never both be
    declared — the picker would show two chips for one role.
    """
    if not isinstance(value, list) or not all(isinstance(r, str) for r in value):
        raise ValidationError("roles must be a list of strings")
    return _clean_names(value, "role")


def normalize_tiers(value: object) -> list[str]:
    """The repo's tiers, lowest first, under the same name rules as roles."""
    if not isinstance(value, list) or not all(isinstance(t, str) for t in value):
        raise ValidationError("tiers must be a list of strings")
    return _clean_names(value, "tier")


def normalize_duties(value: object, tiers: list[str]) -> dict[str, str | None]:
    """Duty name -> the lowest tier that has it, or None when it has no tier.

    With tiers declared every duty must name one; null is for repos without
    tiers. A named tier must be one of `tiers` (exact, after trimming), so a typo
    cannot silently put a duty out of everyone's reach.
    """
    if not isinstance(value, dict) or not all(isinstance(d, str) for d in value):
        raise ValidationError("duties must be an object keyed by duty name")
    names = _clean_names(list(value), "duty")
    duties: dict[str, str | None] = {}
    for name, raw in zip(names, value.values()):
        if raw is None:
            if tiers:
                raise ValidationError(
                    f"name the lowest tier where {name} exists"
                )
            duties[name] = None
            continue
        tier = raw.strip() if isinstance(raw, str) else None
        if tier not in tiers:
            raise ValidationError(
                f"duty {name!r} names tier {raw!r}, which is not a declared tier"
            )
        duties[name] = tier
    return duties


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
    try:
        values["tiers"] = normalize_tiers(values["tiers"])
    except ValidationError:
        log.warning(
            "ignoring malformed %s \"tiers\" — tiers are switched off until "
            "it is fixed",
            path,
        )
        values["tiers"] = []
    try:
        values["duties"] = normalize_duties(values["duties"], values["tiers"])
    except ValidationError:
        log.warning(
            "ignoring malformed %s \"duties\" — duties are switched off until "
            "it is fixed",
            path,
        )
        values["duties"] = {}
    if values["roles"] and values["duties"]:
        log.warning(
            "%s declares both \"roles\" and \"duties\" — keeping roles, "
            "duties are switched off until one is removed",
            path,
        )
        values["duties"] = {}
    return values


@contextmanager
def locked(eyeball_dir: Path) -> Iterator[None]:
    """Held around every read-then-write of config.json: the repo's server,
    the repo manager and the MCP server each change keys of their own."""
    path = _config_path(eyeball_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(path):
        yield


def save(eyeball_dir: Path, values: dict) -> dict:
    with locked(eyeball_dir):
        return _save(eyeball_dir, values)


def _save(eyeball_dir: Path, values: dict) -> dict:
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
    # Keep what is on disk for a key not being written, even malformed:
    # load() normalised it away and writing that back would silently destroy
    # a hand edit.
    on_disk = _stored(eyeball_dir)
    for key in ("roles", "tiers", "duties"):
        if key not in values and key in on_disk:
            merged[key] = on_disk[key]
    if "tiers" in values:
        values = {**values, "tiers": normalize_tiers(values["tiers"])}
    if "duties" in values:
        tiers = values["tiers"] if "tiers" in values else merged["tiers"]
        if not isinstance(tiers, list) or not all(isinstance(t, str) for t in tiers):
            tiers = []
        values = {**values, "duties": normalize_duties(values["duties"], tiers)}
    merged.update(values)
    if ("roles" in values or "duties" in values) and merged["roles"] and merged["duties"]:
        raise ValidationError("declare roles or duties, not both")
    if "base_url" in merged:
        merged["base_url"] = str(merged["base_url"]).rstrip("/")
    # load() returns only the DEFAULTS keys, so without this a save would
    # silently erase whatever else was written by hand: the server-only keys,
    # a project name, anything.
    merged.update({k: v for k, v in on_disk.items() if k not in DEFAULTS})
    replace_text(_config_path(eyeball_dir), json.dumps(merged, indent=2) + "\n")
    return {k: v for k, v in merged.items() if k in DEFAULTS}
