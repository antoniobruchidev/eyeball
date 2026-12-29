#!/usr/bin/env python3
"""What scripts/vm-test.sh does in the machine: it uses the installer as a person would, through a real
terminal, and then checks the machine itself. Standard library only.

To add a scenario, write a function that takes a Machine and name it in SCENARIOS. Several can follow each
other on one machine, so a scenario that needs Eyeball installs it only when it is not there.

In a run's folder: <name>.terminal.txt (all that a terminal showed), questions.txt (each question with
what led to it, and the answer), checks.txt, and facts.txt (what the checks looked at)."""
import argparse
import codecs
import fcntl
import json
import os
import pty
import re
import select
import shlex
import signal
import struct
import subprocess
import sys
import termios
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_=>])")
# What the end of the output looks like while a program waits for an answer.
SURE = re.compile(r"(\[y/N\]|\[Y/n\]|\[sudo[^\n]*[Pp]assword[^\n]*:) ?$")
QUESTION = re.compile(r"(\? \[[^\]\n]*\]|\?|:) ?$")
SETTLE_S = 3.0  # a line that only may be a question is one when nothing follows it for this long
CTRL_C = b"\x03"

OLD, VERSION, NEWER, BROKEN, BROKEN_TOO = "0.1.0", "0.2.0", "0.2.1", "0.2.2", "0.2.3"  # as scripts/vm-test.sh makes them
COMMAND = "curl -fsSL https://antoniobruchi.dev/install/eyeball.sh | bash"
HOME = "/home/tester"
PROJECT = f"{HOME}/my-app"
CONFIG = f"{HOME}/.config/eyeball"
UNITS = f"{HOME}/.config/systemd/user"
TOOL = f"{HOME}/.local/share/uv/tools/eyeball"
MANAGER = 7307
SHOP = 7401  # the port of a second project, where there is one
MANAGER_UNIT = "eyeball-manager.service"
TRACEBACK = "Traceback (most recent"
OTHER_ADDRESS = "10.0.2.15"  # the machine's own on QEMU's network


class Unexpected(Exception):
    """The terminal did something that the scenario has no answer to."""

    def __init__(self, problem: str, asked: list["Asked"]):
        super().__init__(problem)
        self.asked = asked  # and answered, before it


@dataclass(frozen=True)
class Answer:
    question: str  # a pattern, searched in what was shown since the last answer
    reply: str
    secret: bool = False
    limit: int = 1  # asked more often than this, the answer is not being accepted


@dataclass
class Asked:
    text: str  # what was shown since the answer before, with the question at the end
    reply: str


@dataclass(frozen=True)
class Stop:
    """What happens to a program at work, once: a moment after a text is there. The delay is for a program that
    shows it before it waits. Until then no question is answered, so that it happens at that text."""
    pattern: str  # searched like an Answer's
    act: Callable[[Callable[[bytes], object]], object]  # it can type
    delay: float = 0.5


@dataclass
class Finished:
    code: int
    text: str  # without escape sequences
    asked: list[Asked] = field(default_factory=list)
    stopped: bool = False  # whether the Stop came to act
    at: str = ""  # what was shown then, since the last answer
    after: str = ""  # and what came after it


def use_terminal(command: list[str], answers: list[Answer], raw_log: Path | None = None, *,
                 stop: Stop | None = None, silence_s: float = 900, limit_s: float = 1800) -> Finished:
    """Runs a command in a terminal of its own and answers by the text of each question. The first
    pattern that matches counts. A question without an answer ends the command and raises Unexpected."""
    pid, terminal = pty.fork()
    if pid == 0:
        try:
            for ignored in (signal.SIGHUP, signal.SIGINT, signal.SIGPIPE):  # in the background, and that is inherited
                signal.signal(ignored, signal.SIG_DFL)
            os.execvp(command[0], command)
        finally:
            os._exit(127)
    fcntl.ioctl(terminal, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 240, 0, 0))
    decode = codecs.getincrementaldecoder("utf-8")("replace").decode
    shown, start, asked, used = "", 0, [], {}
    began = heard = time.monotonic()
    log = raw_log.open("wb") if raw_log else None
    ended = stopped = False
    since, at, acted = None, "", 0
    try:
        while True:
            ready, _, _ = select.select([terminal], [], [], 0.1)
            now = time.monotonic()
            if stop and not stopped:
                new = _plain(shown[start:])
                since = (since or now) if re.search(stop.pattern, new) else None
                if since and now - since >= stop.delay:
                    stopped, at, start, acted = True, new, len(shown), len(shown)
                    stop.act(lambda keys: os.write(terminal, keys))
                    heard = time.monotonic()
                    continue
            if ready:
                try:
                    data = os.read(terminal, 65536)
                except OSError:  # Linux says so when the other side has closed
                    data = b""
                if not data:
                    ended = True
                    return Finished(_code(pid), _plain(shown), asked, stopped, at, _plain(shown[acted:]) if stopped else "")
                if log:
                    log.write(data)
                    log.flush()
                shown, heard = shown + decode(data), now
                continue
            if since and not stopped:
                continue
            new = _plain(shown[start:])
            if SURE.search(new) or (QUESTION.search(new) and now - heard > SETTLE_S):
                # One that may be given only so often makes room for the next that fits.
                fitting = [a for a in answers if re.search(a.question, new)]
                answer = next((a for a in fitting if used.get(a, 0) < a.limit), fitting[0] if fitting else None)
                if answer is None:
                    if SURE.search(new) or now - heard > 60:  # a program may print "...:" and then work
                        raise Unexpected(f"no answer to this question:\n{new[-2000:]}", asked)
                    continue
                used[answer] = used.get(answer, 0) + 1
                if used[answer] > answer.limit:
                    raise Unexpected(f"asked {used[answer]} times:\n{new[-2000:]}", asked)
                asked.append(Asked(new.strip(), "(the password)" if answer.secret else answer.reply or "(Enter)"))
                start, heard = len(shown), now
                os.write(terminal, answer.reply.encode() + b"\r")
            elif now - heard > silence_s or now - began > limit_s:
                raise Unexpected(f"no end after {now - began:.0f} s. The last lines:\n{new[-2000:]}", asked)
    finally:
        if log:
            log.close()
        if not ended:
            _end(pid)
        os.close(terminal)


def _end(pid: int) -> None:
    """Hangs up, as a closed terminal does, and kills a program that takes no notice."""
    os.kill(pid, signal.SIGHUP)
    end = time.monotonic() + SETTLE_S
    while time.monotonic() < end:
        if os.waitpid(pid, os.WNOHANG)[0]:
            return
        time.sleep(0.05)
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)


def _code(pid: int) -> int:
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


def _plain(text: str) -> str:
    """As a person sees it: without colours, and with only the last state of a progress bar."""
    text = ESCAPES.sub("", text).replace("\r\n", "\n")
    return "\n".join(line.rstrip("\r").rsplit("\r", 1)[-1] for line in text.split("\n"))


def printed_commands(text: str, after: str) -> list[str]:
    """The commands on the indented lines that follow the last line which holds `after`."""
    lines = text.split("\n")
    found = [number for number, line in enumerate(lines) if after in line]
    commands = []
    for line in lines[found[-1] + 1:] if found else []:
        if not line.startswith("    "):
            break
        commands.append(line.strip())
    return commands


def not_loopback(listeners: str) -> list[str]:
    """Of the lines of `ss -Hltnp`, the local addresses that other computers could reach."""
    addresses = [line.split()[3] for line in listeners.splitlines() if line.strip()]
    return [one for one in addresses if not one.startswith(("127.", "[::1]:"))]


