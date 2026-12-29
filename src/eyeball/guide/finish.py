"""The end of the guided setup: what changed takes effect, the page opens, and
the person hears what works. What has to restart is read from the manager, so
this also finishes what an interrupted setup left."""

from __future__ import annotations

import os
import pwd
import shlex
import shutil
import subprocess
import time
from pathlib import Path

from .. import adoption, catalogue, cli, hostservers, manager_app
from ..devices import PAIR_TTL_SECONDS
from ..repobook import Repo
from ..runner import DetachedManager, RunnerError, SystemdManager, SystemdRunner
from . import phone, project, qr, voice
from .managerapi import ApiError
from .person import Stop, has_screen, plain
from .service import ANSWERS_ON, answers, show_the_way_back
from .state import ADD_LATER, GO_ON, Setup

_INSTALL = "curl -fsSL https://antoniobruchi.dev/install/eyeball.sh | bash"
_TLS_DOCS = "https://github.com/antoniobruchidev/eyeball/blob/main/docs/tls.md"
_ANSWER_SECONDS = 30.0
_START_SECONDS = 30.0
_BROWSER_SECONDS = 3.0
_POLL_SECONDS = 1.0
_LOOK_SECONDS = 5.0  # for one look at the devices
_SILENT_SECONDS = 30.0  # without an answer, before the wait for a device ends
_TOO_OLD = (0, 404, 405)  # it is not answering, or doesn't know the request
_NOT_LET_IN = ("Letting in another computer, to see the page there", ADD_LATER)
_SEE_THE_END = "see the end"
# The code of a computer's link, in characters; a very long name makes a larger one.
_CODE_WIDTH, _CODE_LINES = 65, 33
# Above the code, and no wider than it, so that both fit in the same window.
_ABOVE_THE_CODE = """\
Scan it with your phone's camera. Needs the app, {app} or newer.
It works once, for {minutes} minutes. Keep it private, also as a photo.
For a new one: Connect phone on the repo manager's page."""
_AROUND_THE_CODE = _ABOVE_THE_CODE.count("\n") + 2  # and the question under it


def run(s: Setup) -> None:
    # What earlier steps said, which may not be true any more.
    unchecked = [ANSWERS_ON, *project.WHAT_RUNS, phone.OPEN, voice.WORKS]
    try:
        last = _finish(s, unchecked)
    except ApiError as why:
        if why.status == 0:
            show_the_way_back(s)
            raise Stop("The repo manager does not answer any more. To see why, run: "
                       f"{s.manager_log}\n{GO_ON}") from why
        s.person.say(f"The repo manager could not be asked about the rest: {why.detail}")
        _forget(s, *unchecked)
        s.skipped.append(("Checking that everything works", "run eyeball setup"))
        _sum_up(s, [])
        s.person.gap()
        show_the_way_back(s)
        raise Stop("To see what is wrong with the repo manager, run: "
                   f"{s.manager_log}\n{GO_ON}") from why
    _sum_up(s, last)


def _finish(s: Setup, unchecked: list[str]) -> list[str]:
    """Gives what comes after the summary."""
    _restart_the_manager(s)  # first: an old one may not know what follows
    settings = s.api.call("GET", "/api/settings")
    waiting = _restart_projects(s)
    listed = s.api.call("GET", "/api/repos")
    project.look_again(s, listed["repos"])
    restarted_by_hand = _name_what_they_run(s, listed["repos"])
    reached = _look_at_the_phone(s, settings, listed["machine"])
    if reached:
        _look_at_the_projects_ports(s, settings, listed)
    _look_at_voice(s, settings, listed["repos"], waiting)
    unchecked.clear()
    explain_the_phone = reached and not s.upgraded
    # A browser that opens may cover the terminal, so the code comes first. Without
    # a screen nothing opens, and the browser over there has to be let in first: a
    # phone let in by the code would end that wait.
    if explain_the_phone and has_screen():
        _show_the_phones_code(s)
    _open_the_page(s, listed, reached)
    if explain_the_phone:
        if not has_screen():
            _show_the_phones_code(s)
        if settings["voice"] and not settings["network"]["tls_cert"]:
            s.person.say("The microphone works in the phone app. In a phone's browser it needs "
                         f"https as well: {_TLS_DOCS}")
    last = []
    if restarted_by_hand:
        last.append("A restart of Eyeball closes the terminals that are open in it. Finish your "
                    "work there first.")
    if any(how == _SEE_THE_END for _, how in s.skipped):
        last.append("Projects do not restart from a terminal inside Eyeball, as that would end "
                    "this setup.\nIn a terminal outside Eyeball, run: eyeball setup")
    return last


