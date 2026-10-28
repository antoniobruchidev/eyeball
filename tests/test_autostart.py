import asyncio

from eyeball import supervisor as supervisor_mod
from eyeball.services import Service, Step


class Recorder:
    def __init__(self, owned=()):
        self.started = []
        self.owned_names = set(owned)

    def owned(self, name):
        return name if name in self.owned_names else None

    def start_in_background(self, service):
        self.started.append(service.name)


def svc(name, autostart=True, url="", health_beat=""):
    return Service(name=name, start=(Step(cmd="true"),), url=url,
                   health_beat=health_beat, autostart=autostart)


def run(sup, declared, up=()):
    async def probe(url):
        return url in up
    return asyncio.run(supervisor_mod.autostart(sup, declared, probe=probe))


def test_only_services_marked_autostart_are_started():
    sup = Recorder()
    started = run(sup, [svc("backend"), svc("frontend", autostart=False)])
    assert sup.started == ["backend"] and started == ["backend"]


def test_a_service_eyeball_already_holds_is_left_alone():
    sup = Recorder(owned={"backend"})
    assert run(sup, [svc("backend")]) == []
    assert sup.started == []


def test_a_service_already_answering_is_left_alone():
    # Started by hand, or re-adopted under another name: starting it again
    # would fail on the busy port halfway through the sequence.
    sup = Recorder()
    run(sup, [svc("backend", url="http://localhost:5082")], up={"http://localhost:5082"})
    assert sup.started == []


def test_the_probe_uses_the_health_beat_when_declared():
    sup = Recorder()
    run(sup, [svc("backend", url="http://localhost:5173",
                  health_beat="http://localhost:5082/healthz")],
        up={"http://localhost:5173"})
    assert sup.started == ["backend"]


def test_a_service_without_a_url_is_started_unless_held():
    sup = Recorder()
    run(sup, [svc("worker")])
    assert sup.started == ["worker"]
