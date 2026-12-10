"""Kiboto OS: the front card reader's eject and rescan run in the door (cards.eject, cards.rescan)."""

import pytest

from backend import door
from backend.services import copy_engine as ce
from backend.services import host_door


def test_eject_and_rescan_go_through_the_door(monkeypatch):
    seen = []
    monkeypatch.setattr(door, "via", lambda op, here, **kw: seen.append((op, kw)) or True)
    monkeypatch.setattr(ce, "read_media_slots", lambda: {"sd": {"size": 0}, "tf": {"size": 0}})
    monkeypatch.setattr(ce, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(ce, "check_media_slot_transitions", lambda slots: None)
    monkeypatch.setattr(ce.time, "sleep", lambda s: None)
    ce.eject_media_slot("tf")
    ce.rescan_media_slots(force_usb_reset=False)
    assert seen == [("cards.eject", {"slot": "tf"}), ("cards.rescan", {"usb_reset": False})]


def test_the_door_takes_only_a_slot_name():
    for bad in ("../etc", "/mnt/disks/x", "sdb"):
        with pytest.raises(ValueError):
            ce.unmount_slot_here(bad)
    assert host_door.OPERATIONS["cards.eject"].args == {"slot": host_door.TEXT}
    assert host_door.OPERATIONS["cards.rescan"].args == {"usb_reset": host_door.ON}
