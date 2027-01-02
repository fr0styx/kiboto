"""An update held back by running light machines (Companion) is said, not only logged: Settings › Updates
names the machines, the daily check and an update the updater left alone notify once for each held
version, and "Stop them and update" shuts them down the way Machines does before it installs."""

import asyncio
import json
import logging

import pytest

from backend.api import update_watch as api_watch
from backend.errors import ApiError
from backend.services import lxc_host, lxc_machines, lxc_update, self_updater, update_held, update_watch
from backend.services.lxc_rules import Refused


class Machines:
    """Light machines as update_held asks them: their records, their state, Stop and Start in Machines."""

    def __init__(self, monkeypatch, states, autostart=()):
        self.states = dict(states)
        self.autostart = set(autostart)
        self.stopped: list[str] = []
        self.started: list[str] = []
        self.stuck: set[str] = set()
        monkeypatch.setattr(lxc_host, "companion", lambda: True)
        monkeypatch.setattr(lxc_host, "companion_records", self.records)
        monkeypatch.setattr(lxc_host, "state_of", lambda name: self.states[name])
        monkeypatch.setattr(lxc_machines, "stop", self.stop)
        monkeypatch.setattr(lxc_machines, "start", self.start)
        monkeypatch.setattr(lxc_machines, "containers", self.containers)

    def records(self):
        return [{"spec": {"name": n}} for n in sorted(self.states)]

    def stop(self, name, force):
        assert force is False  # a clean shut-down, as Stop in Machines
        self.stopped.append(name)
        if name in self.stuck:
            raise Refused("It did not shut down in time.")
        self.states[name] = "stopped"
        return {}

    def start(self, name):
        self.started.append(name)
        self.states[name] = "running"
        return {}

    def containers(self):
        return [{"name": n, "autostart": n in self.autostart, "state": s} for n, s in self.states.items()]


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(self_updater, "helper_active", lambda: False)
    monkeypatch.setattr(self_updater, "persistent_data", lambda name: "/host/data")
    monkeypatch.setattr(update_watch, "STATE_FILE", str(tmp_path / "update_watch.json"))
    sent = []
    from backend.services import notifications

    monkeypatch.setattr(notifications, "send_notification", lambda **kw: sent.append(kw) or {})
    return sent


def test_only_running_machines_on_a_companion_hold_an_update(monkeypatch):
    box = Machines(monkeypatch, {"web": "running", "debian-1": "frozen", "old": "stopped"})
    assert update_held.running() == ["debian-1", "web"]
    assert update_held.held({"update_available": True})["held_by"] == ["debian-1", "web"]
    assert "held_by" not in update_held.held({"update_available": False})
    box.states.update(web="stopped", **{"debian-1": "stopped"})
    assert update_held.running() == []
    monkeypatch.setattr(lxc_host, "companion", lambda: False)  # Kiboto OS updates beside them
    box.states["web"] = "running"
    assert update_held.running() == []


def test_a_folder_that_cannot_be_read_holds_nothing_here_and_says_so(monkeypatch, caplog):
    monkeypatch.setattr(lxc_host, "companion", lambda: True)

    def link():
        raise lxc_update.DiskSafety("The light machines folder is a link.", "lxc_mount")

    monkeypatch.setattr(lxc_host, "companion_records", link)
    with caplog.at_level(logging.WARNING):
        assert update_held.running() == []
    assert "could not be read" in caplog.text  # the update itself refuses with the reason


def test_each_held_version_is_said_once_with_the_names(fresh, caplog):
    with caplog.at_level(logging.WARNING):
        assert update_held.note("2.1.6", ["debian-1", "web"])
    assert not update_held.note("2.1.6", ["debian-1", "web"])  # the next check: not again
    assert not update_held.note("", ["web"]) and not update_held.note("2.1.7", [])
    ((said,),) = [tuple(fresh)]
    assert said["text"] == {
        "title_key": "alert.update_held.title",
        "msg_key": "alert.update_held.msg",
        "params": {"version": "2.1.6", "names": "debian-1, web"},
    }
    assert said["dedup_key"] == "kiboto-update-held-2.1.6" and said["level"] == "warning"
    assert "Kiboto 2.1.6 waits: light machines are running (debian-1, web)." in caplog.text
    assert update_held.note("2.1.7", ["web"]) and len(fresh) == 2  # a newer version is said again