# -- the manager -----------------------------------------------------------------


def _restart_the_manager(s: Setup) -> None:
    """Only where it is needed: a step marked it, or an interrupted setup left
    something that shows."""
    network = s.book.read().settings.network
    try:
        machine, lost = s.api.call("GET", "/api/repos")["machine"], False
    except ApiError as why:
        if why.status not in _TOO_OLD:
            raise
        machine, lost = {}, True
    running = hostservers.manager()
    # Where it could not listen as saved, a restart helps only after a change.
    elsewhere = (not machine.get("network_error")
                 and machine.get("network_host", network.host) != network.host)
    outdated = running is not None and running.version != cli.eyeball_version()
    if not (s.restart_manager or lost or machine.get("restart_needed") or elsewhere or outdated):
        return
    left = "Restarting the repo manager", f"open {s.api.page} and click Restart the manager"
    s.person.say("Restarting the repo manager. This can take half a minute.")
    before = machine.get("instance")
    try:
        s.api.call("POST", "/api/restart")
    except ApiError as why:
        if why.status not in _TOO_OLD:
            s.person.say(f"The repo manager was not restarted: {why.detail}")
            s.skipped.append(left)
            return
        _restart_from_outside(s)
    if answers(s, s.api, network, _ANSWER_SECONDS,
               lambda listed: listed["machine"].get("instance") != before):
        s.person.say("The repo manager has restarted.")
        return
    try:
        s.api.call("GET", "/api/repos")
    except ApiError as why:
        show_the_way_back(s)
        raise Stop("The repo manager does not answer after its restart. To see why, run: "
                   f"{s.manager_log}\n{GO_ON}") from why
    s.person.say("The repo manager has not restarted. The one from before still answers.")
    s.skipped.append(left)


def _restart_from_outside(s: Setup) -> None:
    """Neither way ends a project, or a terminal in one: each project is a
    service or a process group of its own."""
    try:
        if isinstance(s.runner, SystemdRunner):
            SystemdManager().request_restart()
        else:
            process = DetachedManager()
            process.restart(process.NAME)
    except RunnerError as why:  # whether it answers all the same is seen next
        s.person.say(f"The repo manager could not be restarted: {why}")


# -- the projects ----------------------------------------------------------------


def _restart_projects(s: Setup) -> set[str]:
    """Those that still have to restart at the end."""
    waiting = [row for row in _once_started(s) if _has_to_restart(s, row)]
    if not waiting:
        return set()
    if s.in_eyeball_terminal:
        # A later run knows only what the manager's list tells.
        seen = sorted(row["slug"] for row in waiting if _is_marked(row))
        if seen:
            s.skipped.append((f"Restarting {', '.join(seen)}", _SEE_THE_END))
        s.skipped.extend(_by_hand(s, row) for row in waiting if not _is_marked(row))
        return {row["slug"] for row in waiting}
    restarted = _restart_those_agreed_to(s, waiting)
    up = _come_up(s, restarted)
    left = set()
    for row in waiting:
        slug = row["slug"]
        if slug not in restarted:
            s.skipped.append(_by_hand(s, row))
            left.add(slug)
        elif slug not in up:
            s.skipped.append((f"Starting {slug} again after its restart",
                              f"open {s.api.page} to see how it is and to start it"))
            left.add(slug)
    return left


def _once_started(s: Setup) -> list[dict]:
    """The list, after a while for a project that is still on its way up: it
    may have read the settings before they changed."""
    def settled(listed: dict) -> bool:
        return not any(row["slug"] in s.restart_repos and row["state"] == "starting"
                       for row in listed["repos"])

    listed = s.api.call("GET", "/api/repos")
    if not s.in_eyeball_terminal and not settled(listed):
        s.api.wait_for(settled, _START_SECONDS)
        listed = s.api.call("GET", "/api/repos")
    return listed["repos"]


