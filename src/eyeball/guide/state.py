"""What the steps of the guided setup share."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..repobook import RepoBook
from ..runner import Runner
from .managerapi import ManagerApi
from .person import Person

GO_ON = "To go on, run: eyeball setup"
ADD_LATER = "to add it, run eyeball setup"


@dataclass
class Setup:
    """Each step is a module with `run(s: Setup) -> None`. It raises GaveUp to
    end only itself, after noting in `skipped` what is missing, or Stop to end
    setup."""

    person: Person
    runner: Runner
    book: RepoBook
    api: ManagerApi | None = None  # from the manager's step on
    manager_log: str = ""  # the command that shows it, from there on too
    # From the install script: it replaced an earlier version, and the command
    # that brings that one back. An upgrade asks nothing about what was never
    # set up.
    upgraded: bool = False
    previous: str | None = None
    restart_manager: bool = False
    restart_repos: set[str] = field(default_factory=set)
    started_here: set[str] = field(default_factory=set)  # repos started in this run
    opened_now: bool = False  # this run let other devices in
    works: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # what, how to add it
    in_eyeball_terminal: bool = False  # restarting its repo would end setup itself

    @property
    def from_release(self) -> bool:
        """Whether the version before is one that can be downloaded: then it had
        a repo manager, and its number differs from this one's."""
        return self.previous is not None and "/releases/download/" in self.previous
