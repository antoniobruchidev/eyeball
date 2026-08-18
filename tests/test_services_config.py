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
    assert service.instructions == ""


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
