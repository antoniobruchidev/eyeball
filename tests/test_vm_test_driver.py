"""The logic of scripts/vm_test_driver.py itself, without a machine: how it answers a
terminal, and what it reads out of the output."""

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load():
    spec = importlib.util.spec_from_file_location("vm_test_driver", SCRIPTS / "vm_test_driver.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


driver = _load()
Answer = driver.Answer


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(driver, "SETTLE_S", 0.4)


def shell(script, answers=(), **more):
    return driver.use_terminal(["bash", "--norc", "-c", script], list(answers), **more)


def test_it_answers_by_the_text_of_the_question_and_gives_the_exit_code():
    done = shell('read -rp "Install it? [y/N] " a; read -rp "Where? [/x] " b; echo "$a-$b"; exit 3',
                 [Answer(r"Where\?", "~/my-app"), Answer(r"Install it\?", "y")])
    assert done.code == 3 and done.text.strip().endswith("y-~/my-app")
    assert [one.reply for one in done.asked] == ["y", "~/my-app"]


def test_a_password_is_not_written_down():
    done = shell('read -rsp "[sudo] password for tester: " p; echo; [ "$p" = hunter2 ]',
                 [Answer(driver.PASSWORD, "hunter2", secret=True)])
    assert done.code == 0 and done.asked[0].reply == "(the password)"


def test_a_question_that_it_does_not_know_ends_it():
    with pytest.raises(driver.Unexpected, match="Delete everything"):
        shell('read -rp "Delete everything? [y/N] " a', [Answer(r"Install it\?", "y")])


def test_an_answer_that_is_not_accepted_is_not_given_for_ever():
    with pytest.raises(driver.Unexpected, match="asked 2 times"):
        shell('while :; do read -rp "Install it? [y/N] " a; done', [Answer(r"Install it\?", "x")])


def test_a_line_that_only_looks_like_a_question_is_waited_out():
    done = shell('printf "Downloading:"; sleep 0.8; echo " done"', [Answer("no such question", "y")])
    assert done.code == 0 and done.asked == [] and "Downloading: done" in done.text


def test_ctrl_c_comes_once_the_text_is_there():
    done = shell('trap "echo stopped; exit 130" INT; echo Downloading; sleep 20 & wait',
                 stop=driver.press_ctrl_c("Downloading", 0.1))
    assert done.stopped and done.code == 130 and "stopped" in done.text


def test_a_text_that_never_comes_stops_nothing():
    done = shell("echo hello", stop=driver.press_ctrl_c("Downloading", 0))
    assert done.code == 0 and not done.stopped


def test_silence_ends_it():
    with pytest.raises(driver.Unexpected, match="no end after"):
        shell("sleep 20", silence_s=0.5)


def test_the_output_is_as_a_person_sees_it():
    assert driver._plain("\x1b[1mbold\x1b[0m\r\n10%\r55%\r100%\r\n\x1b[?2004hWhere? ") == "bold\n100%\nWhere? "


def test_the_commands_that_are_printed_under_a_line():
    text = "\n".join(["First stop them, run:", "    stop it", "Then go back, run:", "    uv tool install x",
                      "    uv y", "", "    not this"])
    assert driver.printed_commands(text, "Then go back") == ["uv tool install x", "uv y"]
    assert driver.printed_commands(text, "First stop") == ["stop it"]
    assert driver.printed_commands(text, "no such line") == []


def test_what_other_computers_could_reach():
    line = "LISTEN 0 2048 {}:7307 0.0.0.0:* users:((\"eyeball\",pid=7,fd=7))"
    listeners = "\n".join(map(line.format, ["127.0.0.1", "[::1]", "0.0.0.0", "10.0.2.15", "*", "[::]"]))
    assert driver.not_loopback(listeners) == ["0.0.0.0:7307", "10.0.2.15:7307", "*:7307", "[::]:7307"]
    assert driver.not_loopback("") == []


@pytest.mark.parametrize("pattern,file,text", [
    (driver.SET_UP, "guide/project.py", "Set up this project and start Eyeball for it?"),
    (driver.START, "guide/project.py", "Start Eyeball for this project?"),
    (driver.RESTART, "guide/finish.py", "Restart them now? Their open terminals and chats end."),
    (driver.PHONE, "guide/phone.py", "Will you use Eyeball from your phone or another computer?"),
    (driver.VOICE, "guide/voice.py", "Do you want to talk to Claude by voice?"),
    (driver.REMOVE, "guide/uninstall.py", "Remove Eyeball from this computer?")])
def test_the_questions_are_those_that_eyeball_asks(pattern, file, text):
    assert text in (SCRIPTS.parent / "src/eyeball" / file).read_text()
    assert re.search(pattern, f"something before\n{text} [y/N] ")


def test_the_versions_are_those_that_vm_test_makes():
    assert (f"VERSION={driver.VERSION} NEWER={driver.NEWER} BROKEN={driver.BROKEN} "
            f"BROKEN_TOO={driver.BROKEN_TOO} OLD={driver.OLD} "
            in (SCRIPTS / "vm-test.sh").read_text())


def test_its_folder_is_in_the_persons_own_cache(tmp_path):
    script = tmp_path / "functions.sh"
    script.write_text((SCRIPTS / "vm-test.sh").read_text().replace('main "$@"; exit', 'echo "$STORE"; exit'))

    def store(**env):
        return subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=30,
                              env={"PATH": os.environ["PATH"], "HOME": "/home/me", **env}).stdout.strip()

    assert store() == "/home/me/.cache/eyeball-vm"
    assert store(XDG_CACHE_HOME="/a/cache") == "/a/cache/eyeball-vm"
    assert store(VM_TEST_DIR="/a/disk") == "/a/disk"