def _has_to_restart(s: Setup, row: dict) -> bool:
    """After an upgrade each one from before does: its version may not tell."""
    slug = row["slug"]
    if row["state"] == "running":
        return (_is_marked(row) or slug in s.restart_repos
                or (s.upgraded and slug not in s.started_here))
    return row["state"] == "starting" and slug in s.restart_repos


def _is_marked(row: dict) -> bool:
    return row["restart_needed"] or row["outdated"]


def _restart_those_agreed_to(s: Setup, waiting: list[dict]) -> set[str]:
    """No terminal ends that the person was not told of. A question can stay
    open for long and restarts run one after another, so each project is counted
    again right before its own, and asked about again if there are more."""
    restarted = set()
    agreed, asked = [], []
    for row in waiting:
        count = _terminals(row)
        (asked if count != 0 or row["slug"] not in s.started_here else agreed).append((row, count))
    while agreed or asked:
        more = []
        for row, told in agreed:
            count = _terminals(row)
            if told is not None and (count is None or count > told):
                more.append((row, count))
                continue
            try:
                if _restart(s, row, confirm=told != 0):
                    restarted.add(row["slug"])
            except ApiError as why:
                if "sessions" not in why.body:
                    raise
                more.append((row, why.body["sessions"]))
        asked += more
        agreed = asked if asked and _agreed(s, asked) else []
        asked = []
    return restarted


def _terminals(row: dict) -> int | None:
    return manager_app.open_sessions(Repo(row["slug"], row["path"]), row["port"])


def _agreed(s: Setup, asked: list[tuple[dict, int | None]]) -> bool:
    def terminals(count: int | None) -> str:
        if count is None:
            return "it may have open terminals or chats"
        return f"{count or 'no'} open {'terminal or chat' if count == 1 else 'terminals or chats'}"

    s.person.say("\n".join([
        "These projects have to restart before they use the new version or the new settings:",
        *(f"  {row['slug']}: {terminals(count)}" for row, count in asked)]))
    s.person.forget_typed()
    return s.person.yes("Restart them now? Their open terminals and chats end.")


def _restart(s: Setup, row: dict, confirm: bool) -> bool:
    """Whether it restarted. Raises only for terminals that nobody agreed to
    end, and when the manager is gone."""
    s.person.say(f"Restarting {row['slug']}. This can take half a minute.")
    before = _process(row)
    try:
        s.api.call("POST", f"/api/repos/{row['slug']}/restart", {"confirm": confirm})
    except ApiError as why:
        if "sessions" in why.body:
            raise
        if why.status == 0 and _restarted_all_the_same(s, row, before):
            return True
        s.person.say(f"{row['slug']} was not restarted: {why.detail}")
        return False
    return True


def _process(row: dict) -> tuple[int, str] | None:
    return next(((one.pid, one.signature) for one in hostservers.live()
                 if one.slug == row["slug"]), None)


def _restarted_all_the_same(s: Setup, row: dict, before: tuple[int, str] | None) -> bool:
    """After an answer that got lost. One that is down counts too: the one from
    before has ended, and whether it comes up is seen next."""
    now = next((one for one in s.api.call("GET", "/api/repos")["repos"]
                if one["slug"] == row["slug"]), None)
    if now is None:
        return False
    if now["state"] != "running":
        return True
    after = _process(row)
    if before and after:
        return before != after
    return _is_marked(row) and not _is_marked(now)


def _come_up(s: Setup, slugs: set[str]) -> set[str]:
    """Which of them run. The manager answers a restart only once the server
    from before has ended, so one that runs is the new one."""
    if not slugs:
        return set()

    def up(listed: dict) -> set[str]:
        return {row["slug"] for row in listed["repos"]
                if row["slug"] in slugs and row["state"] == "running"}

    listed = s.api.wait_for(lambda listed: up(listed) == slugs, _START_SECONDS)
    return up(listed or s.api.call("GET", "/api/repos"))


def _by_hand(s: Setup, row: dict) -> tuple[str, str]:
    return f"Restarting {row['slug']}", f"open {s.api.page} and click {_button(row)}"


