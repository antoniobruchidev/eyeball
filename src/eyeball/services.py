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

# Docker's own container-name grammar. The leading alphanumeric is also
# what keeps a name from ever reaching docker's argv as an option. Used
# with fullmatch, not ^…$: `$` also matches before a trailing newline.
CONTAINER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")

# `instructions` was here until the dashboard stopped having anywhere to
# show it. Unknown keys are ignored rather than refused, so a services.json
# still carrying one loads exactly as before — it is simply not read.
_OPTIONAL = ("cwd", "url", "env_file", "health_beat")

# `.env`, `.env.local`, `production.env`. The dashboard's button says
# "Edit .env"; a name outside this shape means it is being pointed at
# something that is not configuration. Anchored with `\Z`, not `$`: `$`
# also matches just before a trailing newline, and a filename may
# legally contain one on Linux, so `.env\n` would otherwise slip through.
ENV_NAME_RE = re.compile(r"^(\.env(\..+)?|.+\.env)\Z")


class Invalid(ValidationError):
    """The services file is present but unusable.

    Subclasses ValidationError so the API's existing exception handler
    turns it into a 400 with no second registration. The message is
    human-facing — the dashboard renders it verbatim in the strip — so it
    names the file, the problem and the line, the way `eyeball init` names
    a config file it had to skip.
    """


@dataclass(frozen=True)
class Step:
    """One command in a service's start or stop sequence.

    `cwd` is empty rather than "." when unset, so "inherit the service's
    directory" is distinguishable from "the repo root" — a service whose
    own cwd is `apps/web` must not have every step silently relocated to
    the root.
    """

    cmd: str
    cwd: str = ""
    timeout: int | None = None


@dataclass(frozen=True)
class Service:
    name: str
    # Tuples, not lists: the dataclass is frozen, and a mutable default
    # would make two services share one sequence.
    start: tuple[Step, ...]
    stop: tuple[Step, ...] = ()
    cwd: str = "."
    url: str = ""
    env_file: str = ""
    # The endpoint the status probe hits, when the project has one — a
    # cheap `/healthz` beats HEAD-ing a heavy page every two seconds, and
    # answers for a backend whose `url` is a frontend served elsewhere.
    # `url` stays the link the human opens either way.
    health_beat: str = ""
    # A Docker container whose `docker logs` is this service's log, for a
    # service eyeball does not start itself. Affects logs only.
    container: str = ""
    # Start this service when `eyeball serve` starts, unless it is already
    # up. For what a container's own restart policy does not bring back.
    autostart: bool = False

    @property
    def probe_url(self) -> str:
        """What the status probe hits: the health beat, else the page."""
        return self.health_beat or self.url


def path(eyeball_dir: Path) -> Path:
    return Path(eyeball_dir) / FILENAME


def resolved_cwd(service: Service, repo_root: Path) -> Path:
    """The absolute directory the command runs in.

    Passed to the child as `cwd=` rather than concatenated into
    `cd … && …`: a path containing a space needs quoting the moment it
    becomes part of a shell string, and the command the agent wrote should
    reach /bin/sh exactly as written. An absolute `cwd` wins over the root
    by the ordinary rules of `Path.__truediv__`.
    """
    return (Path(repo_root) / service.cwd).resolve()


def step_cwd(step: Step, service: Service, repo_root: Path) -> Path:
    """Where this step runs.

    Its own `cwd` when it declares one, otherwise the service's. A
    cross-repo step declares an absolute path, which wins over the repo
    root by the ordinary rules of `Path.__truediv__` — that is what makes
    a sequence spanning two checkouts expressible at all.
    """
    if step.cwd:
        return (Path(repo_root) / step.cwd).resolve()
    return resolved_cwd(service, repo_root)


def env_file_path(service: Service, repo_root: Path) -> Path:
    """The env file this service edits, always absolute and resolved.

    Undeclared means `<service cwd>/.env` — computed here rather than
    written into `services.json`, because that file has one writer and it
    is not us. Resolved the same way a step's `cwd` is, so the schema has
    one resolution rule rather than two.

    The undeclared default is not a safer branch than a declared one: a
    `<cwd>/.env` symlinked out of the repo sits at exactly this path, and
    a human who never typed `env_file` never got the chance to be refused
    for it. So the default is resolved and run through the same
    containment check as a declared path — one rule judging both
    branches, from one call site, rather than a check that only catches
    the value a human typed.
    """
    root = Path(repo_root)
    if service.env_file:
        target = (root / service.env_file).resolve()
    else:
        target = (resolved_cwd(service, root) / ".env").resolve()
    _check_env_target(target, service, root)
    return target


