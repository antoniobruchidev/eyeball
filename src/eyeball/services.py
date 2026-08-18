from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .errors import ValidationError

FILENAME = "services.json"

# A service name is a URL path segment and a log filename before it is
# anything else, so it is validated rather than trusted — the file is
# written by an agent, and "../../etc/passwd" is a name a careless one
# could produce.
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")

_OPTIONAL = ("stop", "cwd", "url", "instructions")


class Invalid(ValidationError):
    """The services file is present but unusable.

    Subclasses ValidationError so the API's existing exception handler
    turns it into a 400 with no second registration. The message is
    human-facing — the dashboard renders it verbatim in the strip — so it
    names the file, the problem and the line, the way `eyeball init` names
    a config file it had to skip.
    """


@dataclass(frozen=True)
class Service:
    name: str
    start: str
    stop: str = ""
    cwd: str = "."
    url: str = ""
    instructions: str = ""


def path(eyeball_dir: Path) -> Path:
    return Path(eyeball_dir) / FILENAME


def resolved_cwd(service: Service, repo_root: Path) -> Path:
    """The absolute directory the command runs in.

    Passed to the child as `cwd=` rather than concatenated into
    `cd … && …`: a path containing a space needs quoting the moment it
    becomes part of a shell string, and the command the agent wrote should
    reach /bin/sh exactly as written. The `cd` form is built only for the
    copy button, where a human pastes it into a terminal. An absolute
    `cwd` wins over the root by the ordinary rules of `Path.__truediv__`.
    """
    return (Path(repo_root) / service.cwd).resolve()


def load(eyeball_dir: Path) -> list[Service]:
    """Every declared service, or `[]` when the file is absent.

    Absent is not an error: a repo nobody has told about its services is
    the normal starting state. Unparseable *is* an error, and it fails the
    whole file rather than skipping the offending entry — a half-applied
    list would show the human a strip that silently omits the one service
    they were looking for, which is worse than showing them the parse
    error.
    """
    file = path(eyeball_dir)
    if not file.exists():
        return []
    try:
        raw = json.loads(file.read_text())
    except json.JSONDecodeError as exc:
        raise Invalid(
            f".eyeball/{FILENAME} is not valid JSON ({exc.msg}, line {exc.lineno})"
        ) from exc
    except OSError as exc:
        raise Invalid(
            f".eyeball/{FILENAME} could not be read ({exc.strerror or exc})"
        ) from exc

    if not isinstance(raw, dict) or not isinstance(raw.get("services"), list):
        raise Invalid(f'.eyeball/{FILENAME} must be an object with a "services" list')

    root = Path(eyeball_dir).parent
    seen: set[str] = set()
    return [_one(entry, i, root, seen) for i, entry in enumerate(raw["services"])]


def _one(entry: object, index: int, root: Path, seen: set[str]) -> Service:
    where = f"services[{index}]"
    if not isinstance(entry, dict):
        raise Invalid(f".eyeball/{FILENAME}: {where} must be an object")

    name = entry.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise Invalid(
            f'.eyeball/{FILENAME}: {where} needs a "name" of letters, digits, '
            f'".", "_" or "-" (up to 40 characters); got {name!r}'
        )
    if name in seen:
        raise Invalid(f'.eyeball/{FILENAME}: two services are named "{name}"')
    seen.add(name)

    start = entry.get("start")
    if not isinstance(start, str) or not start.strip():
        raise Invalid(f'.eyeball/{FILENAME}: service "{name}" needs a "start" command')

    values: dict[str, str] = {}
    for field in _OPTIONAL:
        value = entry.get(field, "")
        if not isinstance(value, str):
            raise Invalid(
                f'.eyeball/{FILENAME}: "{field}" of service "{name}" must be a string'
            )
        values[field] = value
    # Unknown keys are deliberately not rejected: a newer agent writing a
    # richer file must not break an older eyeball.
    if not values["cwd"]:
        values["cwd"] = "."

    service = Service(name=name, start=start, **values)
    if not resolved_cwd(service, root).is_dir():
        raise Invalid(
            f'.eyeball/{FILENAME}: service "{name}" has cwd "{service.cwd}", '
            f"which is not a directory"
        )
    return service
