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
        {"name": "web", "start": "npm run dev", "cwd": "apps/web",
         "url": "http://localhost:3000"},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.name == "web"
    assert service.start == "npm run dev"
    assert service.url == "http://localhost:3000"
    assert service.stop == ""
    assert service.instructions == ""


def test_cwd_defaults_to_the_repo_root(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "api", "start": "make run"}]})

    [service] = services.load(eyeball_dir)

    assert service.cwd == "."
    assert services.resolved_cwd(service, eyeball_dir.parent) == eyeball_dir.parent.resolve()


def test_a_relative_cwd_resolves_against_the_repo_root(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    write(eyeball_dir, {"services": [
        {"name": "web", "start": "npm run dev", "cwd": "apps/web"},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.resolved_cwd(service, eyeball_dir.parent) == (
        eyeball_dir.parent / "apps" / "web"
    ).resolve()


def test_an_absolute_cwd_is_used_as_is(eyeball_dir, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    write(eyeball_dir, {"services": [
        {"name": "web", "start": "npm run dev", "cwd": str(elsewhere)},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.resolved_cwd(service, eyeball_dir.parent) == elsewhere.resolve()


def test_unknown_fields_are_ignored(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": "npm run dev", "invented_later": {"a": 1}},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.name == "web"


def test_invalid_json_names_the_line(eyeball_dir):
    write(eyeball_dir, '{\n  "services": [\n    {"name": "web",}\n  ]\n}')

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "line 3" in str(caught.value)
    assert "services.json" in str(caught.value)


def test_a_top_level_list_is_rejected(eyeball_dir):
    write(eyeball_dir, [{"name": "web", "start": "npm run dev"}])

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_duplicate_names_are_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": "a"},
        {"name": "web", "start": "b"},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "web" in str(caught.value)


@pytest.mark.parametrize("name", ["../etc", "with space", "", "a" * 41, "we/b"])
def test_an_unusable_name_is_rejected(eyeball_dir, name):
    write(eyeball_dir, {"services": [{"name": name, "start": "a"}]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_a_missing_start_command_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "web", "url": "http://x"}]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "start" in str(caught.value)


def test_a_nonexistent_cwd_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": "npm run dev", "cwd": "no/such/dir"},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "no/such/dir" in str(caught.value)


def test_a_non_string_field_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": "npm run dev", "url": 3000},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)
