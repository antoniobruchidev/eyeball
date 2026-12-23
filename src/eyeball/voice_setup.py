"""`eyeball voice-setup`: connect eyeball to the local transcribe service.
`eyeball setup` uses `connect` too.

Every side effect (finding the binary, running it, probing, asking) is an
injected callable, so the flow is testable without a real transcribe. The
token is never passed to `say`.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable
from pathlib import Path

import httpx

from .config import (
    DEFAULT_VOICE_URL, ValidationError, _token_from, save_voice_user, user_config_dir)
from .transcribe_client import PROBE_TIMEOUT, TranscribeClient

INSTALL_HINT = "uv tool install git+https://github.com/antoniobruchidev/transcribe"
README_URL = "https://github.com/antoniobruchidev/transcribe#readme"
APP = "eyeball"


def transcribe_config() -> dict:
    """What transcribe's own setup saved; {} when it has not, or unreadable."""
    base = os.environ.get("TRANSCRIBE_CONFIG_DIR")
    directory = Path(base) if base else Path.home() / ".config" / "transcribe"
    try:
        data = json.loads((directory / "config.json").read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _transcribe_is_set_up() -> bool:
    return bool(transcribe_config().get("preferred_language"))


def _saved_voice() -> tuple[str | None, str] | None:
    """The saved (url, token) from transcribe.json, or None without a token."""
    try:
        data = json.loads((user_config_dir() / "transcribe.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        token = _token_from(data, "transcribe.json")
    except ValidationError:
        return None
    if token is None:
        return None
    saved_url = data.get("url")
    return (saved_url if isinstance(saved_url, str) and saved_url else None), token


# -- asking a real transcribe ----------------------------------------------


def health(url: str) -> str:
    """"ready", "loading", "error" when its model failed, "unreachable" when
    nothing answers, "other" when what does is not transcribe."""
    try:
        body = httpx.get(f"{url}/healthz", timeout=PROBE_TIMEOUT, trust_env=False).json()
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return "unreachable"
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return "other"
    if not isinstance(body, dict) or not {"ok", "model", "loaded"} <= body.keys():
        return "other"
    if not body["ok"]:
        return "error"
    return "ready" if body["loaded"] else "loading"


def probe(url: str, token: str = "") -> str:
    """As the running servers see it. With a token, "error" is also its refusal."""
    async def go() -> str:
        client = TranscribeClient(url, token)
        try:
            return await client.probe()
        finally:
            await client.aclose()

    return asyncio.run(go())


def check_token(url: str, token: str) -> str:
    try:
        response = httpx.get(
            f"{url}/v1/models",
            headers={"Authorization": f"Bearer {token}"},
            timeout=5.0,
            trust_env=False,
        )
    except httpx.HTTPError:
        return "unknown"
    if response.status_code == 200:
        return "accepted"
    # Only a plain refusal means the token is bad; 503 while loading is not.
    return "rejected" if response.status_code in (401, 403) else "unknown"


# -- connecting --------------------------------------------------------------


def connect(
    *,
    run: Callable[[list[str]], int],
    capture: Callable[[list[str]], tuple[int, str]],
    probe: Callable[[str], str],
    say: Callable[[str], None],
    confirm: Callable[[str], bool],
    check_token: Callable[[str, str], str],
    url: str,
    program: str = "transcribe",
) -> str:
    """Makes sure that eyeball has a token, then gives what `probe` says of the
    service: "ready", "loading", "error" or "unreachable". "failed" when there
    is no token; `say` was told why. `url` counts where none is saved."""
    saved = _saved_voice()
    verdict = "rejected"
    if saved is not None:
        url = saved[0] or url
        # Only a plain refusal replaces the token; a 503 or a dead service is "unknown".
        verdict = check_token(url, saved[1])
    if verdict != "rejected":
        if verdict == "accepted":
            say("Keeping the transcribe token eyeball already has.")
        else:
            say("Keeping the saved transcribe token; transcribe could not confirm it just now.")
        return probe(url)
    code, listing = capture([program, "token", "list"])
    if code != 0:
        say("`transcribe token list` failed, so eyeball cannot tell whether it has a token.")
        return "failed"
    if APP in listing.split():
        say(
            "transcribe already has a token for eyeball that this machine "
            "does not hold. Replacing it revokes the old one, so any other "
            "eyeball using it stops working until it runs voice-setup."
        )
        if not confirm("Revoke it and create a new one?"):
            say("Left as is; no token saved. Voice stays off.")
            return "failed"
        if run([program, "token", "revoke", APP]) != 0:
            say("`transcribe token revoke eyeball` failed.")
            return "failed"
    code, out = capture([program, "token", "add", APP])
    token = out.strip()
    if code != 0 or not token:
        say("`transcribe token add eyeball` failed.")
        return "failed"
    save_voice_user(url, token)
    say("Saved a transcribe token for eyeball.")
    return probe(url)


def run_voice_setup(
    *,
    which: Callable[[str], str | None],
    run: Callable[[list[str]], int],
    capture: Callable[[list[str]], tuple[int, str]],
    probe: Callable[[str], str],
    say: Callable[[str], None],
    ask: Callable[[str], str],
    check_token: Callable[[str, str], str],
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

    def confirm(question: str) -> bool:
        try:
            answer = ask(f"{question} [y/N] ")
        except EOFError:
            answer = ""
        return answer.strip().lower() in ("y", "yes")

    status = connect(
        run=run, capture=capture, probe=probe, say=say, confirm=confirm,
        check_token=check_token, url=url)
    if status == "failed":
        return 1
    if status == "ready":
        say("transcribe is ready.")
    elif status == "loading":
        say("transcribe is running but still loading its model; voice works once it is ready.")
    elif status == "error":
        say(
            "transcribe answered but reports a problem; check "
            "`systemctl --user status transcribe`. The settings are saved."
        )
    else:
        say(
            "transcribe is not reachable. Start it with "
            "`systemctl --user enable --now transcribe`; the settings are saved."
        )
    say(
        "Restart your repos from the manager page, or restart `eyeball serve`."
    )
    return 0
