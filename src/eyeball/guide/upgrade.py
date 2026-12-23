"""The note that an upgrade is not finished. scripts/install.sh writes it before
it replaces Eyeball, and `eyeball setup` deletes it once it is through: with
equal version numbers nothing else tells that the servers still run files that
are gone."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from .. import cli
from ..termlock import config_dir

NAME = "upgrade-unfinished"


@dataclass(frozen=True)
class Unfinished:
    previous: str | None  # the command that installs what was there before


def path() -> Path:
    return config_dir() / NAME


def unfinished() -> Unfinished | None:
    """Only of an upgrade to this version: somebody may have gone back since."""
    try:
        version, _, rest = path().read_text().partition("\n")
    except (OSError, UnicodeDecodeError):
        return None
    if not version or version != cli.eyeball_version():
        return None
    command = rest.partition("\n")[0]
    return Unfinished(command if command and command.isprintable() else None)


def finished() -> None:
    with suppress(OSError):  # at worst the next setup counts as an upgrade too
        path().unlink(missing_ok=True)
