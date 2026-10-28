import json

import pytest

from eyeball import services


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    return d


def write(eyeball_dir, payload):
    services.path(eyeball_dir).write_text(
        payload if isinstance(payload, str) else json.dumps(payload)
    )


def test_absent_file_is_not_an_error(eyeball_dir):
    assert services.load(eyeball_dir) == []


def test_a_valid_entry_becomes_a_service_with_defaults_filled(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "cwd": "apps/web",
         "url": "http://localhost:3000"},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.name == "web"
    assert [s.cmd for s in service.start] == ["npm run dev"]
    assert service.url == "http://localhost:3000"
    assert service.stop == ()


def test_health_beat_is_what_the_probe_hits_when_declared(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}],
         "url": "http://localhost:3000",
         "health_beat": "http://localhost:3000/healthz"},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.health_beat == "http://localhost:3000/healthz"
    assert service.probe_url == "http://localhost:3000/healthz"
    assert service.url == "http://localhost:3000", "the page link is untouched"


def test_without_a_health_beat_the_probe_falls_back_to_the_url(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}],
         "url": "http://localhost:3000"},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.health_beat == ""
    assert service.probe_url == "http://localhost:3000"


def test_a_non_string_health_beat_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "health_beat": 8080},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_a_retired_field_is_ignored_rather_than_refused(eyeball_dir):
    """`instructions` was a real field until the dashboard stopped showing
    it. Every services.json written before that still carries one, and none
    of them may start failing to load over a key nobody reads."""
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}],
         "instructions": "Django + channels. Needs the db container up."},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.name == "web"
    assert not hasattr(service, "instructions")


def test_cwd_defaults_to_the_repo_root(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "api", "start": [{"cmd": "make run"}]}]})

    [service] = services.load(eyeball_dir)

    assert service.cwd == "."
    assert services.resolved_cwd(service, eyeball_dir.parent) == eyeball_dir.parent.resolve()


def test_a_relative_service_cwd_resolves_against_the_repo_root(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "cwd": "apps/web"},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.resolved_cwd(service, eyeball_dir.parent) == (
        eyeball_dir.parent / "apps" / "web"
    ).resolve()


def test_an_absolute_service_cwd_is_used_as_is(eyeball_dir, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "cwd": str(elsewhere)},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.resolved_cwd(service, eyeball_dir.parent) == elsewhere.resolve()


def test_service_level_unknown_fields_are_ignored(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "invented_later": {"a": 1}},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.name == "web"


def test_a_sequence_becomes_steps_in_order(eyeball_dir):
    (eyeball_dir.parent / "infra").mkdir()
    write(eyeball_dir, {"services": [{
        "name": "web",
        "start": [
            {"cmd": "docker compose up -d db", "cwd": "infra"},
            {"cmd": "python manage.py migrate"},
            {"cmd": "daphne -p 8082 app.asgi:application"},
        ],
        "stop": [{"cmd": "docker compose down", "cwd": "infra"}],
        "url": "http://localhost:8082",
    }]})

    [service] = services.load(eyeball_dir)

    assert [s.cmd for s in service.start] == [
        "docker compose up -d db",
        "python manage.py migrate",
        "daphne -p 8082 app.asgi:application",
    ]
    assert service.start[0].cwd == "infra"
    assert service.start[1].cwd == "", "an unset step cwd inherits, it does not copy"
    assert [s.cmd for s in service.stop] == ["docker compose down"]


def test_stop_defaults_to_no_steps(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "web", "start": [{"cmd": "npm run dev"}]}]})

    [service] = services.load(eyeball_dir)

    assert service.stop == ()


