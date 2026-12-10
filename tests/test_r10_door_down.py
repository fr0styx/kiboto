"""D3: on Kiboto OS a root service that is down is said in plain words and alerted, not shown as
the tools' own permission errors."""

import pytest

from backend import door, runtime
from backend.services import door_watch


def _denied():
    raise PermissionError(13, "Permission denied: '/etc/samba/smb.conf'")


def test_without_root_a_permission_error_says_the_root_service_is_down(monkeypatch):
    monkeypatch.setattr(door, "available", lambda sock=None: False)
    monkeypatch.setattr(runtime, "without_root", lambda: True)
    with pytest.raises(door.RootServiceDown) as e:
        door.via("samba.write", _denied)
    assert "root service is not running" in str(e.value)
    assert e.value.text == {"msg_key": "srv.root_service_down", "params": {}}  # gitleaks:allow (a text key)
    # an answer that needs no root still comes back from here
    assert door.via("x.read", lambda: 42) == 42


def test_with_root_the_tool_s_own_error_stays(monkeypatch):
    monkeypatch.setattr(door, "available", lambda sock=None: False)
    monkeypatch.setattr(runtime, "without_root", lambda: False)
    with pytest.raises(PermissionError) as e:
        door.via("samba.write", _denied)
    assert not isinstance(e.value, door.RootServiceDown)


def test_a_door_that_cannot_be_reached_falls_back_the_same_way(monkeypatch):
    monkeypatch.setattr(door, "available", lambda sock=None: True)
    monkeypatch.setattr(door, "call", lambda op, **k: (_ for _ in ()).throw(ConnectionRefusedError()))
    monkeypatch.setattr(runtime, "without_root", lambda: True)
    with pytest.raises(door.RootServiceDown):
        door.via("samba.write", _denied)


def test_the_page_gets_a_plain_503():
    import asyncio

    from backend.errors import root_service_down_handler

    res = asyncio.run(root_service_down_handler(None, door.RootServiceDown()))
    body = res.body.decode()
    assert res.status_code == 503 and "root_service_down" in body and "srv.root_service_down" in body
    assert "root service is not running" in body


def test_two_missed_looks_alert_once_and_an_answer_says_it_is_back(monkeypatch):
    monkeypatch.setattr(door_watch, "_watched", lambda: True)
    monkeypatch.setattr(door_watch, "_STATE", {"at": 0.0, "missed": 0, "told": False})
    sent = []
    send = lambda **k: sent.append(k["dedup_key"])  # noqa: E731
    up = {"now": False}
    look = lambda t: door_watch.check(t, answers=lambda: up["now"], send=send)  # noqa: E731
    assert look(1000) == "" and sent == []  # one miss: maybe a restart
    assert look(1100) == ""  # too soon to look again
    assert look(1300) == "down" and sent == ["root-service-down"]
    assert look(1600) == "" and sent == ["root-service-down"]  # told once
    up["now"] = True
    assert look(1900) == "back" and sent == ["root-service-down", "root-service-back"]
    assert look(2200) == ""


def test_not_watched_where_the_web_process_has_root(monkeypatch):
    monkeypatch.setattr(runtime, "without_root", lambda: False)
    monkeypatch.setattr(door_watch, "_STATE", {"at": 0.0, "missed": 5, "told": False})
    assert door_watch.check(10_000, answers=lambda: False, send=lambda **k: None) == ""


def test_an_older_door_that_runs_is_not_called_down(monkeypatch):
    """Review: a door of the version before answered "no such operation", and the permission error of
    doing it here was said as "the root service is not running"."""
    monkeypatch.setattr(door, "available", lambda sock=None: True)
    monkeypatch.setattr(door, "call", lambda op, **k: (_ for _ in ()).throw(door.DoorError("no such operation: x")))
    monkeypatch.setattr(runtime, "without_root", lambda: True)
    with pytest.raises(PermissionError) as e:
        door.via("x.new", _denied)
    assert not isinstance(e.value, door.RootServiceDown)


def test_a_read_only_system_folder_or_a_failing_root_tool_says_the_same(monkeypatch):
    """VM trial 31 (C5): with the door stopped, start-once gave a bare 500 instead of saying so."""
    import errno
    import subprocess

    monkeypatch.setattr(door, "available", lambda sock=None: False)
    monkeypatch.setattr(runtime, "without_root", lambda: True)

    def read_only():
        raise OSError(errno.EROFS, "Read-only file system: '/boot/grub/grubenv'")

    def tool_failed():
        raise subprocess.CalledProcessError(1, ["grub-editenv", "set"], output="", stderr="Permission denied")

    for here in (read_only, tool_failed):
        with pytest.raises(door.RootServiceDown):
            door.via("boot.start_once", here)
    # other failures stay what they are
    with pytest.raises(FileNotFoundError):
        door.via("x.read", lambda: (_ for _ in ()).throw(FileNotFoundError(2, "gone")))
    with pytest.raises(ValueError):
        door.via("x.read", lambda: (_ for _ in ()).throw(ValueError("not a copy")))
    monkeypatch.setattr(runtime, "without_root", lambda: False)
    with pytest.raises(subprocess.CalledProcessError):
        door.via("boot.start_once", tool_failed)
