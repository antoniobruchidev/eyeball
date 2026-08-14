from __future__ import annotations

import json
from pathlib import Path

from .errors import NotFound, ValidationError

DIRNAME = ".eyeball"
DEFAULTS = {
    "base_url": "http://localhost:3000",
    "port": 7317,
    "preview_port": 7318,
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

    merged = load(eyeball_dir)
    merged.update(values)
    if "base_url" in merged:
        merged["base_url"] = str(merged["base_url"]).rstrip("/")
    path = _config_path(eyeball_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(merged, indent=2) + "\n")
    return merged