def test_an_unknown_scenario_is_refused(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["vm_test_driver.py", "--check", "install", "nonsense"])
    with pytest.raises(SystemExit) as end:
        driver.main()
    assert end.value.code == 2 and "nonsense" in capsys.readouterr().err


def test_ctrl_c_can_come_at_a_question():
    done = shell('trap "echo stopped; exit 130" INT; read -rp "Install it? [y/N] " a',
                 stop=driver.press_ctrl_c(r"Install it\?", 0.5))
    assert done.stopped and done.code == 130 and done.asked == []


def test_nothing_is_answered_where_ctrl_c_is_to_come():
    """Not even a question that has an answer; and the next question is not the one meant."""
    script = """trap 'echo; echo stopped; exit 130' INT
        read -rsp "[sudo] password for tester: " a; read -rp "Install it? [y/N] " b"""
    done = shell(script, [Answer(driver.PASSWORD, "hunter2", secret=True), Answer(r"Install it\?", "y")],
                 stop=driver.press_ctrl_c(driver.PASSWORD, 0.5))
    assert done.stopped and done.code == 130 and done.asked == []
    assert done.at == "[sudo] password for tester: " and "Install it" not in done.text
    assert "stopped" in done.after and "password" not in done.after


def test_ctrl_c_does_not_come_at_a_later_question():
    done = shell('printf "Install it? [y/N] "; sleep 0.2; printf "\\rDone.            \\n"; read -rp "Where? [y/N] " a',
                 [Answer(r"Where\?", "x")], stop=driver.press_ctrl_c(r"Install it\? \[y/N\] $", 0.6))
    assert not done.stopped and [one.reply for one in done.asked] == ["x"]


def lines(unit, text):
    return [(unit, line) for line in text.splitlines()]


def crash(reason):
    return lines(driver.MANAGER_UNIT, f"Traceback (most recent call last):\n  File ...\n{reason}\n")


BROKEN = crash("RuntimeError: scratch: this manager does not start")
HALF_REPLACED = crash("ModuleNotFoundError: No module named 'eyeball.envfile'")
WORKS = lines(driver.MANAGER_UNIT, "Eyeball repo manager on http://127.0.0.1:7307\n")
OF_A_PROJECT = lines("eyeball-repo@my-app.service", "Traceback (most recent call last):\nValueError: x")


def test_only_the_crashes_of_the_broken_manager_are_expected():
    assert driver.crashes(WORKS) == 0
    assert driver.crashes(WORKS + BROKEN * 3 + WORKS) == 0
    # systemd tried it again while uv put the version before back.
    assert driver.crashes(WORKS + BROKEN * 2 + HALF_REPLACED + WORKS) == 0
    assert driver.crashes(WORKS + HALF_REPLACED + WORKS) == 1
    assert driver.crashes(WORKS + HALF_REPLACED + BROKEN + WORKS) == 1
    assert driver.crashes(WORKS + BROKEN + WORKS + HALF_REPLACED) == 1
    assert driver.crashes(WORKS + BROKEN + OF_A_PROJECT + BROKEN + WORKS) == 1
    assert driver.crashes(OF_A_PROJECT + lines("", "Traceback (most recent call last):")) == 2


def test_a_message_of_the_journal_can_be_bytes():
    assert driver._message([72, 195, 168]) == "H\u00e8"
    assert driver._message(None) == "" and driver._message("x") == "x"


def test_a_machine_that_was_kept_holds_its_place(tmp_path):
    """Its script has ended, so there is no lock any more."""
    functions = (SCRIPTS / "vm-test.sh").read_text().replace('main "$@"; exit', "")
    assert "take_a_place()" in functions and "main \"$@\"" not in functions
    script = tmp_path / "functions.sh"
    script.write_text(functions + """
NEEDED_MEMORY_MB=0 NEEDED_DISK_GB=0
take() { (take_a_place && echo "${PLACE##*.}") 2>&1; }
sleep 30 7>&- & first=$!
sleep 30 7>&- & second=$!
take
echo "$first $(start_of "$first")" >"$STORE/place.1"; take
echo "$second $(start_of "$second")" >"$STORE/place.2"; take || true
echo "$first 1" >"$STORE/place.1"; take
kill "$second"; wait "$second" 2>/dev/null || true
echo "$first $(start_of "$first")" >"$STORE/place.1"; take
kill "$first"
""")
    done = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=30,
                          env={"PATH": os.environ["PATH"], "VM_TEST_DIR": str(tmp_path)})
    assert done.stdout.splitlines() == [
        "1", "2", "vm-test: two machines of this script are running already", "1", "2"], done.stderr
