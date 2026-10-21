"""Interactive command handoffs: a command Claude cannot run itself is put
in a dashboard terminal tab for the owner to run with Enter."""
from __future__ import annotations

import sys


def handoff_run_argv() -> list[str]:
    """What the handoff tab's session runs: the Enter-to-run wrapper."""
    return [sys.executable, "-m", "eyeball", "handoff-run"]