def test_a_step_inherits_the_service_directory(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    write(eyeball_dir, {"services": [
        {"name": "web", "cwd": "apps/web", "start": [{"cmd": "npm run dev"}]},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.step_cwd(service.start[0], service, eyeball_dir.parent) == (
        eyeball_dir.parent / "apps" / "web"
    ).resolve()


def test_a_step_directory_overrides_the_service_directory(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    (eyeball_dir.parent / "infra").mkdir()
    write(eyeball_dir, {"services": [{
        "name": "web", "cwd": "apps/web",
        "start": [{"cmd": "docker compose up", "cwd": "infra"}],
    }]})

    [service] = services.load(eyeball_dir)

    assert services.step_cwd(service.start[0], service, eyeball_dir.parent) == (
        eyeball_dir.parent / "infra"
    ).resolve()


def test_an_absolute_step_directory_is_used_as_is(eyeball_dir, tmp_path):
    elsewhere = tmp_path / "other-repo"
    elsewhere.mkdir()
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "make run", "cwd": str(elsewhere)}]},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.step_cwd(service.start[0], service, eyeball_dir.parent) == elsewhere.resolve()


def test_a_string_start_says_exactly_how_to_rewrite_it(eyeball_dir):
    """The migration. An old file must not fail with a type error."""
    write(eyeball_dir, {"services": [{"name": "web", "start": "npm run dev"}]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    message = str(caught.value)
    assert "web" in message
    assert '[{"cmd": "npm run dev"}]' in message


def test_a_string_stop_says_exactly_how_to_rewrite_it(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "stop": "pkill -f vite"},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert '[{"cmd": "pkill -f vite"}]' in str(caught.value)


def test_a_string_starts_rewrite_suggestion_is_valid_json_even_with_quotes(eyeball_dir):
    """A hand-interpolated suggestion breaks the instant the legacy command
    itself contains a `"` or a `\\` — exactly the kind of command this
    migration message exists to help with. The suggested fragment must
    round-trip through json.loads, not merely look plausible."""
    raw = 'python -c "import app" && find . -name \\*.py'
    write(eyeball_dir, {"services": [{"name": "web", "start": raw}]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    message = str(caught.value)
    start = message.index("[")
    fragment = message[start:message.rindex("]") + 1]
    assert json.loads(fragment) == [{"cmd": raw}]


def test_a_string_stops_rewrite_suggestion_is_valid_json_even_with_quotes(eyeball_dir):
    raw = 'pkill -f "vite --host"'
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "stop": raw},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    message = str(caught.value)
    start = message.index("[")
    fragment = message[start:message.rindex("]") + 1]
    assert json.loads(fragment) == [{"cmd": raw}]


def test_an_empty_start_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "web", "start": []}]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_a_missing_start_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "web", "url": "http://x"}]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "start" in str(caught.value)


def test_a_step_without_a_command_is_rejected_by_index(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "a"}, {"cwd": "."}]},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "[1]" in str(caught.value)


def test_a_step_with_a_nonexistent_directory_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev", "cwd": "no/such/dir"}]},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "no/such/dir" in str(caught.value)


@pytest.mark.parametrize("timeout", [0, -1, "30", 1.5, True])
def test_a_timeout_that_is_not_a_positive_integer_is_rejected(eyeball_dir, timeout):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev", "timeout": timeout}]},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_a_timeout_is_kept_when_it_is_valid(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev", "timeout": 30}]},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.start[0].timeout == 30


def test_unknown_step_fields_are_ignored(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev", "invented_later": 1}]},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.start[0].cmd == "npm run dev"


def test_invalid_json_names_the_line(eyeball_dir):
    write(eyeball_dir, '{\n  "services": [\n    {"name": "web",}\n  ]\n}')

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "line 3" in str(caught.value)
    assert "services.json" in str(caught.value)


def test_a_top_level_list_is_rejected(eyeball_dir):
    write(eyeball_dir, [{"name": "web", "start": [{"cmd": "npm run dev"}]}])

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_duplicate_names_are_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "a"}]},
        {"name": "web", "start": [{"cmd": "b"}]},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "web" in str(caught.value)


