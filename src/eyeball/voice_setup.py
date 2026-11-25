"""`eyeball voice-setup`: connect eyeball to the local transcribe service.

Every side effect (finding the binary, running it, probing, asking) is an
injected callable, so the flow is testable without a real transcribe. The
token is never passed to `say`.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path

from .config import DEFAULT_VOICE_URL, save_voice_user, user_config_dir

INSTALL_HINT = "uv tool install git+https://github.com/antoniobruchidev/transcribe"
README_URL = "https://github.com/antoniobruchidev/transcribe#readme"
APP = "eyeball"


def _transcribe_config_path() -> Path:
    base = os.environ.get("TRANSCRIBE_CONFIG_DIR")
    directory = Path(base) if base else Path.home() / ".config" / "transcribe"
    return directory / "config.json"


def _transcribe_is_set_up() -> bool:
    try:
        data = json.loads(_transcribe_config_path().read_text())
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and bool(data.get("preferred_language"))


def _saved_token() -> str | None:
    try:
        data = json.loads((user_config_dir() / "transcribe.json").read_text())
    except (OSError, ValueError):
        return None
    token = data.get("token") if isinstance(data, dict) else None
    return token if isinstance(token, str) and token else None


def run_voice_setup(
    *,
    which: Callable[[str], str | None],
    run: Callable[[list[str]], int],
    capture: Callable[[list[str]], tuple[int, str]],
    probe: Callable[[str], str],
    say: Callable[[str], None],
    ask: Callable[[str], str],
    check_token: Callable[[str, str], bool],
    url: str = DEFAULT_VOICE_URL,
) -> int:
    if which("transcribe") is None:
        say("The transcribe service is not installed. Install it with:")
        say(f"  {INSTALL_HINT}")
        say("  transcribe setup")
        say(f"Then run `eyeball voice-setup` again. More: {README_URL}")
        return 1

    if not _transcribe_is_set_up():
        say(
            "transcribe will now ask your preferred language; anything "
            "recognised as another language is transcribed in English."
        )
        if run(["transcribe", "setup"]) != 0:
            say("`transcribe setup` did not finish; run `eyeball voice-setup` again.")
            return 1

    saved = _saved_token()
    keep = False
    if saved is not None:
        # An unreachable service cannot say no, so a saved token is not replaced then.
        keep = probe(url) == "unreachable" or check_token(url, saved)
    if keep:
        say("Keeping the transcribe token eyeball already has.")
    else:
        code, listing = capture(["transcribe", "token", "list"])
        if code == 0 and APP in listing.split():
            say(
                "transcribe already has a token for eyeball that this machine "
                "does not hold. Replacing it revokes the old one, so any other "
                "eyeball using it stops working until it runs voice-setup."
            )
            if ask("Revoke it and create a new one? [y/N] ").strip().lower() not in ("y", "yes"):
                say("Left as is; no token saved. Voice stays off.")
                return 1
            if run(["transcribe", "token", "revoke", APP]) != 0:
                say("`transcribe token revoke eyeball` failed.")
                return 1
        code, out = capture(["transcribe", "token", "add", APP])
        token = out.strip()
        if code != 0 or not token:
            say("`transcribe token add eyeball` failed.")
            return 1
        save_voice_user(url, token)
        say("Saved a transcribe token for eyeball.")

    status = probe(url)
    if status == "ready":
        say("transcribe is ready.")
    elif status == "loading":
        say("transcribe is running but still loading its model; voice works once it is ready.")
    else:
        say(
            "transcribe is not reachable. Start it with "
            "`systemctl --user enable --now transcribe`; the settings are saved."
        )
    say(
        "Restart eyeball servers to pick this up, for example "
        "`systemctl --user restart 'eyeball@*'` if they run as units."
    )
    return 0