def _button(row: dict) -> str:
    """As the manager's page has it."""
    reasons = [word for word, key in (("update", "outdated"), ("apply", "restart_needed"))
               if row[key]]
    return f"Restart to {' and '.join(reasons)}" if reasons else "Restart"


# -- what the person runs without the manager ---------------------------------------


def _name_what_they_run(s: Setup, rows: list[dict]) -> bool:
    """Whether something is left for the person to restart. After an upgrade it
    has lost the files that it runs from. Setup only names it: nobody was asked
    about its open terminals, or knows how it was started."""
    elsewhere = [row for row in rows
                 if row["state"] == "running_elsewhere" and (row["outdated"] or s.upgraded)]
    live = hostservers.live() if s.upgraded else []
    units = {unit: [one for one in live if _runs_in(unit, one.pid)]
             for unit in (_their_running_services() if s.upgraded else [])}
    known = [one for inside in units.values() for one in inside]
    known += [one for one in live if _is_from_now(s, one)]
    left = [(f"Updating {plain(unit)}, a service of your own",
             f"run systemctl --user restart {shlex.quote(plain(unit))}")
            for unit, inside in units.items()
            if not inside or not all(_is_from_now(s, one) for one in inside)]
    for row in rows:
        own = catalogue.find_entries(Repo(row["slug"], row["path"]), live)
        if row in elsewhere and not (own and all(one in known for one in own)):
            left.append((f"Updating {row['slug']}, which was not started by the repo manager",
                         "restart it where you started it"))
        known += own
    left += [(f"Updating Eyeball for {plain(one.repo)} on port {one.port}, which was not started "
              "by the repo manager", "restart it where you started it")
             for one in live if one not in known and not _is_the_managers(s, one)]
    s.skipped.extend(left)
    if s.upgraded and _is_from_before_the_manager(s, live):
        s.skipped.append(("The new instructions for Claude in each of your projects",
                          "in the folder of each project, run eyeball init"))
    return bool(left)


def _their_running_services() -> list[str]:
    try:
        return [unit for unit in adoption.find_units(subprocess.run) if _is_running(unit)]
    except RunnerError:
        return []  # their servers are on record all the same


def _is_running(unit: str) -> bool:
    try:
        return adoption.unit_state(unit, subprocess.run)[0] in ("active", "activating", "reloading")
    except (RunnerError, LookupError, TypeError, ValueError):
        return False


def _is_from_now(s: Setup, one: hostservers.Entry) -> bool:
    """Whether it was restarted since the upgrade, as far as its version tells."""
    return s.from_release and one.version == cli.eyeball_version()


def _is_the_managers(s: Setup, one: hostservers.Entry) -> bool:
    """It can run on after its project was lost from the list."""
    try:
        return bool(one.slug) and s.runner.pid(one.slug) == one.pid
    except RunnerError:
        return False


def _is_from_before_the_manager(s: Setup, live: list[hostservers.Entry]) -> bool:
    """0.1.0 came from a folder, and recorded no version. What it wrote into the
    projects is not renewed by itself."""
    return (s.previous is not None and not s.from_release) or any(
        not one.version for one in live)


def _runs_in(unit: str, pid: int) -> bool:
    """Whether systemd counts the process to this service, also one that a
    script or another program started there."""
    try:
        groups = Path(f"/proc/{pid}/cgroup").read_text()
    except OSError:
        return False
    return any(unit in line.split("/") for line in groups.splitlines())


# -- what works now ----------------------------------------------------------------


def _forget(s: Setup, *starts: str) -> None:
    """Drops lines that a step said would work."""
    s.works[:] = [line for line in s.works if not line.startswith(starts)]


def _replace(s: Setup, line: str | None, left: tuple[str, str] | None,
             *stale: tuple[str, str]) -> None:
    """Puts what is true now in the place of what a step said before the restart."""
    if line is not None:
        s.works.append(line)
    s.skipped[:] = [other for other in s.skipped if other not in stale]
    if left is not None:
        s.skipped.append(left)