def test_the_daily_check_says_a_held_update_once(fresh, monkeypatch):
    monkeypatch.setattr(api_watch, "_announce", lambda v: None)
    import backend.api.system as system

    answer = {"update_available": True, "latest_version": "2.1.6", "held_by": ["web"]}

    async def ready(force=False, channel="stable"):
        return dict(answer)

    monkeypatch.setattr(system, "check_system_updates", ready)
    asyncio.run(api_watch.check_once(10.0))
    asyncio.run(api_watch.check_once(90_000.0))
    assert [s["text"]["params"] for s in fresh] == [{"version": "2.1.6", "names": "web"}]
    answer["held_by"] = []
    answer["latest_version"] = "2.1.7"
    asyncio.run(api_watch.check_once(200_000.0))
    assert len(fresh) == 1  # nothing holds 2.1.7


def test_the_check_answer_names_the_machines(monkeypatch):
    import backend.api.system as system

    Machines(monkeypatch, {"web": "running"})
    assert asyncio.run(system._with_hold({"update_available": True}))["held_by"] == ["web"]
    assert asyncio.run(system._with_hold({"update_available": False})) == {"update_available": False}


def _left_alone(tmp_path, reason=update_held.UPDATER_SAID, **more):
    data = {"result": "not_applied", "reason": reason, "to_image": "ghcr.io/x/kiboto:sha-abc1234", "at": 5, **more}
    (tmp_path / self_updater.RESULT_FILE).write_text(json.dumps(data))


def test_an_update_the_updater_left_alone_is_said_while_kiboto_keeps_running(fresh, tmp_path, monkeypatch):
    Machines(monkeypatch, {"web": "running"})
    _left_alone(tmp_path)
    assert update_held.from_updater(str(tmp_path))
    assert [s["text"]["params"] for s in fresh] == [{"version": "sha-abc1234", "names": "web"}]
    assert json.loads((tmp_path / self_updater.RESULT_FILE).read_text())["reported"] is True
    assert not update_held.from_updater(str(tmp_path))  # once; the next start does not say it again
    assert self_updater.report_last_update_result(str(tmp_path)) is None
    _left_alone(tmp_path, reason="the new version did not start")  # another reason: the start reports it
    assert not update_held.from_updater(str(tmp_path))
    (tmp_path / self_updater.RESULT_FILE).write_text(json.dumps({"result": "updated"}))
    assert not update_held.from_updater(str(tmp_path))
    assert len(fresh) == 1


def test_left_alone_when_the_machines_stopped_since_is_said_as_not_applied(fresh, tmp_path, monkeypatch):
    Machines(monkeypatch, {"web": "stopped"})
    _left_alone(tmp_path)
    events = []
    import backend.state as state

    monkeypatch.setattr(state, "add_event", lambda *a, **kw: events.append(a))
    assert update_held.from_updater(str(tmp_path))
    assert events and events[0][1] == "Update not applied"
    assert json.loads((tmp_path / self_updater.RESULT_FILE).read_text())["reported"] is True


def test_the_hourly_look_reads_the_updaters_result_and_never_raises(monkeypatch):
    seen = []
    monkeypatch.setattr(update_held, "from_updater", lambda: seen.append(1) or True)
    asyncio.run(api_watch._updater_left_alone())

    def broken():
        raise OSError("no data folder")

    monkeypatch.setattr(update_held, "from_updater", broken)
    asyncio.run(api_watch._updater_left_alone())
    assert seen == [1]


