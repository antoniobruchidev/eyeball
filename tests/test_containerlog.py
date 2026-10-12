import subprocess

from eyeball import containerlog


class Fake:
    def __init__(self, result=None, raises=None):
        self.result, self.raises, self.argv, self.kwargs = result, raises, None, None

    def __call__(self, argv, **kwargs):
        self.argv, self.kwargs = argv, kwargs
        if self.raises:
            raise self.raises
        return self.result


def done(code, out):
    return subprocess.CompletedProcess([], code, stdout=out)


def test_runs_docker_logs_with_argv_and_merged_streams():
    fake = Fake(done(0, b"line1\nline2\n"))
    assert containerlog.tail("myapp-backend-1", 50, run=fake) == "line1\nline2\n"
    assert fake.argv == ["docker", "logs", "--tail", "50", "myapp-backend-1"]
    assert fake.kwargs["stderr"] == subprocess.STDOUT
    assert fake.kwargs["timeout"] == containerlog.TIMEOUT_SECONDS
    assert "shell" not in fake.kwargs


def test_clamps_lines():
    fake = Fake(done(0, b""))
    containerlog.tail("c", 99999, run=fake)
    assert fake.argv[3] == "2000"
    containerlog.tail("c", 0, run=fake)
    assert fake.argv[3] == "1"


def test_undecodable_bytes_are_replaced():
    assert containerlog.tail("c", 10, run=Fake(done(0, b"ok \xff\n"))) == "ok �\n"


def test_missing_docker_is_one_line():
    out = containerlog.tail("c", 10, run=Fake(raises=FileNotFoundError()))
    assert out == "[eyeball] docker is not installed or not on PATH\n"


def test_timeout_is_one_line():
    out = containerlog.tail("c", 10, run=Fake(raises=subprocess.TimeoutExpired("docker", 5)))
    assert out == "[eyeball] docker logs timed out after 5s\n"


def test_not_found_passes_docker_message_through_with_a_prefix():
    out = containerlog.tail("c", 10, run=Fake(done(1, b"Error: No such container: c\n")))
    assert out == "[eyeball] docker logs failed (exit 1): Error: No such container: c\n"