def _look_at_the_phone(s: Setup, settings: dict, machine: dict) -> bool:
    """Whether other devices reach the running manager. Says what is missing."""
    host = settings["network"]["host"]
    _forget(s, phone.OPEN)
    if not phone.is_open(settings) or not settings["terminal_password"]:
        return False
    problem = left = None
    if machine["network_error"]:
        problem, left = machine["network_error"], phone.bad_address(s)
    elif machine["restart_needed"] or machine["network_host"] != host:
        # What is left to do is noted with the restart.
        problem = "Other devices reach Eyeball once the repo manager has restarted."
    elif host == cli.TAILSCALE and machine["tailscale"] is None:
        problem = "Your other devices cannot reach Eyeball: Tailscale is not connected here."
        left = None if s.upgraded else phone.NOT_CONNECTED
    elif host == cli.TAILSCALE and not phone.answers_on_tailscale(
            machine["tailscale"], s.api.port, bool(settings["network"]["tls_cert"])):
        problem = _says_nothing_there("Eyeball", s.api.port, s.manager_log)
        left = ("Reaching Eyeball from other devices", f"to see why not, run {s.manager_log}")
    if problem is not None:
        s.person.say(problem)
    _replace(s, phone.open_line(host) if problem is None else None, left,
             phone.NOT_CONNECTED, phone.bad_address(s))
    return problem is None


def _says_nothing_there(what: str, port: int, log: str) -> str:
    return (f"{what} does not answer on this computer's Tailscale address, so your other devices "
            f"cannot open it now. Perhaps another program uses port {port} there. To see why, "
            f"run: {log}")


def _look_at_the_projects_ports(s: Setup, settings: dict, listed: dict) -> None:
    """Says which projects should answer on Tailscale but do not. One with an
    address of its own may be somewhere else."""
    if settings["network"]["host"] != cli.TAILSCALE:
        return
    for row in listed["repos"]:
        slug = row["slug"]
        if (row["state"] != "running" or not row["remote"] or row["custom_address"]
                or row["restart_needed"] or phone.answers_on_tailscale(
                    listed["machine"]["tailscale"], row["port"], row.get("secure", False))):
            continue
        log = s.runner.log_command(slug)
        s.person.say(_says_nothing_there(slug, row["port"], log))
        s.skipped.append((f"Reaching {slug} from other devices", f"to see why not, run {log}"))


def _look_at_voice(s: Setup, settings: dict, rows: list[dict], waiting: set[str]) -> None:
    _forget(s, voice.WORKS)
    if not (settings["voice"] and settings["terminal"]):
        return
    status, problem = voice.as_projects_see_it()
    if problem is not None:
        s.person.say(f"Voice is on, but {problem}.")
    elif waiting:
        s.person.say("Voice works in your projects once all of them have restarted.")
    elif status != "ready":
        s.person.say("Voice works once transcribe has finished loading its model.")
    line = None
    if problem is None and status == "ready" and not waiting:
        # Those have the settings of whoever started them, which nobody here knows.
        others = [row["slug"] for row in rows if row["state"] == "running_elsewhere"]
        if not others:
            line = voice.WORKS
        elif len(others) < len(rows):
            line = f"{voice.WORKS}, except {', '.join(others)}"
        s.skipped.extend((f"Voice in {slug}, which was not started by the repo manager",
                          "turn it on where you started it") for slug in others)
    _replace(s, line, voice.BROKEN if problem is not None else None, voice.BROKEN)


# -- the page ----------------------------------------------------------------------


def _open_the_page(s: Setup, listed: dict, reached: bool) -> None:
    if has_screen():
        if _browser_opens(s.api.page):
            s.person.say(f"The repo manager's page opens in your browser: {s.api.page}")
        else:
            s.person.say(f"Open this address in your browser: {s.api.page}")
    elif not (reached and _let_a_device_in(s, listed["machine"]["name"])):
        _tell_the_tunnel(s, listed)