def _check_env_target(target: Path, service: Service, root: Path) -> None:
    """Reject a resolved env path this service has no business touching.

    Shared by `env_file_path`'s two branches (see there) so a declared
    `env_file` and the undeclared `<cwd>/.env` default are judged by
    exactly one rule rather than two copies that could drift.
    """
    if not ENV_NAME_RE.match(target.name):
        # Name what was actually checked, not `service.env_file` — that is
        # "" for the undeclared `<cwd>/.env` default, and interpolating it
        # produced `has env_file "", which is not an env file`, naming
        # nothing a human could act on. Saying whether the path was
        # declared or defaulted tells them where to look: services.json
        # for a declared one, the filesystem for a default that turned out
        # to be a symlink to something oddly named.
        origin = (
            f'declared env_file "{service.env_file}", which resolves'
            if service.env_file
            else "its default env file (no env_file declared), which resolves"
        )
        raise Invalid(
            f'.eyeball/{FILENAME}: service "{service.name}" has {origin} '
            f'to "{target}", which is not an env file — expected '
            f".env, .env.<something> or <something>.env"
        )
    # Everywhere this service legitimately runs, plus the repo itself.
    # Resolved paths, so a symlink out of the tree has already been
    # followed by the time it is judged.
    allowed = {root.resolve(), (root / service.cwd).resolve()}
    for step in service.start + service.stop:
        allowed.add((root / (step.cwd or service.cwd)).resolve())
    if not any(target == d or d in target.parents for d in allowed):
        raise Invalid(
            f'.eyeball/{FILENAME}: service "{service.name}" resolves its '
            f'env file to "{target}", which is outside this repo and '
            f"every directory the service runs in. Declaring env_file "
            f"explicitly would not change this — the dashboard refuses to "
            f"edit a file that has nothing to do with this service."
        )
    if target.is_dir():
        raise Invalid(
            f'.eyeball/{FILENAME}: service "{service.name}" env file '
            f'"{target}" is a directory'
        )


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

    values: dict[str, str] = {}
    for field in _OPTIONAL:
        value = entry.get(field, "")
        if not isinstance(value, str):
            raise Invalid(
                f'.eyeball/{FILENAME}: "{field}" of service "{name}" must be a string'
            )
        values[field] = value
    if not values["cwd"]:
        values["cwd"] = "."

    if "container" in entry:
        container = entry["container"]
        if not isinstance(container, str) or not CONTAINER_RE.fullmatch(container):
            raise Invalid(
                f'.eyeball/{FILENAME}: "container" of service "{name}" must be a '
                f"Docker container name (letters, digits, \"_\", \".\", \"-\", not "
                f"starting with a symbol); got {container!r}"
            )
        values["container"] = container

    autostart = entry.get("autostart", False)
    if not isinstance(autostart, bool):
        raise Invalid(
            f'.eyeball/{FILENAME}: "autostart" of service "{name}" must be true '
            f"or false; got {json.dumps(autostart)}"
        )

    if not (Path(root) / values["cwd"]).resolve().is_dir():
        raise Invalid(
            f'.eyeball/{FILENAME}: service "{name}" has cwd "{values["cwd"]}", '
            f"which is not a directory"
        )

    start = _sequence(entry.get("start"), name, "start", root, values["cwd"], required=True)
    stop = _sequence(entry.get("stop"), name, "stop", root, values["cwd"], required=False)

    service = Service(name=name, start=start, stop=stop, autostart=autostart, **values)
    # Only a *declared* env_file is checked here, at load time — an agent
    # that asserts something wrong in services.json should fail loudly,
    # naming the file it wrote. The undeclared `<cwd>/.env` default is
    # judged by the exact same rule (see env_file_path's docstring) but not
    # here: a stray `.env` — a directory, a symlink out of the tree, a
    # symlink to an oddly-named file — under one service's cwd must not be
    # able to fail the whole file's load and take every service down with
    # it. The env route in api.py validates the resolved target at use
    # time instead, which is the only place that ever opens the file and
    # so the only place that needs to, covering both branches without
    # widening the blast radius of a default nobody declared.
    if service.env_file:
        env_file_path(service, root)
    return service


def _sequence(
    raw: object, name: str, field: str, root: Path, service_cwd: str, required: bool
) -> tuple[Step, ...]:
    if isinstance(raw, str):
        # The migration. An old file must say what to do, not fail with a
        # type error three frames deep. json.dumps, not hand-built
        # interpolation: a command containing a `"` or a `\` would
        # otherwise produce a suggestion that is not itself valid JSON,
        # handing the human a fix that fails the same way the original
        # file did.
        raise Invalid(
            f'.eyeball/{FILENAME}: service "{name}" has a string "{field}"; it '
            f"must now be a list of steps. Rewrite it as "
            f"{json.dumps([{'cmd': raw}])}."
        )
    if raw is None and not required:
        return ()
    if not isinstance(raw, list):
        raise Invalid(
            f'.eyeball/{FILENAME}: "{field}" of service "{name}" must be a list of steps'
        )
    if required and not raw:
        raise Invalid(
            f'.eyeball/{FILENAME}: service "{name}" needs at least one "{field}" step'
        )
    return tuple(
        _step(entry, i, name, field, root, service_cwd) for i, entry in enumerate(raw)
    )


def _step(
    entry: object, index: int, name: str, field: str, root: Path, service_cwd: str
) -> Step:
    where = f'"{field}"[{index}] of service "{name}"'
    if not isinstance(entry, dict):
        raise Invalid(f".eyeball/{FILENAME}: {where} must be an object")

    cmd = entry.get("cmd")
    if not isinstance(cmd, str) or not cmd.strip():
        raise Invalid(f'.eyeball/{FILENAME}: {where} needs a non-empty "cmd"')

    cwd = entry.get("cwd", "")
    if not isinstance(cwd, str):
        raise Invalid(f'.eyeball/{FILENAME}: "cwd" of {where} must be a string')

    timeout = entry.get("timeout")
    if timeout is not None and (
        isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0
    ):
        raise Invalid(
            f'.eyeball/{FILENAME}: "timeout" of {where} must be a positive integer'
        )

    where_dir = (Path(root) / (cwd or service_cwd)).resolve()
    if not where_dir.is_dir():
        raise Invalid(
            f'.eyeball/{FILENAME}: {where} has cwd "{cwd or service_cwd}", '
            f"which is not a directory"
        )
    # Unknown keys are deliberately not rejected: a newer agent writing a
    # richer file must not break an older eyeball.
    return Step(cmd=cmd, cwd=cwd, timeout=timeout)
