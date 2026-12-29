"""System disk page decisions, rejection paths and restart notifications. No real disks."""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.api import system_disk as api
from backend.errors import ApiError
from backend.services import system_disks as svc


@pytest.fixture
def fake(monkeypatch):
    seen = {
        "state": "two",
        "disks": [{"id": "a", "dev": "first", "state": "healthy"}, {"id": "b", "state": "healthy"}],
        "since": 32,
    }
    call = Mock(return_value=seen)
    keep = Mock()
    follow = Mock()
    tell = Mock()
    monkeypatch.setattr(svc.door, "via", call)
    monkeypatch.setattr(svc.system_disk_care, "_keep", keep)
    monkeypatch.setattr(svc.system_disk_care, "state", lambda: {})
    monkeypatch.setattr(svc, "_follow", follow)
    monkeypatch.setattr(svc, "_tell", tell)
    return SimpleNamespace(call=call, keep=keep, follow=follow, tell=tell, seen=seen)


def test_cached_bay_and_wear_only(fake, monkeypatch):
    from backend.services import drive_replace_guide

    monkeypatch.setattr(drive_replace_guide, "bay_of", lambda dev: "A")
    monkeypatch.setattr(svc, "cached_smart_detail", lambda *_: {"nvme_endurance": {"percentage_used": 9}})
    monkeypatch.setattr(svc.boot_environments, "_read_status", lambda _: {"copies": [{"made_at": 18}]})
    page = asyncio.run(api.get_system_disks())
    assert page["old_copies"] and page["failed_at"] is None
    assert page["disks"][0]["place"] == "A" and page["disks"][0]["worn"] == 9
    assert page["disks"][1] == fake.seen["disks"][1]
    fake.call.side_effect = ValueError("changed")
    with pytest.raises(ApiError) as err:
        asyncio.run(api.get_system_disks())
    assert err.value.status_code == 409


@pytest.mark.parametrize("cmd", ["add", "move", "remove", "stop"])
def test_guarded_disk_commands(fake, monkeypatch, cmd):
    from backend import auth

    request = object()

    class Person(dict):
        user_id = "qa-user"

    person = Person(user_id="qa-user")
    token = Person({next(iter(auth.NON_SESSION_FLAGS)): True})
    target = cmd in ("add", "move")
    model = api.SystemDiskToAdd if target else api.SystemDiskToRemove
    body = model(disk="drive-2", current_password="fixture", **({"seen": "reviewed"} if target else {}))
    fn = getattr(api, cmd + "_system_disk")
    confirm = Mock()
    monkeypatch.setattr(api, "confirm_or_raise", confirm)
    with pytest.raises(ApiError) as exc:
        asyncio.run(fn(body, request, token))
    assert exc.value.status_code == 403
    confirm.assert_not_called()
    fake.call.assert_not_called()
    confirm.side_effect = ApiError(428, "confirm", "confirmation_required")
    with pytest.raises(ApiError) as exc:
        asyncio.run(fn(body, request, person))
    assert exc.value.status_code == 428
    fake.call.assert_not_called()
    confirm.assert_called_once_with(request, person, "system.disk_" + cmd, "drive-2")
    confirm.side_effect = None
    fake.call.side_effect = PermissionError("password not right")
    assert asyncio.run(fn(body, request, person)).status_code == 403
    fake.keep.assert_not_called()
    fake.follow.assert_not_called()
    fake.call.side_effect = ValueError("inventory changed")
    with pytest.raises(ApiError) as exc:
        asyncio.run(fn(body, request, person))
    assert exc.value.status_code == 409
    fake.call.side_effect = None
    assert asyncio.run(fn(body, request, person)) == fake.seen
    assert fake.call.call_args.args[0] == "sysdisks." + cmd
    assert fake.call.call_args.kwargs == {
        "disk": "drive-2",
        "user_id": "qa-user",
        "password": "fixture",
        **({"seen": "reviewed"} if target else {}),
    }
    assert fake.follow.call_count == int(cmd == "move")