@pytest.mark.parametrize("name", ["../etc", "with space", "", "a" * 41, "we/b"])
def test_an_unusable_name_is_rejected(eyeball_dir, name):
    write(eyeball_dir, {"services": [{"name": name, "start": [{"cmd": "a"}]}]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_a_nonexistent_service_cwd_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "cwd": "no/such/dir"},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "no/such/dir" in str(caught.value)


def test_a_non_string_field_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "url": 3000},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_env_file_defaults_to_dot_env_in_the_service_directory(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    write(eyeball_dir, {"services": [
        {"name": "web", "cwd": "apps/web", "start": [{"cmd": "npm run dev"}]},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.env_file == ""
    assert services.env_file_path(service, eyeball_dir.parent) == (
        eyeball_dir.parent / "apps" / "web" / ".env"
    ).resolve()


def test_a_declared_env_file_resolves_against_the_repo_root(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    write(eyeball_dir, {"services": [
        {"name": "web", "cwd": "apps/web", "start": [{"cmd": "npm run dev"}],
         "env_file": "apps/web/.env.local"},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.env_file_path(service, eyeball_dir.parent) == (
        eyeball_dir.parent / "apps" / "web" / ".env.local"
    ).resolve()


def test_an_env_file_may_live_in_a_step_directory(eyeball_dir):
    """The cross-repo case: the service runs a step over there, so its
    configuration may live over there too."""
    (eyeball_dir.parent / "infra").mkdir()
    write(eyeball_dir, {"services": [
        {"name": "api", "start": [{"cmd": "docker compose up -d", "cwd": "infra"}],
         "env_file": "infra/.env"},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.env_file_path(service, eyeball_dir.parent).name == ".env"


def test_an_env_file_outside_every_service_directory_is_rejected(eyeball_dir, tmp_path_factory):
    """The rule that stops this becoming an editor for any file on disk.

    `tmp_path_factory`, not `tmp_path`: `eyeball_dir`'s parent (the repo
    root) *is* this test's `tmp_path`, so a directory made under `tmp_path`
    would sit inside the repo root and be allowed — the opposite of what
    this test means to check.
    """
    outside = tmp_path_factory.mktemp("elsewhere")
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}],
         "env_file": str(outside / ".env")},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "web" in str(caught.value)
    assert str(outside) in str(caught.value)


def test_a_symlink_pointing_out_of_the_tree_is_rejected(eyeball_dir, tmp_path_factory):
    """Resolved before the check, so the link is followed and then judged.

    `tmp_path_factory`, not `tmp_path`: see the comment on the outside-file
    test above — `tmp_path` here is the repo root itself.
    """
    outside = tmp_path_factory.mktemp("outside")
    (outside / ".env").write_text("SECRET=1\n")
    (eyeball_dir.parent / ".env").symlink_to(outside / ".env")
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": ".env"},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_the_undeclared_default_env_file_gets_the_same_containment_check(
    eyeball_dir, tmp_path_factory
):
    """Leaving `env_file` out must not be a way around the check a declared
    one is held to — but it must not become a way to fail every *other*
    service's load either. See services.py's `_one`: only a *declared*
    `env_file` is checked at load time now; the undeclared default is
    judged by the exact same rule (`env_file_path`/`_check_env_target`),
    just at use time instead, so `load()` itself must succeed here.

    Reproduced live: a service with `cwd: "apps/other"` and no `env_file`,
    where `apps/other/.env` is a symlink out of the repo, loaded fine and
    then served the symlink target's contents through the env route —
    while declaring the exact same path as `env_file` was refused with a
    400. Both branches must still be judged by the one rule, just not both
    at load time.
    """
    (eyeball_dir.parent / "apps" / "other").mkdir(parents=True)
    outside = tmp_path_factory.mktemp("outside")
    (outside / ".env").write_text("SECRET=1\n")
    (eyeball_dir.parent / "apps" / "other" / ".env").symlink_to(outside / ".env")
    write(eyeball_dir, {"services": [
        {"name": "web", "cwd": "apps/other", "start": [{"cmd": "npm run dev"}]},
    ]})

    [service] = services.load(eyeball_dir)

    with pytest.raises(services.Invalid) as caught:
        services.env_file_path(service, eyeball_dir.parent)

    assert "web" in str(caught.value)
    assert str(outside) in str(caught.value)


def test_the_undeclared_default_env_file_path_is_fully_resolved(eyeball_dir):
    """`env_file_path`'s return value is documented as always resolved — the
    default branch must not be the one exception, or the spec's promise
    that `path` in the response body is the resolved path is false for
    every service that didn't bother declaring `env_file`."""
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    real = eyeball_dir.parent / "apps" / "web" / ".env.local"
    real.write_text("FOO=1\n")
    (eyeball_dir.parent / "apps" / "web" / ".env").symlink_to(real)
    write(eyeball_dir, {"services": [
        {"name": "web", "cwd": "apps/web", "start": [{"cmd": "npm run dev"}]},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.env_file_path(service, eyeball_dir.parent) == real.resolve()


@pytest.mark.parametrize("name", ["config.json", "credentials", "envy", ".environment"])
def test_a_file_that_is_not_an_env_file_is_rejected(eyeball_dir, name):
    """The button says Edit .env; it must not become edit any file."""
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": name},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert name in str(caught.value)


def test_the_name_shape_error_names_the_resolved_target_not_the_declared_field(
    eyeball_dir,
):
    """Live repro: an undeclared `.env` symlinked to a file whose real name
    is not env-shaped produced `service "other" has env_file "", which is
    not an env file` — `service.env_file` is `""` for the undeclared
    default, so the old message named nothing a human could act on.

    The fixed message must name the path actually checked (the resolved
    target, with the symlink followed) and say the check came from the
    default, not a declared `env_file`. Built directly from a `Service`
    rather than through `services.load`, so this test exercises only the
    message and is not entangled with load-time-versus-use-time timing.
    """
    (eyeball_dir.parent / "apps" / "other").mkdir(parents=True)
    (eyeball_dir.parent / "apps" / "other" / "notenv.txt").write_text("SECRET=1\n")
    (eyeball_dir.parent / "apps" / "other" / ".env").symlink_to("notenv.txt")
    service = services.Service(
        name="other", start=(services.Step(cmd="true"),), cwd="apps/other",
    )

    with pytest.raises(services.Invalid) as caught:
        services.env_file_path(service, eyeball_dir.parent)

    message = str(caught.value)
    assert "notenv.txt" in message
    assert 'env_file ""' not in message
    assert "default" in message


def test_an_env_file_basename_ending_in_a_newline_is_rejected(eyeball_dir):
    """`$` matches just before a trailing newline, and a filename may
    legally contain one on Linux — `\\Z` is what keeps `x.env\\n` out."""
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": ".env\n"},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


@pytest.mark.parametrize("name", [".env", ".env.local", "production.env"])
def test_env_shaped_names_are_accepted(eyeball_dir, name):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": name},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.env_file == name


def test_an_env_file_that_is_a_directory_is_rejected(eyeball_dir):
    (eyeball_dir.parent / ".env").mkdir()
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": ".env"},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_a_missing_env_file_is_not_an_error(eyeball_dir):
    """It is created on the first save; declaring it early is normal."""
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": ".env"},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.env_file == ".env"


def test_a_non_string_env_file_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": 3},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_container_is_read(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "backend", "start": [{"cmd": "true"}], "container": "myapp-backend-1"}]})
    assert services.load(eyeball_dir)[0].container == "myapp-backend-1"


def test_container_defaults_empty(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "web", "start": [{"cmd": "true"}]}]})
    assert services.load(eyeball_dir)[0].container == ""


@pytest.mark.parametrize("bad", ["--since=0", "-x", "", "a b", "a/b", "backend\n", "x" * 129, 5])
def test_bad_container_is_refused(eyeball_dir, bad):
    write(eyeball_dir, {"services": [{"name": "j", "start": [{"cmd": "true"}], "container": bad}]})
    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_autostart_is_read(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "api", "start": [{"cmd": "true"}], "autostart": True}]})
    assert services.load(eyeball_dir)[0].autostart is True


def test_autostart_defaults_off(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "web", "start": [{"cmd": "true"}]}]})
    assert services.load(eyeball_dir)[0].autostart is False


@pytest.mark.parametrize("bad", ["true", 1, 0, None, []])
def test_a_non_boolean_autostart_is_refused(eyeball_dir, bad):
    write(eyeball_dir, {"services": [{"name": "api", "start": [{"cmd": "true"}], "autostart": bad}]})
    with pytest.raises(services.Invalid, match="autostart"):
        services.load(eyeball_dir)
