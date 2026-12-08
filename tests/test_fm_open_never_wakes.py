"""Opening File Explorer never reaches a sleeping disk unless the person said yes to waking it.

The disk here is a folder whose every stat, lstat, scandir and listdir is recorded and refused,
as reading it would spin the disk up (on Unraid's shared folders even a link check or "does it
exist" does). Its sleep is told from the path's words only, as Unraid's spin state tells it."""

import errno
import os

import pytest

from backend.api.files import browse as br

DEV = "sdz"


@pytest.fixture
def disk(tmp_path, monkeypatch):
    """(sleeping folder, awake folder, touched list, state); state["asleep"] puts the disk to sleep."""
    from backend import config

    root = tmp_path.resolve()
    sleeping = root / "share"
    (sleeping / "deep" / "folder").mkdir(parents=True)
    awake = root / "awake"
    awake.mkdir()
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(root)])
    state = {"asleep": True}
    touched: list[tuple[str, str]] = []
    top = str(sleeping)

    def on_disk(p) -> bool:
        return isinstance(p, (str, bytes, os.PathLike)) and os.fsdecode(p).startswith(top)

    def resolve(p, *_a, **_kw):
        return DEV if on_disk(p) else ""

    def standby(d, *_a, **_kw):
        return state["asleep"] and (d == DEV or on_disk(d))

    monkeypatch.setattr("backend.services.rag_standby.resolve_path_backing_dev", resolve)
    monkeypatch.setattr("backend.services.rag_standby.is_backing_disk_in_standby", standby)

    def guarded(fn):
        def inner(p, *a, **kw):
            if state["asleep"] and on_disk(p):
                touched.append((fn.__name__, os.fsdecode(p)))
                raise OSError(errno.EIO, "a sleeping disk was read", os.fsdecode(p))
            return fn(p, *a, **kw)

        return inner

    for name in ("stat", "lstat", "scandir", "listdir"):
        monkeypatch.setattr(os, name, guarded(getattr(os, name)))
    return sleeping, awake, touched, state


def test_the_asleep_guard_decides_from_the_path_words(disk):
    sleeping, awake, touched, _state = disk
    assert br.folder_asleep(str(sleeping / "deep" / "folder")) is True
    assert touched == []  # no link resolved, no "does it exist" on the sleeping disk
    assert br.folder_asleep(str(awake)) is False
    assert br.folder_asleep("/etc") is False  # outside the folders: refused later, not asked here


@pytest.mark.real_confirmations
def test_opening_a_folder_asks_before_anything_reads_its_disk(client, auth_headers, disk):
    sleeping, _awake, touched, _state = disk
    r = client.get("/api/browse", params={"path": str(sleeping / "deep" / "folder")}, headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "folder.wake"
    assert touched == []  # the access check's link resolving waits for the person's yes


def test_the_favorites_list_leaves_a_sleeping_disk_alone(client, auth_headers, disk):
    sleeping, awake, touched, state = disk
    state["asleep"] = False
    for folder in (sleeping / "deep", awake):
        added = client.post("/api/fs/favorites", json={"path": str(folder)}, headers=auth_headers)
        assert added.status_code == 200, added.text
    state["asleep"] = True
    r = client.get("/api/fs/favorites", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert touched == []  # no link resolved, no "is it a folder" on the sleeping disk
    by_path = {f["path"]: f for f in r.json()["favorites"]}
    assert by_path[str(sleeping / "deep")] == {
        "path": str(sleeping / "deep"),
        "name": "deep",
        "available": True,
        "asleep": True,
    }
    assert by_path[str(awake)]["available"] is True and "asleep" not in by_path[str(awake)]


def test_folder_sizes_say_asleep_without_reading_the_disk(client, auth_headers, disk):
    sleeping, _awake, touched, _state = disk
    folder = str(sleeping / "deep" / "folder")
    r = client.post("/api/fs/folder-sizes", json={"paths": [folder]}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["sizes"][folder]["state"] == "asleep"
    assert touched == []  # the path's links are resolved only on an awake disk
