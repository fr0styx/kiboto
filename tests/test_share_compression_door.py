"""Kiboto OS: a share's compression is set by the root service (shares.set_compression), which
looks the share's folder up by name; the web process only names the share and the value."""

import os
from types import SimpleNamespace

import pytest

from backend import config
from backend.hardware import share_compression as sc
from backend.services import host_door

MEDIA = os.path.join(os.path.realpath(config.POOL_PATH), "media")


class Pal:
    def list_shares(self):
        return [
            SimpleNamespace(name="media", mountpoint=MEDIA),
            SimpleNamespace(name="x", mountpoint=""),
            SimpleNamespace(name="sys", mountpoint="/etc"),  # the share list is the web process's file
            SimpleNamespace(name="opt", mountpoint="-o"),
        ]


def test_the_folder_is_looked_up_by_name(monkeypatch):
    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", Pal)
    seen = []
    monkeypatch.setattr(
        sc, "set_value", lambda path, value, asleep=None, **_kw: seen.append((path, value)) or {"value": value}
    )
    op = host_door.OPERATIONS["shares.set_compression"].run
    assert op(name="media", value="zstd") == {"value": "zstd"}
    assert seen == [(MEDIA, "zstd")]
    for missing in ("x", "nope", "../etc"):
        with pytest.raises(sc.CompressionError):
            op(name=missing, value="zstd")
    for outside in ("sys", "opt"):  # checked as any share's folder before root sets anything (OS9-DOOR-29)
        with pytest.raises(ValueError):
            op(name=outside, value="zstd")
    assert len(seen) == 1


def test_the_operation_is_registered():
    assert host_door.OPERATIONS["shares.set_compression"].args == {"name": host_door.TEXT, "value": host_door.TEXT}


def test_the_api_asks_the_door_on_the_os(monkeypatch):
    from backend import door
    from backend.api import storage

    monkeypatch.setattr(
        storage,
        "_share_path",
        lambda name: (SimpleNamespace(get_capabilities=lambda: SimpleNamespace(is_observer_mode=False)), "/p"),
    )
    monkeypatch.setattr(storage, "_compression_through_door", lambda: True)
    asked = []
    monkeypatch.setattr(door, "call", lambda op, **kw: asked.append((op, kw)) or {"value": kw["value"]})
    assert storage.set_share_compression("media", SimpleNamespace(value="lz4")) == {"value": "lz4"}
    assert asked == [("shares.set_compression", {"name": "media", "value": "lz4"})]

    def refuse(op, **kw):
        raise door.DoorError("Choose one of: off, lz4", kind="value")

    monkeypatch.setattr(door, "call", refuse)
    with pytest.raises(storage.HTTPException) as e:
        storage.set_share_compression("media", SimpleNamespace(value="bad"))
    assert e.value.status_code == 409 and "Choose one of" in e.value.detail
