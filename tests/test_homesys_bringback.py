"""Bringing the private folders a copy of the system still holds back into the running system, without
rolling it back: a copy that was the main system before "Make permanent" carried them took them along.

The same rule as Make permanent's move: only into an empty folder or a missing place, one rename each
(never a copy and a delete), anything with content stays in the copy and is said, and a run cut short
is finished by the next one. Stand-ins: a subvolume is a folder with a .kbsubvol file in it (it moves
with the folder); the stand-in btrfs lists those below a folder, as `btrfs subvolume list -o` does."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import config, places
from backend.auth import AuthenticatedPrincipal
from backend.errors import SaidError
from backend.services import boot_environments as be
from backend.services import boot_nested

# OS10-OS-5: the route asks a person's own sign-in and a confirmation; the tests call it as the
# page does once asked (conftest treats the confirmation as given)
_ASKED = {
    "request": SimpleNamespace(headers={}, url=SimpleNamespace(path="/x"), client=None),
    "principal": AuthenticatedPrincipal(user_id="u1", username="admin", role_id="admin"),
}

ROLLBACK = "@kiboto-pre-rollback-20261130-010203"
COPY = "@kiboto-pre-2.1.1-20261201-010203"
LAYOUT = {"root_fs": "btrfs", "root_source": "/dev/vda2", "root_subvol": "@rootfs", "menu_entries": False}
HOMES = "mnt/storage/homes"


@pytest.fixture(autouse=True)
def _homes_root(monkeypatch):
    monkeypatch.setattr(places, "homes_root", lambda: "/" + HOMES)
    monkeypatch.setattr(config, "POOL_PATH", "/mnt/storage")


def _home(root: Path, rel: str, files: dict[str, str] | None = None) -> None:
    (root / rel).mkdir(parents=True, exist_ok=True)
    (root / rel / ".kbsubvol").write_text("", encoding="utf-8")
    for k, v in (files or {}).items():
        (root / rel / k).write_text(v, encoding="utf-8")


def _copy(top: Path, name: str, kind: str) -> None:
    (top / name / "etc" / "kiboto").mkdir(parents=True)
    (top / name / be.MARK).write_text(json.dumps({"name": name, "made_at": 1764464523, "kind": kind}))


@pytest.fixture
def disk(tmp_path, monkeypatch):
    top = tmp_path / "top"
    (top / "@rootfs" / HOMES / "sam").mkdir(parents=True)  # the running system: an empty place for sam
    _copy(top, ROLLBACK, "rollback")
    _home(top / ROLLBACK, f"{HOMES}/sam", {"notes.txt": "mine"})
    _home(top / ROLLBACK, f"{HOMES}/joe", {"j.txt": "joe's"})
    _copy(top, COPY, "kiboto")
    data = tmp_path / "data"
    data.mkdir()
    calls: list[list[str]] = []

    def run(cmd, **_kw):
        calls.append(list(cmd))
        if cmd[1:4] == ["subvolume", "list", "-o"]:
            base = Path(cmd[4])
            lines = [
                f"ID 300 gen 1 top level 256 path {m.parent.relative_to(top)}"
                for m in sorted(base.rglob(".kbsubvol"))
                if m.parent != base
            ]
            return SimpleNamespace(returncode=0, stdout="\n".join(lines) + "\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(be, "TOP_LOCK", str(tmp_path / "be.lock"))
    return SimpleNamespace(top=top, data=data, run=run, calls=calls)


def _bring(d, name=ROLLBACK, **layout):
    return be.bring_back_folders(
        name, layout=dict(LAYOUT, **layout), run_fn=d.run, top=str(d.top), data_dir=str(d.data)
    )


def _listed(d):
    return {c["name"]: c for c in be.list_boot_environments(layout=dict(LAYOUT), data_dir=str(d.data))}


def test_the_folders_come_back_into_the_running_system(disk):
    res = _bring(disk)
    assert sorted(f["person"] for f in res["moved"]) == ["joe", "sam"] and res["stay"] == []
    system = disk.top / "@rootfs" / HOMES
    assert (system / "sam" / "notes.txt").read_text(encoding="utf-8") == "mine"  # moved, not copied
    assert (system / "joe" / "j.txt").exists()  # its place was missing: made, then moved into
    assert not (disk.top / ROLLBACK / HOMES / "sam").exists()
    assert not [c for c in disk.calls if c[1:3] == ["subvolume", "delete"]]
    assert _listed(disk)[ROLLBACK]["holds"] == []  # the list follows
    # nothing held any more: the copy can go
    assert (
        be.delete_copy(ROLLBACK, layout=dict(LAYOUT), run_fn=disk.run, top=str(disk.top), data_dir=str(disk.data))[
            "deleted"
        ]
        == ROLLBACK
    )


def test_a_place_with_something_in_it_keeps_it_and_the_folder_stays(disk, monkeypatch):
    system = disk.top / "@rootfs" / HOMES
    (system / "sam" / "new.txt").write_text("made since", encoding="utf-8")  # not empty
    _home(disk.top / "@rootfs", f"{HOMES}/joe")  # the running system's own folder, empty
    res = _bring(disk)
    assert res["moved"] == []
    assert sorted((f["person"], f["why"]) for f in res["stay"]) == [("joe", "same_place"), ("sam", "not_empty")]
    assert (system / "sam" / "new.txt").exists() and not (system / "sam" / "notes.txt").exists()
    assert (disk.top / ROLLBACK / HOMES / "sam" / "notes.txt").exists()
    assert (disk.top / ROLLBACK / HOMES / "joe" / "j.txt").exists()
    holds = _listed(disk)[ROLLBACK]["holds"]
    assert sorted((h["person"], h["back"]) for h in holds) == [("joe", False), ("sam", False)]


def test_a_refused_rename_puts_the_empty_place_back(disk, monkeypatch):
    real = os.rename

    def refuse(src, dst, **_kw):
        if str(dst).endswith("/sam"):
            raise OSError(18, "Invalid cross-device link")
        return real(src, dst)

    monkeypatch.setattr(boot_nested.os, "rename", refuse)
    res = _bring(disk)
    assert [(f["person"], f["why"]) for f in res["stay"]] == [("sam", "failed")]
    assert [f["person"] for f in res["moved"]] == ["joe"]
    assert (disk.top / "@rootfs" / HOMES / "sam").is_dir()  # its empty place, as it was
    assert (disk.top / ROLLBACK / HOMES / "sam" / "notes.txt").exists()


def test_a_run_cut_short_is_finished_by_the_next(disk):
    # the power went after the empty place was taken away and before the rename
    (disk.top / "@rootfs" / HOMES / "sam").rmdir()
    res = _bring(disk)
    assert sorted(f["person"] for f in res["moved"]) == ["joe", "sam"]
    again = _bring(disk)  # and once more: nothing moves twice, nothing is lost
    assert again == {"ok": True, "name": ROLLBACK, "moved": [], "stay": []}
    assert (disk.top / "@rootfs" / HOMES / "sam" / "notes.txt").exists()


def test_a_link_on_the_way_is_never_followed(disk, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    storage = disk.top / "@rootfs" / "mnt" / "storage"
    (storage / "homes" / "sam").rmdir()
    (storage / "homes").rmdir()
    storage.rmdir()
    storage.symlink_to(outside)
    res = _bring(disk)
    assert res["moved"] == [] and {f["why"] for f in res["stay"]} == {"not_empty"}
    assert list(outside.iterdir()) == []


def test_it_is_refused_where_it_cannot_apply(disk):
    with pytest.raises(SaidError) as e:
        _bring(disk, "@kiboto-pre-gone-1")
    assert e.value.text["msg_key"] == "srv.boot_once_unknown"
    with pytest.raises(SaidError):
        _bring(disk, "../etc")
    with pytest.raises(SaidError) as e:
        _bring(disk, started_from_copy=True, root_subvol=COPY)
    assert e.value.text["msg_key"] == "srv.boot_once_in_copy"
    with pytest.raises(SaidError):
        _bring(disk, root_fs="ext4")
    assert (disk.top / ROLLBACK / HOMES / "sam" / "notes.txt").exists()


def test_the_list_says_what_each_copy_holds_and_follows_it(disk):
    layout = dict(LAYOUT)
    assert be.refresh_list(str(disk.data), layout=layout, run_fn=disk.run, top=str(disk.top)) is True
    holds = _listed(disk)[ROLLBACK]["holds"]
    assert sorted((h["person"], h["path"], h["back"]) for h in holds) == [
        ("joe", f"/{HOMES}/joe", True),
        ("sam", f"/{HOMES}/sam", True),
    ]
    assert _listed(disk)[COPY]["holds"] == []
    assert be.refresh_list(str(disk.data), layout=layout, run_fn=disk.run, top=str(disk.top)) is False
    (disk.top / "@rootfs" / HOMES / "sam" / "x").write_text("x", encoding="utf-8")  # sam can't come back now
    assert be.refresh_list(str(disk.data), layout=layout, run_fn=disk.run, top=str(disk.top)) is True


def test_the_delete_refusal_points_to_the_action(disk):
    with pytest.raises(SaidError) as e:
        be.delete_copy(ROLLBACK, layout=dict(LAYOUT), run_fn=disk.run, top=str(disk.top), data_dir=str(disk.data))
    assert "Bring it back first (Bring these private folders back)" in str(e.value)
    assert (disk.top / ROLLBACK).is_dir()


def test_the_route_and_the_door(monkeypatch):
    import asyncio

    from backend import door, machine_key
    from backend.api.machine import StartOnceRequest, bring_back_boot_folders
    from backend.services import host_door

    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(be, "running_from_copy", lambda: False)
    monkeypatch.setattr(be, "boot_environment_status", lambda **_kw: {"root_fs": "btrfs", "snapshots": []})
    asked = []

    def via(op, fn, **kw):
        asked.append((op, kw))
        if kw["name"] == "@kiboto-pre-gone-1":
            raise SaidError("There is no such copy.", "boot_once_unknown")
        return {
            "ok": True,
            "moved": [{"path": f"/{HOMES}/sam", "person": "sam", "from": ROLLBACK}],
            "stay": [{"path": f"/{HOMES}/ann", "person": "ann", "why": "not_empty"}, "junk"],
        }

    monkeypatch.setattr(door, "via", via)
    res = asyncio.run(bring_back_boot_folders(StartOnceRequest(name=ROLLBACK), **_ASKED))
    assert asked[-1] == ("boot.bring_back", {"name": ROLLBACK})
    assert res["moved"] == [{"path": f"/{HOMES}/sam", "person": "sam", "why": ""}]
    assert res["stay"] == [{"path": f"/{HOMES}/ann", "person": "ann", "why": "not_empty"}]
    assert res["root_fs"] == "btrfs"
    from backend.errors import ApiError

    with pytest.raises(ApiError) as e:
        asyncio.run(bring_back_boot_folders(StartOnceRequest(name="@kiboto-pre-gone-1"), **_ASKED))
    assert e.value.status_code == 409
    monkeypatch.setattr(door, "via", lambda op, fn, **kw: (_ for _ in ()).throw(RuntimeError("door down")))
    with pytest.raises(ApiError) as e:
        asyncio.run(bring_back_boot_folders(StartOnceRequest(name=ROLLBACK), **_ASKED))
    assert e.value.status_code == 500
    monkeypatch.setattr(be, "running_from_copy", lambda: True)
    with pytest.raises(ApiError) as e:
        asyncio.run(bring_back_boot_folders(StartOnceRequest(name=ROLLBACK), **_ASKED))
    assert e.value.status_code == 409
    monkeypatch.setattr(machine_key, "active", lambda: False)
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as e:
        asyncio.run(bring_back_boot_folders(StartOnceRequest(name=ROLLBACK), **_ASKED))
    assert e.value.status_code == 404
    assert set(host_door.OPERATIONS["boot.bring_back"].args) == {"name"}
    monkeypatch.setattr(be, "bring_back_folders", lambda name, data_dir="", **_kw: {"name": name, "data_dir": data_dir})
    assert host_door._boot_bring_back(ROLLBACK)["name"] == ROLLBACK


def test_a_failing_list_brings_nothing_back(disk):
    def broken(cmd, **_kw):
        if cmd[1:3] == ["subvolume", "list"]:
            raise subprocess.CalledProcessError(1, cmd)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    res = be.bring_back_folders(
        ROLLBACK, layout=dict(LAYOUT), run_fn=broken, top=str(disk.top), data_dir=str(disk.data)
    )
    assert res["moved"] == [] and (disk.top / ROLLBACK / HOMES / "sam" / "notes.txt").exists()