def press_ctrl_c(pattern: str, delay: float = 0.5) -> Stop:
    return Stop(pattern, lambda type_: type_(CTRL_C), delay)


class Machine:
    def __init__(self, image: str, run: Path, port: int):
        self.image, self.run = image, run
        options = (run / "ssh_options").read_text().splitlines()
        self._ssh = ["ssh", "-F", "none", *options, "-p", str(port)]
        self.password = (run / "password").read_text().strip()
        self.failed = 0
        self.scenario = ""

    # --- in the machine ---

    def root(self, script: str, *, check: bool = True, timeout: float = 120, user: str = "root") -> str:
        """For looking. The script goes on standard input."""
        done = subprocess.run([*self._ssh, "-o", "BatchMode=yes", f"{user}@127.0.0.1", "bash -ls"], input=script,
                              capture_output=True, text=True, timeout=timeout)
        if check and done.returncode:
            raise RuntimeError(f"exit {done.returncode} from:\n{script}\n{done.stdout}{done.stderr}")
        return done.stdout.strip()

    def tester(self, script: str, *, check: bool = True, timeout: float = 120) -> str:
        return self.root(script, check=check, timeout=timeout, user="tester")

    def terminal(self, name: str, command: str, answers: list[Answer], stop: Stop | None = None, *,
                 user: str = "tester", folder: str = "", prefix: str = "") -> Finished:
        """The command as a person types it: in a login shell, on a terminal. It fails when any part of a pipe
        does: `curl | bash` would end well without a download."""
        name = f"{self.scenario}-{name}"
        self.note(f"$ {command}")
        password = Answer(r"\[sudo[^\n]*[Pp]assword[^\n]*: ?$", self.password, secret=True, limit=3)
        cd = f"cd {shlex.quote(folder)}; " if folder else ""
        script = f"{prefix}bash -lic {shlex.quote(f'set -o pipefail; {cd}{command}')}"
        try:
            finished = use_terminal([*self._ssh, "-tt", f"{user}@127.0.0.1", f"exec {script}"],
                                    [password, *answers], self.run / f"{name}.terminal.txt", stop=stop)
        except Unexpected as problem:
            self._keep_questions(name, command, "stopped by the test", problem.asked)
            raise
        self._keep_questions(name, command, f"ended with {finished.code}", finished.asked)
        return finished

    def _keep_questions(self, name: str, command: str, end: str, asked: list[Asked]) -> None:
        with (self.run / "questions.txt").open("a") as file:
            file.write(f"##### {name}: {command}\n##### {end}, {len(asked)} questions answered\n\n")
            for number, one in enumerate(asked, 1):
                file.write(f"--- {name} {number}\n{one.text}\n>>> {one.reply}\n\n")

    @contextmanager
    def logged_in(self) -> Iterator[None]:
        """tester has another terminal open meanwhile, as somebody at the computer has. Without that and without
        lingering, systemd ends all of the person's services some seconds after the last terminal closes."""
        session = subprocess.Popen([*self._ssh, "-o", "BatchMode=yes", "tester@127.0.0.1", "sleep infinity"],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            time.sleep(1)
            yield
        finally:
            session.terminate()
            session.wait()

    def reboot(self, probe: str) -> str:
        """Restarts the machine and returns what the shell text `probe` prints in it, run by the system at
        boot. It comes over the serial line, so that nobody has logged in by then."""
        serial = self.run / "serial.log"
        before = serial.stat().st_size
        self.root(f"""cat >/root/probe.sh <<'PROBE'
{probe}
PROBE
cat >/etc/systemd/system/vm-test-probe.service <<'UNIT'
[Unit]
After=multi-user.target
[Service]
ExecStart=/bin/bash -c 'text="$(bash /root/probe.sh 2>&1)"; printf "\\nPROBE<%%s>PROBE\\n" "$text" >/dev/ttyS0'
[Install]
WantedBy=default.target graphical.target
UNIT
systemctl enable -q vm-test-probe
systemd-run -q --on-active=1 systemctl reboot""")
        end = time.monotonic() + 420
        while time.monotonic() < end:
            time.sleep(2)
            with serial.open("rb") as file:
                file.seek(before)
                found = re.search(r"PROBE<(.*?)>PROBE", file.read().decode(errors="replace"), re.DOTALL)
            if found:
                self._wait_until_up()
                return found[1].replace("\r", "").strip()
        raise RuntimeError("the machine did not say anything within 7 minutes of its restart")

    def _wait_until_up(self) -> None:
        for _ in range(60):
            try:
                self.root("systemctl is-system-running --wait >/dev/null; true", timeout=60)
                return
            except (RuntimeError, subprocess.TimeoutExpired):
                time.sleep(2)
        raise RuntimeError("the machine does not answer after its start")

    def publish(self, version: str) -> None:
        """The same command installs this version from now on."""
        self.root(f"echo {version} >/srv/release/current")

    def slow(self, part: str | None) -> None:
        """Files with this in their address come slowly from now on."""
        self.root(f"echo {shlex.quote(part)} >/srv/release/slow" if part else "rm -f /srv/release/slow")

    def api(self, method: str, path: str, body: dict | None = None, port: int = MANAGER):
        """What Eyeball answers to a person at this computer."""
        data = f"-H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body))}" if body is not None else ""
        shown = self.root(f"curl -sS --fail-with-body -m 60 -X {method} -H 'X-Eyeball-Dashboard: 1' {data} "
                          f"http://127.0.0.1:{port}/api/{path}")
        return json.loads(shown) if shown else None

    # --- the results ---

    def note(self, text: str) -> None:
        print(text, flush=True)

    def fact(self, title: str, text: str) -> str:
        with (self.run / "facts.txt").open("a") as file:
            file.write(f"##### {self.scenario}: {title}\n{text}\n\n")
        return text

    def check(self, what: str, good: bool, detail: str = "") -> bool:
        self.failed += not good
        line = f"{'ok  ' if good else 'FAIL'}  {self.scenario}: {what}" + (f": {detail}" if detail else "")
        self.note(line)
        with (self.run / "checks.txt").open("a") as file:
            file.write(line + "\n")
        return good

    def need(self, what: str, done: Finished, code: int = 0) -> None:
        """Without this the rest of the scenario would test nothing."""
        if not self.check(what, done.code == code, f"exit {done.code}, {len(done.asked)} questions"):
            raise RuntimeError(f"{what} went wrong. The last lines:\n{done.text[-3000:]}")


# --- the questions ---

YES_NO = r"[^\n]*\[y/N\] ?$"
UV = r"installer of uv[\s\S]*Download and run it\? \[y/N\] ?$"
CLAUDE = r"installer of Claude Code[\s\S]*Download and run it\? \[y/N\] ?$"
LINGER = r"enable-linger[\s\S]*Run this command as administrator\? \[y/N\] ?$"
PASSWORD = r"\[sudo[^\n]*[Pp]assword[^\n]*: ?$"
FOLDER = r"Which project folder do you want to start with\?[^\n]*$"
SET_UP = r"Set up this project and start Eyeball for it\?" + YES_NO
START = r"Start Eyeball for this project\?" + YES_NO
PHONE = r"Will you use Eyeball from your phone or another computer\?" + YES_NO
VOICE = r"Do you want to talk to Claude by voice" + YES_NO
UPGRADE = r"Upgrade Eyeball [\d.]+ to [\d.]+\?" + YES_NO
REPLACE = r"Replace it with the release [\d.]+\?" + YES_NO
RESTART = r"Restart them now\?" + YES_NO
REMOVE = r"Remove Eyeball from this computer\?" + YES_NO
KEEP = r"Type delete to delete all of these, or press Enter to keep them: ?$"

DECLINED = [Answer(CLAUDE, ""), Answer(PHONE, ""), Answer(VOICE, "")]
WITH_PROJECT = [Answer(FOLDER, "~/my-app"), Answer(SET_UP, "y")]
PLAIN = [Answer(UV, "y"), *DECLINED, Answer(LINGER, ""), *WITH_PROJECT]
WITH_LINGER = [Answer(UV, "y"), *DECLINED, Answer(LINGER, "y"), *WITH_PROJECT]


# --- what a scenario needs, and what several look at ---

def make_project(m: Machine) -> None:
    """A small project, in git where the image has git."""
    m.tester(f"""[ -d {PROJECT} ] && exit 0
mkdir -p {PROJECT} && cd {PROJECT} && echo '# my app' >README.md
if command -v git >/dev/null; then
  git init -q . && git add . && git -c user.name=tester -c user.email=tester@example.com commit -qm first
fi""")


def make_history(m: Machine, port: int, title: str) -> None:
    """A check as Claude files it, with the person's verdict on it."""
    m.tester(f"""{TOOL}/bin/python - <<'PY'
from pathlib import Path
from eyeball import mcp_server
print(mcp_server.create_eyeball(Path("{PROJECT}"), "{title}", "http://localhost:3000/", "Look at the button"))
PY""")
    [task] = [one for one in m.api("GET", "tasks", port=port)["tasks"] if one["title"] == title]
    m.api("POST", f"tasks/{task['id']}/verdict", {"verdict": "fail", "note": "a note of the person"}, port=port)


def look_at_history(m: Machine, port: int, title: str, when: str) -> None:
    found = [one for one in m.api("GET", "tasks", port=port)["tasks"] if one["title"] == title]
    m.fact(f"the check {when}", json.dumps(found, indent=1))
    m.check(f"the check and its verdict are there {when}", len(found) == 1 and found[0]["status"] == "failed"
            and "a note of the person" in json.dumps(found), f"{len(found)} found")


def row_of(m: Machine) -> dict:
    return next((row for row in m.api("GET", "repos")["repos"] if row["path"] == PROJECT), {})


def ready(m: Machine, when: str, version: str = VERSION, *, project: bool = True, seconds: float = 40) -> dict:
    """The page and the project answer, both with this version. Gives the project's row."""
    m.root(f"for i in $(seq {int(seconds)}); do curl -fsS -m 3 -o /dev/null http://127.0.0.1:{MANAGER}/ 2>/dev/null && break; "
           "sleep 1; done")
    page = m.root(f"curl -sS -m 5 http://127.0.0.1:{MANAGER}/ 2>&1", check=False)
    if not m.check(f"the manager's page answers on {MANAGER} {when}", "<title>" in page and "<script" in page, page[:200].replace("\n", " ")
                   if "<title>" not in page else ""):
        return {}
    end = time.monotonic() + seconds
    while (row := row_of(m)).get("state") != "running" and project and time.monotonic() < end:
        time.sleep(1)
    listed = m.fact(f"the servers on record {when}", m.root(f"cat {CONFIG}/manager-running.json; cat {CONFIG}/servers/*.json", check=False))
    versions = re.findall(r'"version": *"([^"]*)"', listed)
    m.check(f"what runs is {version} {when}", bool(versions) and set(versions) == {version}, ", ".join(versions))
    if project:
        answer = m.root(f"curl -sS -m 5 http://127.0.0.1:{row.get('port')}/ 2>&1", check=False)
        m.check(f"the project answers on its port {when}", row.get("state") == "running" and "<title>" in answer,
                f"{row.get('state')}, port {row.get('port')}")
    return row


def testers_listeners(m: Machine) -> str:
    """Only what programs of tester listen on; the system's own, such as SSH, are not Eyeball's."""
    return m.root("""for pid in $(pgrep -u tester); do ss -Hltnp | grep "pid=$pid," ; done | sort -u; true""")


def look_at_listeners(m: Machine, when: str, ports: list[int]) -> None:
    listeners = m.fact(f"listeners {when}", testers_listeners(m))
    m.check(f"nothing listens beyond this computer {when}", bool(listeners) and not not_loopback(listeners),
            ", ".join(not_loopback(listeners)))
    refused(m, OTHER_ADDRESS, ports, when)


def reaches(m: Machine, address: str, port: int) -> str:
    """The status of an answer, or curl's own exit code: 7 is a refused connection."""
    return m.root(f"curl -s -m 5 -o /dev/null -w '%{{http_code}}' http://{address}:{port}/ || echo \" exit $?\"")


def refused(m: Machine, address: str, ports: list[int], when: str) -> None:
    found = {port: reaches(m, address, port) for port in ports}
    m.check(f"{address} refuses every port {when}", all(one.endswith("exit 7") for one in found.values()), str(found))


def look_at_leftovers(m: Machine, when: str) -> None:
    found = m.root("ls -d /tmp/eyeball* 2>/dev/null; pgrep -u tester -af 'install.sh|uv tool|uv-installer|curl|eyeball setup' "
                   "| grep -v pgrep; true")
    m.check(f"no temporary folder and no program of the installer is left {when}", not found, found.replace("\n", " | "))


def journal_of(m: Machine) -> list[tuple[str, str]]:
    """What tester's programs wrote, each line with the service it came from, if any."""
    lines = m.root("journalctl --no-pager -o json --output-fields=MESSAGE,_SYSTEMD_USER_UNIT _UID=1000", timeout=300)
    return [(one.get("_SYSTEMD_USER_UNIT") or "", _message(one.get("MESSAGE"))) for one in map(json.loads, lines.splitlines())]


def _message(value: object) -> str:
    if isinstance(value, list):  # bytes, where it is more than plain text
        return bytes(value).decode(errors="replace")
    return str(value or "")


def crashes(journal: list[tuple[str, str]]) -> int:
    """Without those of the broken release's manager, if it was tried on this machine: from its first crash until a
    manager starts well again. systemd tries it every 15 seconds, also just when uv puts the version before back."""
    found = sum(TRACEBACK in text for unit, text in journal if unit != MANAGER_UNIT)
    manager = "\n".join(text for unit, text in journal if unit == MANAGER_UNIT)
    for part in manager.split("Eyeball repo manager on "):
        before, broken, _ = part.partition("RuntimeError: scratch: this manager does not start")
        found += before.count(TRACEBACK) - bool(broken)
    return found


def look_for_crashes(m: Machine, when: str) -> None:
    """In the journal, in the logs of what runs without systemd, and on the terminals."""
    journal = journal_of(m)
    text = "\n".join(f"{unit}: {line}" for unit, line in journal)
    (m.run / f"{m.scenario}-journal.txt").write_text(text + "\n")
    m.check(f"the journal can be read {when}", bool(journal), f"{len(journal)} lines")
    m.check(f"no service of tester crashed {when}", not crashes(journal), f"{crashes(journal)} crashes")
    m.check(f"no restart of the manager is called a failure {when}", "did not restart the repo manager" not in text)
    logs = m.root(f"find {HOME} -path {HOME}/.cache -prune -o -name '*.log' -path '*eyeball*' -print")
    if logs:
        found = m.root("grep -l 'Traceback (most recent' " + " ".join(map(shlex.quote, logs.splitlines())) + "; [ $? -lt 2 ]")
        m.check(f"no crash is in a log {when}", not found, found or f"{len(logs.splitlines())} logs")
    shown = [file.name for file in m.run.glob(f"{m.scenario}-*.terminal.txt") if TRACEBACK in file.read_text(errors="replace")]
    m.check(f"no crash was shown on a terminal {when}", not shown, ", ".join(shown))


def look_for_secrets(m: Machine, when: str) -> None:
    """In the log of setup and the journal."""
    m.check(f"the log of setup is private {when}", m.root(f"stat -c %a {CONFIG}/setup.log {CONFIG}") == "600\n700",
            m.root(f"stat -c '%a %n' {CONFIG}/setup.log {CONFIG}").replace("\n", ", "))
    values = m.root(f"cat {CONFIG}/remote_token {CONFIG}/terminal_password 2>/dev/null; true").split()
    values = [one for one in values if len(one) >= 12] + [m.password, "a password for the terminal"]
    log = m.root(f"cat {CONFIG}/setup.log")
    (m.run / f"{m.scenario}-setup.log").write_text(log + "\n")
    journal = "\n".join(text for _, text in journal_of(m))
    for name, text in (("the log of setup", log), ("the journal", journal)):
        leaked = sum(value in text for value in values) + len(re.findall(r"token=(?!\*)[\w-]{8,}", text))
        m.check(f"no secret is in {name} {when}", bool(text) and not leaked, f"{leaked} found, of {len(values)} looked for")


def restart_from_the_page(m: Machine, when: str) -> None:
    """With the button on the manager's page."""
    asked = "systemctl --user show -p MainPID --value eyeball-manager.service"
    before = m.tester(asked)
    m.api("POST", "restart")
    after = m.tester(f"for i in $(seq 60); do now=$({asked}); [ $now != {before} ] && [ $now != 0 ] && break; sleep 1; done; echo $now")
    m.check(f"systemd restarts the manager from its page {when}", before not in ("", "0", after) and after != "0", f"process {before}, then {after}")


def files_in(m: Machine, folder: str) -> set[str]:
    return set(m.root(f"ls -A {folder}").split())


def own_files(m: Machine) -> set[str]:
    """What make_project put into the project."""
    return {"README.md", ".git"} if m.root("command -v git; true") else {"README.md"}


def look_at_files(m: Machine, what: str, folder: str, expected: set[str]) -> None:
    found = files_in(m, folder)
    m.check(what, found == expected, " ".join(sorted(found)))


def libraries(m: Machine) -> list[str]:
    """Of the installed Eyeball, with their versions, and its Python."""
    return m.root(f"""{TOOL}/bin/python - <<'PY'
import sys
from importlib.metadata import distributions
print("python", *sys.version_info[:3])
print(*sorted(f"{{one.metadata['Name']}}=={{one.version}}" for one in distributions()), sep="\\n")
PY""").splitlines()


def be_installed(m: Machine) -> dict:
    """With lingering, a project with a check, and a setting that is not the usual one."""
    m.publish(VERSION)
    if not m.root(f"[ ! -e {TOOL} ] || echo yes"):
        make_project(m)
        m.need("Eyeball is installed for this scenario", m.terminal("0-install", COMMAND, WITH_LINGER))
    m.root("loginctl enable-linger tester")  # `install` before this said no to it
    row = ready(m, "at the start", versions_now(m))  # an upgrade may have come before
    if not m.api("GET", "tasks", port=row["port"])["tasks"]:
        make_history(m, row["port"], "A check of the person")
        path = m.api("GET", "settings")["service_path"]
        m.api("PUT", "settings", {"service_path": f"{path}:/a/folder/of/the/person"})
    return row


def look_at_belongings(m: Machine, row: dict, when: str) -> None:
    look_at_history(m, row["port"], "A check of the person", when)
    path = m.api("GET", "settings")["service_path"]
    m.check(f"the changed setting is there {when}", path.endswith(":/a/folder/of/the/person"), path)


# --- scenarios ---

def install(m: Machine) -> None:
    """The command on a clean machine, with every optional step declined; then the command again."""
    make_project(m)
    with m.logged_in():
        began = time.monotonic()
        done = m.terminal("1-command", COMMAND, PLAIN)
        m.need(f"the install ends well, after {time.monotonic() - began:.0f} s", done)
        row = ready(m, "after the install")
        look_at_listeners(m, "after the install", [MANAGER, row["port"], row["preview_port"]])
        look_at_leftovers(m, "after the install")
        look_for_secrets(m, "after the install")
        m.check("nothing asked for administrator rights", "(the password)" not in [one.reply for one in done.asked])
        for left in ("Claude Code", "Starting with the computer", "from your phone or another computer", "by voice"):
            m.check(f"the summary says that this was left out: {left}", left in done.text.partition("What was left out:")[2])
        m.check("a new terminal finds the command", m.tester("command -v eyeball") == f"{HOME}/.local/bin/eyeball")
        m.fact("the project", m.root(f"cd {PROJECT} && cat .gitignore .mcp.json .claude/settings.json"))
        look_at_files(m, "the project is set up", PROJECT, own_files(m) | {".claude", ".eyeball", ".gitignore", ".mcp.json"})
        look_at_files(m, "Claude Code gets the skill and the hooks", f"{PROJECT}/.claude", {"settings.json", "skills"})
        restart_from_the_page(m, "after the install")
        ready(m, "after a restart from the page")
        again = m.terminal("2-again", COMMAND, [*DECLINED, Answer(LINGER, "")])
        m.check("the same command again finds Eyeball, and asks only about what was left out", again.code == 0
                and f"Eyeball {VERSION} is installed already" in again.text and not {FOLDER, SET_UP, UV} & asked_of(again),
                f"exit {again.code}, {len(again.asked)} questions")
        ready(m, "after the same command again")


def asked_of(done: Finished) -> set[str]:
    return {pattern for pattern in (UV, CLAUDE, LINGER, FOLDER, SET_UP, PHONE, VOICE, UPGRADE, RESTART)
            for one in done.asked if re.search(pattern, one.text)}


def reboot(m: Machine) -> None:
    """What was declined is added by `eyeball setup`, and then all of it starts without a login."""
    make_project(m)
    if not m.root(f"[ ! -e {TOOL} ] || echo yes"):
        m.need("Eyeball is installed for this scenario", m.terminal("0-install", COMMAND, PLAIN))
    if not m.root("ls /var/lib/systemd/linger | grep tester; true"):
        done = m.terminal("1-setup", "eyeball setup", [*DECLINED, Answer(LINGER, "y")])
        m.need("eyeball setup lets it start with the computer", done)
        m.check("it asked for the password that sudo wants", "(the password)" in [one.reply for one in done.asked])
    row = ready(m, "before the restart")
    booted = m.reboot(f"""for i in $(seq 90); do
  page="$(curl -sS -m 3 -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{MANAGER}/ 2>/dev/null)"
  project="$(curl -sS -m 3 -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{row['port']}/ 2>/dev/null)"
  [ "$page $project" = "200 200" ] && break
  sleep 1
done
echo "page: $page, project: $project, up: $(cut -d' ' -f1 /proc/uptime) s"
if sessions="$(loginctl list-sessions --no-legend)"; then echo "logged in: $(grep -v manager <<<"$sessions" | grep -c .)"
else echo "loginctl failed"; fi""")
    m.fact("after the restart, before anybody logs in", booted)
    m.check("after a restart both answer with nobody logged in", "page: 200, project: 200" in booted
            and "logged in: 0" in booted, booted.replace("\n", ", "))
    ready(m, "after the restart")


def lingers(m: Machine) -> str:
    """logind keeps it as a file, also for somebody who is not logged in."""
    return m.root("[ -d /var/lib/systemd ] && if [ -e /var/lib/systemd/linger/tester ]; then echo yes; else echo no; fi")


def interrupt(m: Machine) -> None:
    """Ctrl-C at one place after the other, each time with the same command, and then a run to the end."""
    make_project(m)

    def stop(name: str, answers: list[Answer], pattern: str, *, delay: float = 0.5, changed: bool = True) -> Finished:
        done = m.terminal(f"at-{name}", COMMAND, answers, press_ctrl_c(pattern, delay))
        end = done.text[-700:]
        asked_after = re.findall(r"[^\n]*(?:\[y/N\]|\[sudo|\? ?$)[^\n]*", done.after, re.MULTILINE)
        m.check(f"Ctrl-C came at {name}, and nothing was asked after it", done.stopped and not asked_after,
                f"{done.at.strip().splitlines()[-1:]}, then {asked_after}")
        m.check(f"Ctrl-C at {name} ends it with 130", done.code == 130, f"exit {done.code}")
        says = (COMMAND in end or "To go on, run: eyeball setup" in end) if changed else "Nothing was changed." in end
        m.check(f"Ctrl-C at {name} says how to go on" if changed else f"Ctrl-C at {name} says that nothing changed", says,
                "" if says else end)
        m.check(f"Ctrl-C at {name} shows no error of a program", "Traceback" not in done.text)
        time.sleep(1)
        look_at_leftovers(m, f"after Ctrl-C at {name}")
        return done

    with m.logged_in():
        stop("the question about uv", [], UV, changed=False)
        m.check("nothing is there yet", not m.root(f"ls -d {HOME}/.local {HOME}/.config 2>/dev/null; true"))
        uv = Answer(UV, "y")
        m.slow(".whl")
        stop("the download", [uv], "Downloading Eyeball", delay=3)
        m.slow(None)
        stop("uv's start", [], "Installing Eyeball with uv", delay=1)
        m.slow("cpython")
        stop("uv's work", [], r"Installing Eyeball with uv[\s\S]*(Resolved|Prepared|Downloading) ", delay=0.2)
        m.slow(None)
        no = [Answer(CLAUDE, "")]
        stop("the question about Claude Code", [], CLAUDE)
        stop("the question about starting with the computer", no, LINGER)
        done = stop("sudo's password", [*no, Answer(LINGER, "y")], PASSWORD)
        m.check("sudo did not get the password", "(the password)" not in [one.reply for one in done.asked])
        m.check("and nothing starts without a login", lingers(m) == "no", lingers(m))
        no.append(Answer(LINGER, ""))
        stop("the question about the folder", no, FOLDER)
        stop("the question about the project", [*no, WITH_PROJECT[0]], SET_UP)
        m.check("the project was not touched", not m.root(f"ls -d {PROJECT}/.eyeball {PROJECT}/.mcp.json 2>/dev/null; true"))
        stop("the start of the project", [*no, *WITH_PROJECT], "Starting Eyeball for my-app", delay=0.3)
        go_on = [*no, *WITH_PROJECT, Answer(START, "y"), Answer(r"start by itself with the computer\?" + YES_NO, "y")]
        stop("the question about the phone", go_on, PHONE)
        stop("the question about voice", [*go_on, Answer(PHONE, "")], VOICE)
        done = m.terminal("then-to-the-end", COMMAND, [*go_on, *DECLINED[1:]])
        m.need("the run after all of them ends well", done)
        row = ready(m, "after the interruptions")
        m.check("the project starts with the computer", row.get("at_boot") is True)
        look_at_listeners(m, "after the interruptions", [MANAGER, row["port"], row["preview_port"]])
        look_for_secrets(m, "after the interruptions")


def upgrade(m: Machine) -> None:
    """To a newer release; then to one whose manager does not start, and back with the command that is printed."""
    row = be_installed(m)
    m.publish(NEWER)
    done = m.terminal("1-no", COMMAND, [Answer(UPGRADE, "")])
    m.check("Enter at the upgrade changes nothing", done.code == 0 and "Nothing was changed." in done.text)
    ready(m, "after the no")
    done = m.terminal("2-newer", COMMAND, [Answer(UPGRADE, "y"), Answer(RESTART, "y")])
    m.need(f"the upgrade to {NEWER} ends well", done)
    m.check("an upgrade asks nothing about what was never set up", asked_of(done) <= {UPGRADE, RESTART},
            f"{len(done.asked)} questions")
    row = ready(m, "after the upgrade", NEWER)
    look_at_belongings(m, row, "after the upgrade")
    look_at_leftovers(m, "after the upgrade")
    m.check("the note of the upgrade is gone", not m.root(f"ls {CONFIG}/upgrade-unfinished 2>/dev/null; true"))

    before = m.fact("the libraries before", "\n".join(libraries(m)))

    m.publish(BROKEN)
    done = m.terminal("3-broken", COMMAND, [Answer(UPGRADE, "y"), Answer(RESTART, "y")])
    m.check(f"the upgrade to {BROKEN} says that it failed", done.code not in (0, 130) and "does not answer" in done.text,
            f"exit {done.code}: {done.text.strip()[-600:]}")
    back = printed_commands(done.text, "To go back to the version you had before, run:")
    m.fact("the way back", "\n".join(back))
    m.check("it gives one command that brings the version before back", len(back) == 1 and f"v{NEWER}/" in back[0], str(back))
    m.check("it names no service to stop, as that version has a manager", "systemctl" not in done.text)
    m.publish(BROKEN_TOO)
    done = m.terminal("3-broken-again", COMMAND, [Answer(UPGRADE, "y"), Answer(RESTART, "y")])
    again = printed_commands(done.text, "To go back to the version you had before, run:")
    m.fact("the way back after a second upgrade that failed", "\n".join(again))
    m.check("a second upgrade that fails still names the last version that worked", done.code not in (0, 130)
            and versions_now(m) == BROKEN_TOO and bool(back) and again == back, f"{versions_now(m)}: {again}")
    if len(back) != 1:
        return
    m.need("the printed command ends well", m.terminal("4-back", back[0], []))
    after = m.fact("the libraries after the way back", "\n".join(libraries(m)))
    changed = sorted(set(before.split("\n")) ^ set(after.split("\n")))
    m.check("the way back brings the same libraries", before == after, f"{len(after.splitlines())} lines, different: {changed}")
    row = ready(m, "after the way back", NEWER, seconds=60)
    look_at_belongings(m, row, "after the way back")
    m.publish(NEWER)
    done = m.terminal("5-again", COMMAND, DECLINED)
    m.check("the command of the version before finds it installed", done.code == 0
            and f"Eyeball {NEWER} is installed already" in done.text, f"exit {done.code}")
    ready(m, "at the end", NEWER)


def what_is_left(m: Machine) -> str:
    """Everything with Eyeball's name outside the project and uv's cache, and what still runs. Not the slice that
    systemd makes by itself for `eyeball-repo@`: it has no file, holds nothing, and goes with the next restart."""
    return m.root(f"""find {HOME} -path {PROJECT} -prune -o -path {HOME}/.cache -prune -o -path {HOME}/eyeball-{OLD} -prune \\
  -o -iname '*eyeball*' -print
pgrep -u tester -af eyeball | grep -v pgrep
ls /tmp/eyeball* 2>/dev/null
systemctl is-active -q user@1000 && runuser -u tester -- env XDG_RUNTIME_DIR=/run/user/1000 systemctl --user list-units --all --plain --no-legend '*eyeball*' 2>&1 | grep -v '^app-eyeball[^ ]*[.]slice '
true""")


def uninstall(m: Machine) -> None:
    """Enter at the second question keeps the history and the settings."""
    row = be_installed(m)
    m.need("Enter at the first question ends it", m.terminal("1-no", "eyeball uninstall", [Answer(REMOVE, "")]))
    ready(m, "after the no", versions_now(m))
    done = m.terminal("2-yes", "eyeball uninstall", [Answer(REMOVE, "y"), Answer(KEEP, "")])
    m.need("the uninstall ends well", done)
    m.check("it ends by saying that Eyeball is removed", done.text.strip().endswith("Eyeball is removed."), done.text.strip()[-200:])
    left = m.fact("what is left", what_is_left(m)).split("\n")
    m.check("only the settings are left", left == [CONFIG], ", ".join(left))
    m.check("the tool is gone", not m.root(f"ls -d {TOOL} {HOME}/.local/bin/eyeball 2>/dev/null; true"))
    refused(m, "127.0.0.1", [MANAGER, row["port"], row["preview_port"]], "after the uninstall")
    look_at_files(m, "the project keeps its history, and nothing else of Eyeball", PROJECT,
                  own_files(m) | {".eyeball", ".gitignore"})
    look_at_files(m, "the history is whole", f"{PROJECT}/.eyeball",
                  {"config.json", "config.json.lock", "db.sqlite", "server_id", "services.json", "uninstalled"})
    ignored = m.root(f"cat {PROJECT}/.gitignore")
    m.check("the history stays out of git", ignored == ".eyeball/", ignored)


def versions_now(m: Machine) -> str:
    return m.root(f"{TOOL}/bin/python -c 'from importlib.metadata import version; print(version(\"eyeball\"))'")


def reinstall(m: Machine) -> None:
    """After an uninstall that kept the history."""
    if m.root(f"[ ! -e {TOOL} ] || echo yes"):
        uninstall(m)
    m.publish(VERSION)
    done = m.terminal("3-reinstall", COMMAND, [*WITH_LINGER, Answer(START, "y")])
    m.need("the install over kept data ends well", done)
    m.check("it does not ask for a folder that it knows", FOLDER not in asked_of(done))
    row = ready(m, "after the new install")
    look_at_belongings(m, row, "after the new install")
    look_at_listeners(m, "after the new install", [MANAGER, row["port"], row["preview_port"]])


def uninstall_all(m: Machine) -> None:
    """`delete` at the second question."""
    be_installed(m)
    done = m.terminal("4-delete", "eyeball uninstall", [Answer(REMOVE, "y"), Answer(KEEP, "delete")])
    m.need("the uninstall with delete ends well", done)
    left = m.fact("what is left", what_is_left(m))
    m.check("nothing of Eyeball is left", not left, left.replace("\n", ", "))
    look_at_files(m, "the project has the files that it had", PROJECT, own_files(m))
    m.check("and they are as they were", m.root(f"cat {PROJECT}/README.md") == "# my app")


TAILSCALE = """#!/bin/bash
# A stand-in: a real one needs an account.
case "$*" in
  "status --json") echo '{"BackendState": "Running", "Self": {"DNSName": "my-box.example.ts.net."}, "CurrentTailnet": {"MagicDNSEnabled": true}}' ;;
  *) echo "the stand-in does not know: $*" >&2; exit 1 ;;
esac
"""
TERMINAL_PASSWORD = "a password for the terminal"


def tailscale_interface(m: Machine, address: str | None) -> None:
    """The interface that Tailscale would make; None takes it away."""
    if address is None:
        m.root("ip link delete tailscale0")
        return
    m.root(f"""ip link add tailscale0 type dummy && ip address add {address}/32 dev tailscale0 && ip link set tailscale0 up
ip route add 100.100.100.100/32 dev tailscale0
sed -i '/my-box/d' /etc/hosts; echo '{address} my-box.example.ts.net' >>/etc/hosts""")


def answers_there(m: Machine, address: str, ports: list[int], when: str, seconds: int = 20) -> None:
    end = time.monotonic() + seconds
    while True:
        found = {port: reaches(m, address, port) for port in ports}
        good = all("exit" not in one for one in found.values())
        if good or time.monotonic() > end:
            break
        time.sleep(1)
    m.check(f"{address} answers on every port {when}", good, str(found))


def tailscale_only(m: Machine) -> None:
    """The phone step with a stand-in for `tailscale` and an interface like its own, then what listens where."""
    row = be_installed(m)
    ports = [MANAGER, row["port"], row["preview_port"]]
    m.root(f"cat >/usr/local/bin/tailscale <<'SCRIPT'\n{TAILSCALE}SCRIPT\nchmod 755 /usr/local/bin/tailscale")
    tailscale_interface(m, "100.64.0.7")

    def other_computer(_: object) -> None:
        """Opens the link that is shown, as a browser elsewhere would, and asks to come in."""
        shown = (m.run / f"{m.scenario}-2-phone.terminal.txt").read_text(errors="replace")
        link = re.findall(r"http://\S+/login\?token=[^\s\x1b]+", shown)[-1]
        m.fact("the browser elsewhere", m.root(
            f"curl -sS -L -m 10 -c /root/jar -b /root/jar -A 'Mozilla/5.0 (X11; Linux) Firefox/150.0' -o /dev/null "
            f"-w '%{{http_code}} %{{url_effective}}' {shlex.quote(link)}", check=False).partition("token=")[0])

    # Two other programs have the port of the manager and that of the project on that address, and answer there.
    for port in (MANAGER, row["port"]):
        m.root(f"systemd-run -q --unit other-{port} python3 -m http.server --bind 100.64.0.7 --directory /srv {port}; sleep 2")
        m.check(f"another program has port {port} there", reaches(m, "100.64.0.7", port).startswith("200"))
    open_line, silent = "Eyeball is open to your other devices", "does not answer on this computer's Tailscale address"
    done = m.terminal("1-blocked", "eyeball setup", [
        Answer(CLAUDE, ""), Answer(PHONE, "y"), Answer(r"New terminal password: ?$", TERMINAL_PASSWORD, secret=True),
        Answer(r"Repeat it: ?$", TERMINAL_PASSWORD, secret=True), Answer(r"Turn on the terminal in your projects\?" + YES_NO, "y"),
        Answer(VOICE, ""), Answer(RESTART, "y")])
    m.need("the phone step ends well where another program has the port", done)
    m.check("it does not say that Eyeball is open to other devices", open_line not in done.text)
    m.check("it says that Eyeball does not answer there, and names the log", f"Eyeball {silent}" in done.text
            and "journalctl --user -u eyeball-manager.service" in done.text)
    m.check("it gives no link that would not open", "login?token=" not in done.text)
    m.root(f"systemctl stop other-{MANAGER}")
    done = m.terminal("2-phone", "eyeball setup", [
        Answer(CLAUDE, ""), Answer(VOICE, ""), Answer(r"Let it in\?" + YES_NO, "y")],
        Stop(r"login\?token=", other_computer, 2))
    m.need("the next run ends well", done)
    m.check("once the port is free it says that Eyeball is open", done.text.count(open_line) == 2)
    m.check("the project that still does not answer is named, with its log", f"my-app {silent}" in done.text
            and "journalctl --user -u eyeball-repo@my-app.service" in done.text)
    m.check("the device that asked was let in", "It was let in." in done.text)
    m.root(f"systemctl stop other-{row['port']}")
    done = m.terminal("3-free", "eyeball setup", [Answer(CLAUDE, ""), Answer(VOICE, "")])
    m.need("a run with both ports free ends well", done)
    m.check("nothing is said to be silent any more", open_line in done.text and silent not in done.text)
    look_for_secrets(m, "after the phone step")

    def look(when: str, address: str | None) -> None:
        answers_there(m, "127.0.0.1", ports, when)
        if address:
            answers_there(m, address, ports, when)
        refused(m, OTHER_ADDRESS, ports, when)
        open_to = m.fact(f"listeners {when}", testers_listeners(m))
        others = [one for one in not_loopback(open_to) if not one.startswith("100.64.0.")]
        m.check(f"nothing listens beyond Tailscale {when}", not others, ", ".join(others))

    look("over Tailscale", "100.64.0.7")
    name = reaches(m, "my-box.example.ts.net", MANAGER)
    m.check("the computer's name on Tailscale is let through", name.startswith("2") or name in ("303", "307", "401"), name)
    stranger = m.root(f"curl -s -w '%{{http_code}} %{{redirect_url}}' -H 'X-Eyeball-Dashboard: 1' http://100.64.0.7:{MANAGER}/api/repos")
    m.check("a device without the token gets nothing but the way to the login",
            stranger == f"303 http://100.64.0.7:{MANAGER}/login", stranger)
    change = m.root("curl -s -o /dev/null -w '%{http_code}' -X PUT -H 'X-Eyeball-Dashboard: 1' -H 'Content-Type: application/json' "
                    f"-d '{{}}' http://100.64.0.7:{MANAGER}/api/settings")
    m.check("a device without the token can change nothing", change in ("401", "403"), change)
    tailscale_interface(m, None)
    time.sleep(5)
    look("with Tailscale gone", None)
    tailscale_interface(m, "100.64.0.7")
    look("with Tailscale back", "100.64.0.7")
    tailscale_interface(m, None)
    tailscale_interface(m, "100.64.0.9")
    look("with another address", "100.64.0.9")
    booted = m.reboot(f"""for i in $(seq 90); do
  page="$(curl -sS -m 3 -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{MANAGER}/ 2>/dev/null)"; [ "$page" = 200 ] && break; sleep 1
done
echo "page: $page after $(cut -d' ' -f1 /proc/uptime) s" """)
    m.check("after a restart without Tailscale the page answers here", "page: 200" in booted, booted)
    look("after a restart without Tailscale", None)
    tailscale_interface(m, "100.64.0.7")
    look("with Tailscale up late", "100.64.0.7")


OWN_SERVICE = f"""[Unit]
Description=Eyeball for %i
[Service]
WorkingDirectory=%h/%i
ExecStart=%h/.local/bin/eyeball serve
Restart=on-failure
RestartSec=5
[Install]
WantedBy=default.target
"""


def install_uv(m: Machine) -> None:
    if not m.root(f"[ ! -x {HOME}/.local/bin/uv ] || echo yes"):
        m.tester("curl -LsSf https://astral.sh/uv/install.sh | sh", timeout=300)


def folder(m: Machine) -> None:
    """Somebody who has 0.1.0 from a folder, with a service of their own: an upgrade that fails, the way back as
    it is printed, and then an upgrade that works."""
    make_project(m)
    install_uv(m)
    m.root(f"tar -C {HOME} -xf /srv/release/old.tar && chown -R tester: {HOME}/eyeball-{OLD}; loginctl enable-linger tester")
    m.tester(f"uv tool install --python 3.13 ~/eyeball-{OLD} && cd {PROJECT} && ~/.local/bin/eyeball init", timeout=600)
    m.tester(f"mkdir -p {UNITS} && cat >{UNITS}/eyeball@.service <<'UNIT'\n{OWN_SERVICE}UNIT\n"
             "systemctl --user daemon-reload && systemctl --user enable -q --now eyeball@my-app && sleep 5")
    port = json.loads(m.root(f"cat {PROJECT}/.eyeball/config.json"))["port"]
    make_history(m, port, "A check of the person")

    def old_one_works(when: str) -> None:
        m.check(f"{OLD} is what is installed {when}", versions_now(m) == OLD, versions_now(m))
        look_at_history(m, port, "A check of the person", when)

    old_one_works("at the start")
    m.publish(BROKEN)
    done = m.terminal("1-broken", COMMAND, [Answer(REPLACE, "y"), Answer(CLAUDE, "")])
    m.check("the upgrade says that it failed", done.code not in (0, 130), f"exit {done.code}: {done.text.strip()[-1500:]}")
    first = printed_commands(done.text, "first stop the new services")
    back = printed_commands(done.text, "To go back to the version you had before, run:")
    m.fact("the way back", "\n".join([*first, *back]))
    m.check("it gives the commands that stop the new services, and the one that brings the folder back",
            bool(first) and back == [
                f"uv tool install --force --no-binary-package claude-agent-sdk {HOME}/eyeball-{OLD}"], f"{first} {back}")
    m.check("it says to turn on a service of one's own again", "systemctl --user enable --now eyeball@my-app.service" in done.text)
    for number, command in enumerate([*first, *back], 2):
        m.need(f"this printed command ends well: {command}", m.terminal(f"{number}-back", command, []))
    own = printed_commands(done.text, "If the repo manager took over a service of your own")
    m.check("the last printed command is one", len(own) == 1, str(own))
    # As the manager leaves a service that it took over. Here it still ran.
    m.tester("systemctl --user disable -q --now eyeball@my-app.service")
    for command in own:
        m.need(f"this printed command ends well: {command}", m.terminal("8-own", command, []))
    state = m.tester("systemctl --user is-active eyeball@my-app.service; systemctl --user is-enabled eyeball@my-app.service", check=False)
    m.check("the person's own service runs again, also from the next start", state == "active\nenabled", state.replace("\n", ", "))
    time.sleep(35)  # twice as long as systemd waits before it starts a service again
    old_one_works("after the way back")
    units = m.tester("systemctl --user list-units --all --plain --no-legend '*eyeball*'")
    m.fact("the services after the way back", units)
    m.check("no service of the newer version runs or is tried again", not re.search(r"eyeball-(manager|repo@\S+)\S* +\S+ +(active|activating)", units),
            units.replace("\n", " | "))

    by_hand = f"cd {HOME}/shop && {{ setsid {HOME}/.local/bin/eyeball serve >{HOME}/shop.log 2>&1 </dev/null & }}; sleep 5"
    m.tester(f"mkdir {HOME}/shop && cd {HOME}/shop && {HOME}/.local/bin/eyeball init >/dev/null")
    m.tester(f"""{TOOL}/bin/python - <<'PY'
import json
from pathlib import Path
file = Path("{HOME}/shop/.eyeball/config.json")
file.write_text(json.dumps({{**json.loads(file.read_text()), "port": {SHOP}, "preview_port": {SHOP + 1}}}))
PY""")
    m.tester(by_hand)

    def own_ones() -> dict:
        """By port: the process that serves it, when that started, and the version it has on record."""
        found = {}
        for one in (port, SHOP):
            entry = json.loads(m.root(f"cat {CONFIG}/servers/{one}.json"))
            started = m.root(f"ps -o lstart= -p {entry['pid']}")
            found[one] = entry["pid"], started, entry.get("version", "")
            m.check(f"port {one} answers", reaches(m, "127.0.0.1", one).startswith("200"))
        m.fact("what the person runs", str(found))
        return found

    before = own_ones()
    m.publish(VERSION)
    done = m.terminal("9-works", COMMAND, [Answer(REPLACE, "y"), Answer(CLAUDE, "")])
    m.need("the upgrade from the folder to a release ends well", done)
    m.check("it names the service of the person's own", "1 Eyeball service of your own" in done.text)
    left = m.fact("what was left out", done.text.partition("What was left out:")[2])
    restart = "systemctl --user restart eyeball@my-app.service"
    m.check("it gives the command that restarts that service", left.count(restart) == 1)
    m.check("it names the server that was started by hand, and says to restart it there", len(re.findall(
        rf"Eyeball for shop on port {SHOP}[^\n]*restart it where you started it", left)) == 1)
    m.check("each of the two is named once", left.count("Updating ") == 2, str(left.count("Updating ")))
    m.check("it says to run eyeball init again, and that a restart closes terminals", "run eyeball init" in left
            and "closes the terminals" in left)
    m.check("neither was restarted", own_ones() == before)
    m.need("the command for the service ends well", m.terminal("9-restart", restart, []))
    m.tester(f"kill {before[SHOP][0]}; sleep 3; {by_hand}")
    after = own_ones()
    m.check("restarted, both run the new version", [after[one][2] for one in (port, SHOP)] == [VERSION, VERSION], str(after))
    ready(m, "after the upgrade from the folder", project=False)
    done = m.terminal("10-uninstall", "eyeball uninstall", [])
    m.check("uninstall refuses while a service of the person's own needs Eyeball", done.code == 1 and not done.asked
            and "systemctl --user disable --now eyeball@my-app.service" in done.text, f"exit {done.code}")


def no_systemd(m: Machine) -> None:
    """Where systemd does not run the machine: its folder in /run is hidden from everything tester starts, apart
    from the list of name servers that some systems keep there."""
    make_project(m)
    hidden = ("unshare -m --propagation private bash -c '" 'servers="$(cat /etc/resolv.conf)" && '
              "mount -t tmpfs none /run/systemd && mkdir /run/systemd/resolve && "
              'echo "$servers" | tee /run/systemd/resolve/resolv.conf >/run/systemd/resolve/stub-resolv.conf && '
              "exec setpriv --reuid tester --regid tester "
              f"--init-groups env -i HOME={HOME} USER=tester TERM=xterm PATH=/usr/local/bin:/usr/bin:/bin \"$@\"' _ ")

    def run(name: str, command: str, answers: list[Answer]) -> Finished:
        return m.terminal(name, command, answers, user="root", folder=HOME, prefix=hidden)

    done = run("1-command", COMMAND, PLAIN)
    m.need("the install without systemd ends well", done)
    m.check("it says that nothing starts with the computer", "eyeball manager install" in done.text.partition("What was left out:")[2])
    row = ready(m, "without systemd")
    look_at_listeners(m, "without systemd", [MANAGER, row["port"], row["preview_port"]])
    m.check("no service was made", not m.root(f"ls {UNITS} 2>/dev/null; true"))
    look_for_crashes(m, "without systemd")
    m.publish(NEWER)
    m.need("the upgrade without systemd ends well", run("2-upgrade", COMMAND, [Answer(UPGRADE, "y"), Answer(RESTART, "y")]))
    ready(m, "after the upgrade without systemd", NEWER)
    look_for_crashes(m, "after the upgrade without systemd")
    done = run("3-uninstall", "eyeball uninstall", [Answer(REMOVE, "y"), Answer(KEEP, "delete")])
    m.need("the uninstall without systemd ends well", done)
    left = m.fact("what is left", what_is_left(m))
    m.check("nothing of Eyeball is left without systemd", not left, left.replace("\n", ", "))


def no_session(m: Machine) -> None:
    """Where systemd runs the machine but not tester's services, as in some containers and after `su`."""
    make_project(m)
    m.root("systemctl mask --now user@1000.service 2>&1; loginctl terminate-user tester; sleep 3", check=False)
    done = m.terminal("1-command", COMMAND, PLAIN)
    m.fact("without a user session", done.text)
    m.check("it stops with a reason and says how to go on", done.code == 1 and "eyeball setup" in done.text[-800:]
            and "XDG_RUNTIME_DIR" in done.text and "Traceback" not in done.text, f"exit {done.code}: {done.text.strip()[-600:]}")
    m.root("systemctl unmask user@1000.service")
    m.need("with a session, the same command goes on", m.terminal("2-again", COMMAND, PLAIN))


def old_uv(m: Machine) -> None:
    """A uv from before some of the options that the script uses, and then the update that is advised."""
    if m.root(f"ls {HOME}/.local/bin/uv 2>/dev/null; true"):
        raise RuntimeError("this one needs a machine without uv: run it alone")
    make_project(m)
    m.root("echo 'native-tls = true' >/etc/uv/uv.toml")  # what it called that then
    m.tester("for i in 1 2 3; do curl -LsSf https://astral.sh/uv/0.4.0/install.sh | sh && break; sleep 10; done", timeout=900)
    before = m.tester("uv --version")
    done = m.terminal("1-command", COMMAND, PLAIN)
    m.check(f"with {before} it works, or says how to update uv", done.code == 0 or "uv self update" in done.text,
            f"exit {done.code}: {done.text.strip()[-500:]}")
    if done.code:
        m.root("echo 'system-certs = true' >/etc/uv/uv.toml")
        m.need("the printed update of uv ends well", m.terminal("2-update", "uv self update", []))
        m.need("the same command works after it", m.terminal("3-again", COMMAND, PLAIN))


def transcribe(m: Machine) -> None:
    """Only that uv puts the newer one in the place of the older: its setup downloads a model."""
    install_uv(m)
    address = "https://github.com/antoniobruchidev/transcribe/archive/refs/tags/{}.tar.gz"
    m.tester(f"uv tool install {address.format('v0.1.0')}", timeout=900)
    before = m.tester("transcribe setup --help")
    # As eyeball.guide.voice does it.
    done = m.terminal("1-newer", f"uv tool install {address.format('v0.2.0')}", [])
    after = m.tester("transcribe setup --help")
    m.fact("transcribe", done.text + m.tester("uv tool list"))
    m.check("v0.2.0 replaces v0.1.0", done.code == 0 and "--service" not in before and "--service" in after, f"exit {done.code}")


SCENARIOS = {"install": install, "reboot": reboot, "interrupt": interrupt, "upgrade": upgrade, "uninstall": uninstall,
             "reinstall": reinstall, "uninstall-all": uninstall_all, "tailscale-only": tailscale_only, "folder": folder,
             "no-systemd": no_systemd, "no-session": no_session, "old-uv": old_uv, "transcribe": transcribe}


def prepare(m: Machine) -> None:
    """The command needs curl, which the guide says to install where it is missing."""
    if not m.root("command -v curl; true"):
        m.fact("curl", m.root("apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -yq curl 2>&1", timeout=600))
        m.note("This image has no curl, so it was installed first, as the guide says.")
    m.fact("the machine", m.root("cat /etc/os-release; uname -a; bash --version | head -1; python3 --version; command -v git; true"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("scenario", choices=SCENARIOS, nargs="+")
    parser.add_argument("--check", action="store_true", help="only say whether there are such scenarios")
    parser.add_argument("--image")
    parser.add_argument("--run", type=Path)
    parser.add_argument("--port", type=int)
    given = parser.parse_args()
    if given.check:
        return 0
    machine = Machine(given.image, given.run, given.port)
    try:
        machine.scenario = "prepare"
        prepare(machine)
        for name in given.scenario:
            machine.scenario = name
            machine.note(f"=== {name}")
            SCENARIOS[name](machine)
            look_for_crashes(machine, "at the end")
    except (Unexpected, RuntimeError, subprocess.TimeoutExpired, LookupError, ValueError) as problem:
        machine.check("the scenario runs to its end", False, f"{type(problem).__name__}: {problem}")
    except KeyboardInterrupt:
        machine.note("Stopped.")
        return 130
    machine.note(f"{machine.failed} failed" if machine.failed else "all good")
    return 1 if machine.failed else 0


if __name__ == "__main__":
    sys.exit(main())