def test_stop_them_and_update_stops_cleanly_then_installs(monkeypatch):
    import backend.api.system as system

    box = Machines(monkeypatch, {"web": "running", "debian-1": "running", "old": "stopped"}, autostart={"web"})
    began = []

    def handoff(launch, persistent, active):
        began.append(update_held.running())  # nothing runs any more when the update begins
        return True

    workers = []
    monkeypatch.setattr(system.threading.Thread, "start", lambda thread: workers.append(thread))
    monkeypatch.setattr(lxc_update, "handoff", handoff)
    assert system._replace_companion("image", "companion", None, True)
    [watcher] = workers
    monkeypatch.setattr(system.Z_STATE, "shutting_down", True)  # the helper reached SIGTERM
    watcher.run()
    monkeypatch.setattr(system.Z_STATE, "shutting_down", False)
    assert box.stopped == ["debian-1", "web"] and began == [[]] and box.started == []
    # without the switch nothing is stopped: the handoff refuses as before
    box.states.update(web="running")
    box.stopped.clear()
    assert system._replace_companion("image", "companion")
    assert box.stopped == []


def test_an_update_that_does_not_begin_starts_the_machines_again(monkeypatch):
    import backend.api.system as system

    box = Machines(monkeypatch, {"web": "running", "debian-1": "running"}, autostart={"web"})
    monkeypatch.setattr(lxc_update, "handoff", lambda *a: False)
    assert not system._replace_companion("image", "companion", None, True)
    assert box.started == ["web"]  # set to start with Kiboto: started again; debian-1 stays off

    box.states.update(web="running", **{"debian-1": "running"})
    box.started.clear()

    def refused(*a):
        raise Refused("Check the persistent /app/data mount before updating.")

    monkeypatch.setattr(lxc_update, "handoff", refused)
    with pytest.raises(ApiError) as e:
        system._replace_companion("image", "companion", None, True)
    assert e.value.status_code == 409 and box.started == ["web"]


def test_a_machine_that_does_not_stop_is_named_and_nothing_is_installed(monkeypatch):
    import backend.api.system as system

    box = Machines(monkeypatch, {"a-web": "running", "b-db": "running"}, autostart={"a-web"})
    box.stuck = {"b-db"}
    monkeypatch.setattr(lxc_update, "handoff", lambda *a: pytest.fail("installed"))
    with pytest.raises(ApiError) as e:
        system._replace_companion("image", "companion", None, True)
    assert e.value.status_code == 409 and "b-db" in e.value.detail
    assert e.value.text == {"msg_key": "srv.lxc_off_first", "params": {"name": "b-db"}}
    assert box.started == ["a-web"]  # the one that did stop and starts with Kiboto is back


def test_machines_that_cannot_be_listed_or_started_again_are_only_logged(monkeypatch, caplog):
    box = Machines(monkeypatch, {"web": "stopped"}, autostart={"web"})
    assert update_held.start_again([]) == []

    def broken(name):
        raise Refused("busy")

    monkeypatch.setattr(lxc_machines, "start", broken)
    with caplog.at_level(logging.WARNING):
        assert update_held.start_again(["web"]) == []

    def unlisted():
        raise OSError("door away")

    monkeypatch.setattr(lxc_machines, "containers", unlisted)
    with caplog.at_level(logging.WARNING):
        assert update_held.start_again(["web"]) == []
    assert "did not start again" in caplog.text and "could not be read" in caplog.text
    assert box.started == []


def test_the_request_takes_the_switch_off_by_default():
    from backend.api.system import ApplySystemUpdateRequest

    assert ApplySystemUpdateRequest().stop_light_machines is False
    assert ApplySystemUpdateRequest(stop_light_machines=True).stop_light_machines is True


def test_the_held_mark_is_kept_beside_the_daily_checks_record():
    assert update_watch.state()["held_noted"] == ""
    assert update_watch.mark_held("2.1.6") and not update_watch.mark_held("2.1.6")
    assert update_watch.state()["held_noted"] == "2.1.6" and not update_watch.mark_held("")
