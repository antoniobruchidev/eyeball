from __future__ import annotations

import json
import logging
from pathlib import Path

from .errors import NotFound, ValidationError

log = logging.getLogger(__name__)

DIRNAME = ".eyeball"
DEFAULTS = {
    "base_url": "http://localhost:3000",
    "port": 7317,
    "preview_port": 7318,
    "roles": [],
}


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
    path = _config_path(eyeball_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(merged, indent=2) + "\n")
    return merged