def _browser_opens(address: str) -> bool:
    """Whether xdg-open took it. It gets a session of its own: neither Ctrl-C
    here nor closing this terminal should end a browser that it starts."""
    program = shutil.which("xdg-open")
    if program is None:
        return False
    try:
        started = subprocess.Popen(
            [program, address], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return False
    try:
        return started.wait(_BROWSER_SECONDS) == 0
    except subprocess.TimeoutExpired:
        started.returncode = 0  # nobody waits for it; without this Python warns
        return True  # some stay as long as the browser


def _tell_the_tunnel(s: Setup, listed: dict) -> None:
    rows = sorted(listed["repos"], key=lambda row: row["state"] != "running")
    ports = [s.api.port]
    if rows:
        ports += [port for port in (rows[0]["port"], rows[0]["preview_port"]) if port]
    s.person.say("This computer has no screen. To see the page on another computer that can "
                 "connect here with ssh, run this there and leave it open:")
    _show_ssh(s, ports, listed["machine"]["name"])
    s.person.say(f"Then open {s.api.page} in the browser there.")


def _show_ssh(s: Setup, ports: list[int], computer: str) -> None:
    """On the terminal only, as it names the person and the computer."""
    forwards = [word for port in ports for word in ("-L", f"{port}:127.0.0.1:{port}")]
    s.person.show("    " + shlex.join(["ssh", *forwards, f"{_account()}@{computer}"]))


def _account() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return "you"


# -- the phone's code ----------------------------------------------------------------


def _show_the_phones_code(s: Setup) -> None:
    """The code that pairs a phone with this whole computer. The link in it
    holds the owner token: it is drawn on a terminal and goes nowhere else."""
    page = "on the repo manager's page, click Connect phone"
    page += (f": {s.api.page}" if has_screen()
             else ". There it asks for your terminal password first.")
    if not s.person.stdout.isatty():
        s.person.say(f"The code for your phone is shown only on a terminal. To get one, {page}")
        return
    if not s.opened_now and not s.person.yes("Show a code to connect a phone now?"):
        s.person.say(f"For a code later, {page}")
        return
    cannot = f"This terminal is not able to show the code for your phone. To get it, {page}"
    # Before the link is asked for: no code is made that nobody gets to see.
    if os.environ.get("TERM") == "dumb" or not _can_write(s.person.stdout, qr.BLOCK):
        s.person.say(cannot)
        return
    if not _make_room(s):
        s.person.say(f"The window is still too small for the code. To get it, {page}")
        return
    try:
        answer = s.api.call("GET", "/api/phone-link")
    except ApiError as why:
        if why.status == 0:
            raise
        s.person.say(f"No code for your phone could be made: {why.detail}")
        s.skipped.append(("Connecting your phone",
                          f"open {s.api.page} and click Connect phone"))
        return
    columns, lines = _size(s.person.stdout)
    code = qr.draw(answer["link"], columns)
    if code is None or code.count("\n") + 1 + _AROUND_THE_CODE > lines:
        s.person.say(f"This window is too small for the code for your phone. To get it, {page}")
        return
    s.person.gap()
    s.person.say(_ABOVE_THE_CODE.format(app=answer["app"], minutes=PAIR_TTL_SECONDS // 60))
    s.person.show(code)
    s.person.forget_typed()  # or an Enter from during the restarts takes the code away
    s.person.ask("Press Enter to go on.")


def _make_room(s: Setup) -> bool:
    """Whether the window holds the code, after one request to make it larger."""
    height = _CODE_LINES + _AROUND_THE_CODE

    def fits() -> bool:
        columns, lines = _size(s.person.stdout)
        return columns >= _CODE_WIDTH and lines >= height

    if fits():
        return True
    s.person.say("This window is too small to show the code for your phone. Make it larger, at "
                 f"least {_CODE_WIDTH} characters wide and {height} lines high, or make its "
                 "text smaller.")
    s.person.forget_typed()
    s.person.ask("Press Enter when the window is larger.")
    return fits()


def _size(stream) -> tuple[int, int]:
    """Columns and lines. A terminal that does not say, such as a serial
    console that answers 0, counts as 80 by 24."""
    try:
        columns, lines = os.get_terminal_size(stream.fileno())
    except (OSError, ValueError):
        columns, lines = 0, 0
    return columns or 80, lines or 24


def _can_write(stream, text: str) -> bool:
    """A terminal set to an old character set has no half blocks."""
    try:
        text.encode(getattr(stream, "encoding", None) or "utf-8")
    except (UnicodeEncodeError, LookupError):
        return False
    return True


# -- letting a device in -------------------------------------------------------------


def _let_a_device_in(s: Setup, computer: str) -> bool:
    """False when there is no link to open. Without a screen nobody but setup
    can let the first device in; that one can let in others."""
    try:
        link = s.api.call("GET", "/api/login-link")["url"]
    except ApiError as why:
        if why.status == 0:
            raise
        s.person.say(f"No other device can open the page now: {why.detail}")
        return False
    s.person.say("This computer has no screen. To see the repo manager's page, open this link on "
                 "your other computer. Keep the link to yourself: it lets a device ask to come "
                 "in.")
    s.person.show(f"    {link}")
    try:
        _wait_for_a_device(s, computer)
    except KeyboardInterrupt:
        s.person.show("")  # after the ^C
        s.person.say("Nobody else was let in.")
        s.skipped.append(_NOT_LET_IN)
    return True


def _wait_for_a_device(s: Setup, computer: str) -> None:
    told = told_refused = False
    silent_since = None
    while True:
        start = time.monotonic()
        try:
            answer = s.api.call("GET", "/api/devices", timeout=_LOOK_SECONDS)
            devices = [one for one in answer["devices"]
                       if one["kind"] == "owner"]
            silent_since = None
        except ApiError as why:
            silent_since = start if silent_since is None else silent_since
            if why.status or time.monotonic() - silent_since >= _SILENT_SECONDS:
                raise
            devices = []
        pending = [one for one in devices if one["state"] == "pending"]
        for one in pending:
            if _ask_about(s, one) is False and not told_refused:
                told_refused = True
                _tell_the_refused(s, computer)
        if pending:
            continue  # look at what the answers changed
        if any(one["state"] == "allowed" for one in devices):
            return
        if not told:
            told = True
            s.person.say("Waiting for it to open the link. To go on without it, press Ctrl-C.")
        if devices and not told_refused:  # from an earlier run
            told_refused = True
            s.person.say("Every browser that has asked so far was refused.")
            _tell_the_refused(s, computer)
        time.sleep(_POLL_SECONDS)


def _tell_the_refused(s: Setup, computer: str) -> None:
    """A refusal lasts: the link alone does nothing more in that browser."""
    s.person.say("A browser that was refused cannot ask again. If it was yours, open the link in "
                 "a private window or another browser.\n"
                 "Or, if that computer can connect here with ssh, run this there and leave it "
                 "open:")
    _show_ssh(s, [s.api.port], computer)
    s.person.say(f"Then open {s.api.page} there, click Devices, and click Forget next to the one "
                 "that is denied. After that, open the link again.")


def _ask_about(s: Setup, device: dict) -> bool | None:
    """Whether it was let in; None if the answer did not count."""
    # Both are what the device says or shows of itself; neither goes in the log.
    s.person.show(f"A device asks to come in: {plain(device['name'])}, "
                  f"from {plain(device['last_ip'])}")
    s.person.say("A device that is let in can see your projects, and with your terminal password "
                 "it can also run commands here. Say yes only if it is yours.")
    s.person.forget_typed()
    allowed = s.person.yes("Let it in?")
    path = f"/api/devices/{device['id']}"
    try:
        if allowed:
            s.api.call("POST", f"{path}/allow", {"name": device["name"]})
        else:
            s.api.call("POST", f"{path}/deny")
    except ApiError as why:
        if why.status != 404:
            raise
        s.person.say("That device has asked again since, so the answer did not count.")
        return None
    s.person.say("It was let in." if allowed else "It was not let in.")
    return allowed


# -- the summary -------------------------------------------------------------------


def _sum_up(s: Setup, last: list[str]) -> None:
    left_out = dict.fromkeys(f"{what} ({how})" for what, how in s.skipped)
    for title, lines in (("What works:", s.works), ("What was left out:", left_out)):
        if lines:
            s.person.gap()
            s.person.say("\n".join([title, *(f"  {line}" for line in lines)]))
    s.person.gap()
    s.person.say(f"To upgrade Eyeball later, run: {_INSTALL}\n"
                 "To remove Eyeball, run: eyeball uninstall")
    for line in last:
        s.person.gap()
        s.person.say(line)