def test_power_after_copy_checks_and_stops_guests_first(monkeypatch):
    from backend.api import system

    calls = []
    monkeypatch.setattr(system, "nothing_in_the_way", lambda *args, **kwargs: calls.append("ready"))
    monkeypatch.setattr(system, "machines_first", lambda: calls.append("guests"))
    monkeypatch.setattr(system, "trigger_power_action", lambda op: calls.append(op) or True)
    assert api.guarded_power("reboot", False)
    assert calls == ["ready", "guests", "reboot"]

    def refuse(*args, **kwargs):
        raise ApiError(409, "busy", "busy_jobs")

    monkeypatch.setattr(system, "nothing_in_the_way", refuse)
    with pytest.raises(RuntimeError):
        api.guarded_power("reboot", False)
    assert len(calls) == 3


@pytest.mark.parametrize("bios,action", [(False, "reboot"), (True, "shutdown")])
def test_follow_waits_for_copy_and_clean_restart(fake, monkeypatch, bios, action):
    power = Mock(side_effect=[RuntimeError("busy"), False, True])
    monkeypatch.setattr(svc, "power", power)
    clock = iter([2, 2, 1803, 1804, 1805])
    monkeypatch.setattr(svc, "time", SimpleNamespace(monotonic=lambda: next(clock, 1900), time=time.time))
    ready = {"job": {"kind": "move", "step": "ready", "bios": bios}}
    fake.call.side_effect = [
        {"job": {"kind": "move", "step": "first"}},
        {"job": {**ready["job"], "running": True}},
        ready,
        ready,
        ready,
    ]
    assert svc.follow(lambda t: None) == "restarts"
    assert power.call_count == 3
    assert all(c.args[0] == action and not c.args[1] for c in power.call_args_list)
    fake.call.side_effect = OSError("unavailable")
    assert svc.follow() == "lost"
    fake.call.side_effect = None
    assert svc.follow() == "ended"
    assert power.call_count == 3


def test_members_are_read_from_the_root_file_system(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(svc.boot_environments, "detect_root_layout", lambda: {"root_source": "/dev/vda3"})
    monkeypatch.setattr(svc, "HOST_SYS", str(tmp_path))
    assert not svc.two()
    root = tmp_path / "fs/btrfs/system"
    (root / "devices/vda3").mkdir(parents=True)
    assert not svc.two()
    for i in ("1", "2"):
        (root / "devinfo" / i).mkdir(parents=True)
    assert svc.two()


def test_failure_reminders_and_unknown_health(fake, monkeypatch):
    kept = {}
    monkeypatch.setattr(svc, "two", lambda: True)
    monkeypatch.setattr(svc.system_disk_care, "state", lambda: dict(kept))
    fake.keep.side_effect = kept.update
    fake.seen.update(state="failed")
    fake.seen["disks"][1]["state"] = "errors"
    assert svc.tick(100000) == "failed"
    assert svc.tick(100001) == ""
    assert svc.tick(200000) == "still"
    fake.seen.update(state="unsure")
    assert svc.tick(200001) == ""
    fake.seen.update(state="two")
    fake.seen["disks"][1]["state"] = "healthy"
    assert svc.tick(200002) == "fixed"
    assert kept["pair_failed_at"] is None
    monkeypatch.setattr(svc, "two", lambda: False)
    kept["pair_failed_at"] = 100001
    assert svc.tick(300001) == ""
    assert kept["pair_failed_at"] is None


@pytest.mark.parametrize(
    "key,seen,outcome",
    [
        ("pair_began", {"state": "two"}, "added"),
        ("pair_began", {"job": {"failed": "copy", "joined": True}}, "unfinished_in"),
        ("pair_began", {"job": {"failed": "busy"}}, "unfinished"),
        ("pair_began", {"job": {"running": True}}, ""),
        ("move_began", {"job": {"step": "first"}}, ""),
        ("move_began", {"job": {"step": "arrive"}}, ""),
        ("move_began", {"job": {"failed": "read"}}, "not_moved"),
        ("move_began", {"left": {"model": "old"}}, "left"),
        ("move_began", {"moved": {"from": "old"}}, "moved"),
    ],
)
def test_follow_up_only_announces_known_results(fake, monkeypatch, key, seen, outcome):
    monkeypatch.setattr(svc.system_disk_care, "state", lambda: {key: 1})
    fake.call.return_value = seen
    assert svc.tick() == outcome
    if outcome:
        assert fake.tell.call_args.args[0] == outcome
    else:
        fake.tell.assert_not_called()
    assert fake.follow.called == (seen.get("job", {}).get("step") == "first")
