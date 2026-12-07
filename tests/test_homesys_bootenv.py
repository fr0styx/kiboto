"""Copies of the system and people's private folders (subvolumes inside @rootfs).

A btrfs snapshot never takes the subvolumes inside it along: a copy has an empty folder where each
private folder is. A copy notes what it left out; "Make permanent" carries the folders into the new
system at the start that swaps it in (only into an empty place); a copy that still holds one is never
deleted; and the boot menu lists every copy the page lists."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import config, places
from backend.errors import SaidError
from backend.services import boot_carry, boot_nested
from backend.services import boot_environments as be

COPY = "@kiboto-pre-2.1.1-20261201-010203"
ROLLBACK = "@kiboto-pre-rollback-20261130-010203"
BACKUP = "@kiboto-pre-rollback-20261202-000000"
LAYOUT = {"root_fs": "btrfs", "root_source": "/dev/vda2", "root_subvol": "@rootfs", "menu_entries": True}
HOMES = "mnt/storage/homes"


@pytest.fixture(autouse=True)
def _homes_root(monkeypatch):
    monkeypatch.setattr(places, "homes_root", lambda: "/" + HOMES)
    monkeypatch.setattr(config, "POOL_PATH", "/mnt/storage")


def _system(root: Path, kernel: str, subvol: str, mark: dict | None = None) -> None:
    (root / "boot" / "grub" / "x86_64-efi").mkdir(parents=True)
    (root / "boot" / f"vmlinuz-{kernel}").write_bytes(b"k")
    (root / "boot" / f"initrd.img-{kernel}").write_bytes(b"i")
    (root / "etc" / "kiboto").mkdir(parents=True)
    (root / "etc" / "fstab").write_text(f"UUID=abc / btrfs defaults,subvol={subvol} 0 0\n", encoding="utf-8")
    if mark is not None:
        (root / be.MARK).write_text(json.dumps(mark), encoding="utf-8")


def _listing(top: Path, subvol: str, nested: dict[str, list[str]]) -> str:
    return "".join(
        f"ID {300 + i} gen 9 top level 256 path <FS_TREE>/{subvol}/{p}\n" for i, p in enumerate(nested.get(subvol, []))
    )


@pytest.fixture
def disk(tmp_path, monkeypatch):
    top = tmp_path / "top"
    _system(top / "@rootfs", "6.12.60", "@rootfs")
    _system(top / COPY, "6.12.48", COPY, {"name": COPY, "made_at": 1764550923, "kind": "kiboto", "before": "2.1.1"})
    esp = tmp_path / "esp"
    esp.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    calls: list[list[str]] = []
    nested: dict[str, list[str]] = {}
    env: dict[str, str] = {}
    fail_delete: list[str] = []

    def run(cmd, **_kw):
        calls.append(list(cmd))
        if cmd[1:3] == ["subvolume", "snapshot"]:
            subprocess.run(["cp", "-R", cmd[-2], cmd[-1]], check=True)
        elif cmd[1:3] == ["subvolume", "delete"]:
            if fail_delete:
                raise subprocess.CalledProcessError(1, cmd, stderr=fail_delete[0])
            subprocess.run(["rm", "-rf", cmd[-1]], check=True)
        elif cmd[1:4] == ["subvolume", "list", "-o"]:
            return SimpleNamespace(returncode=0, stdout=_listing(top, os.path.basename(cmd[4]), nested), stderr="")
        elif cmd[0] == "blkid":
            return SimpleNamespace(returncode=0, stdout="1111-2222\n", stderr="")
        elif cmd[0] == "findmnt":
            return SimpleNamespace(returncode=0, stdout="AAAA-BBBB\n", stderr="")
        elif cmd[0].endswith("grub-editenv"):
            if cmd[2] == "set":
                k, v = cmd[3].split("=", 1)
                env[k] = v
            elif cmd[2] == "create":
                Path(cmd[1]).write_text("", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="".join(f"{k}={v}\n" for k, v in env.items()), stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(boot_carry, "KEYS_DIR", str(tmp_path / "keys"))
    monkeypatch.setattr(be, "TOP_LOCK", str(tmp_path / "be.lock"))
    monkeypatch.setattr(be, "_kernel_cmdline", lambda default_grub=None: "quiet")
    monkeypatch.setattr(be, "with_iommu_flags", lambda kargs: kargs)
    return SimpleNamespace(
        top=top, esp=esp, data=data, run=run, calls=calls, nested=nested, grub=tmp_path / "42", fail=fail_delete
    )


def _kw(d):
    return {"layout": dict(LAYOUT), "run_fn": d.run, "top": str(d.top), "data_dir": str(d.data)}


# --- reading btrfs's list ---------------------------------------------------------------------------


def test_the_list_is_read_as_paths_inside_the_system():
    text = (
        "ID 300 gen 9 top level 256 path <FS_TREE>/@rootfs/mnt/storage/homes/sam\n"
        "ID 301 gen 9 top level 256 path @rootfs/mnt/storage/homes/ann\n"
        "ID 302 gen 9 top level 256 path var/lib/machines\n"
        "ID 303 gen 9 top level 300 path @rootfs/mnt/storage/homes/sam/games\n"  # moves with sam
        "ID 304 gen 9 top level 256 path @rootfs/../etc\n"
        "ID 305 gen 9 top level 256 path /etc\n"
        "something else\n"
    )
    assert boot_nested.parse_list(text, "@rootfs") == [
        "mnt/storage/homes/ann",
        "mnt/storage/homes/sam",
        "var/lib/machines",
    ]
    assert boot_nested.parse_list("", "@rootfs") == []


def test_a_list_that_fails_is_nothing_said_in_the_log():
    def broken(cmd, **_kw):
        raise subprocess.CalledProcessError(1, cmd)

    assert boot_nested.nested("/top", "@rootfs", broken) == []


def test_folders_are_named_by_whose_they_are():
    assert boot_nested.label(f"{HOMES}/sam") == {"path": f"/{HOMES}/sam", "person": "sam"}
    assert boot_nested.label("var/lib/machines") == {"path": "/var/lib/machines", "person": ""}


# --- making a copy -------------------------------------------------------------------------------------


def test_a_copy_notes_the_private_folders_it_left_out(disk):
    disk.nested["@rootfs"] = [f"{HOMES}/sam"]
    res = be.create_pre_upgrade_snapshot("2.1.4", now=1796169600, grub_script_path=str(disk.grub), **_kw(disk))
    assert res["ok"]
    mark = json.loads((disk.top / res["name"] / be.MARK).read_text(encoding="utf-8"))
    assert mark["nested"] == [f"{HOMES}/sam"]
    listed = be.list_boot_environments(layout=dict(LAYOUT), data_dir=str(disk.data))
    new = next(c for c in listed if c["name"] == res["name"])
    assert new["nested"] == [{"path": f"/{HOMES}/sam", "person": "sam"}]
    old = next(c for c in listed if c["name"] == COPY)
    assert old["nested"] == []  # a copy made before this notes nothing


# --- Make permanent ------------------------------------------------------------------------------------


def _promote(d, name=COPY):
    return be.promote_copy(name, esp=str(d.esp), grub_script_path=str(d.grub), now=1796169600, **_kw(d))


def test_make_permanent_says_which_folders_move_and_which_stay(disk):
    disk.nested["@rootfs"] = [f"{HOMES}/sam", f"{HOMES}/ann"]
    (disk.top / COPY / HOMES / "sam").mkdir(parents=True)  # the copy's empty place
    (disk.top / COPY / HOMES / "ann").mkdir(parents=True)
    (disk.top / COPY / HOMES / "ann" / "old.txt").write_text("x", encoding="utf-8")  # not empty: stays
    res = _promote(disk)
    move, stay = res["folders"]["move"], res["folders"]["stay"]
    assert [f["person"] for f in move] == ["sam"] and move[0]["from"] == "@rootfs"
    assert [(f["person"], f["why"]) for f in stay] == [("ann", "not_empty")]
    script = (disk.top / be.STAGED / be.FINISH_SCRIPT).read_text(encoding="utf-8")
    assert f"SOURCE='{COPY}'" in script and "carry_all" in script


def test_folders_a_rollback_copy_still_holds_come_back_with_it(disk):
    _system(disk.top / ROLLBACK, "6.12.55", ROLLBACK, {"name": ROLLBACK, "made_at": 1764464523, "kind": "rollback"})
    disk.nested[ROLLBACK] = [f"{HOMES}/sam"]
    (disk.top / ROLLBACK / HOMES / "sam").mkdir(parents=True)
    (disk.top / ROLLBACK / HOMES / "sam" / "notes.txt").write_text("mine", encoding="utf-8")
    seen = be.promote_preview(ROLLBACK, **_kw(disk))
    assert [f["person"] for f in seen["folders"]["move"]] == ["sam"] and seen["folders"]["stay"] == []
    res = _promote(disk, ROLLBACK)
    assert [(f["person"], f["from"]) for f in res["folders"]["move"]] == [("sam", ROLLBACK)]


def test_the_running_systems_folder_wins_over_a_copys(disk):
    _system(disk.top / ROLLBACK, "6.12.55", ROLLBACK, {"name": ROLLBACK, "made_at": 1764464523, "kind": "rollback"})
    disk.nested["@rootfs"] = [f"{HOMES}/sam"]
    disk.nested[ROLLBACK] = [f"{HOMES}/sam"]
    res = _promote(disk, ROLLBACK)
    assert [f["from"] for f in res["folders"]["move"]] == ["@rootfs"]
    assert [(f["from"], f["why"]) for f in res["folders"]["stay"]] == [(ROLLBACK, "same_place")]


def test_the_menu_after_make_permanent_lists_every_copy_the_page_lists(disk):
    for i in range(5):
        name = f"@kiboto-pre-packages-2026112{i}-010203"
        _system(disk.top / name, "6.12.4" + str(i), name, {"name": name, "made_at": 1764000000 + i, "kind": "apt"})
    res = _promote(disk)
    menu = (disk.top / be.STAGED / be.GRUB_SCRIPT_IN_COPY).read_text(encoding="utf-8")
    on_disk = [n for n in os.listdir(disk.top) if n.startswith("@kiboto-pre-")]
    assert len(on_disk) == 6  # the chosen copy and five more, and the system that is main now besides
    for n in [res["previous_saved_as"], *on_disk]:
        assert f"--id 'kiboto-be-{n}'" in menu


# --- deleting a copy -----------------------------------------------------------------------------------


def _delete(d, name):
    return be.delete_copy(name, esp=str(d.esp), grub_script_path=str(d.grub), **_kw(d))


def test_a_copy_that_holds_a_private_folder_is_never_deleted(disk):
    _system(disk.top / ROLLBACK, "6.12.55", ROLLBACK, {"name": ROLLBACK, "made_at": 1764464523, "kind": "rollback"})
    disk.nested[ROLLBACK] = [f"{HOMES}/sam", "var/lib/machines"]
    with pytest.raises(SaidError) as e:
        _delete(disk, ROLLBACK)
    assert "private folder of sam, /var/lib/machines" in str(e.value)
    assert e.value.text == {"msg_key": "srv.boot_delete_holds_homes", "params": {"names": "sam, /var/lib/machines"}}
    assert not [c for c in disk.calls if c[1:3] == ["subvolume", "delete"]]  # refused before trying
    assert (disk.top / ROLLBACK).is_dir()
    disk.nested[ROLLBACK] = ["var/lib/machines"]
    with pytest.raises(SaidError) as e:
        _delete(disk, ROLLBACK)
    assert e.value.text["msg_key"] == "srv.boot_delete_holds"


def test_btrfss_own_refusal_is_said_plainly(disk):
    disk.fail.append("ERROR: Could not destroy subvolume/snapshot: Directory not empty")
    with pytest.raises(SaidError) as e:
        _delete(disk, COPY)
    assert e.value.text["msg_key"] == "srv.boot_delete_holds_some" and "Could not destroy" not in str(e.value)
    disk.fail[0] = "ERROR: something else"
    with pytest.raises(SaidError) as e:
        _delete(disk, COPY)
    assert e.value.text["msg_key"] == "srv.boot_delete_failed"


def test_a_copy_that_holds_nothing_is_deleted(disk):
    res = _delete(disk, COPY)
    assert res["deleted"] == COPY and not (disk.top / COPY).exists()


# --- the route ------------------------------------------------------------------------------------------


# OS10-OS-5: the route asks a person's own sign-in and a confirmation; the test calls it as the
# page does once asked (conftest treats the confirmation as given)
def _asked():
    from types import SimpleNamespace

    from backend.auth import AuthenticatedPrincipal

    return {
        "request": SimpleNamespace(headers={}, url=SimpleNamespace(path="/x"), client=None),
        "principal": AuthenticatedPrincipal(user_id="u1", username="admin", role_id="admin"),
    }


def test_the_promote_route_says_which_folders_move(monkeypatch):
    import asyncio

    from backend import door, machine_key
    from backend.api.machine import StartOnceRequest, promote_boot_environment

    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(be, "running_from_copy", lambda: False)
    monkeypatch.setattr(be, "boot_environment_status", lambda **_kw: {"root_fs": "btrfs", "snapshots": []})
    folders = {
        "move": [{"path": f"/{HOMES}/sam", "person": "sam", "from": "@rootfs"}],
        "stay": [{"path": f"/{HOMES}/ann", "person": "ann", "from": "@rootfs", "why": "not_empty"}, "junk"],
    }
    monkeypatch.setattr(door, "via", lambda op, fn, **kw: {"ok": True, "previous_saved_as": "@r", "folders": folders})
    res = asyncio.run(promote_boot_environment(StartOnceRequest(name=COPY), **_asked()))
    assert res["folders"]["move"] == [{"path": f"/{HOMES}/sam", "person": "sam", "why": ""}]
    assert res["folders"]["stay"] == [{"path": f"/{HOMES}/ann", "person": "ann", "why": "not_empty"}]
    monkeypatch.setattr(door, "via", lambda op, fn, **kw: {"ok": True})  # an older root service
    assert asyncio.run(promote_boot_environment(StartOnceRequest(name=COPY), **_asked()))["folders"] == {
        "move": [],
        "stay": [],
    }


# --- the finishing start, run as the copy runs it ----------------------------------------------------
#
# Stand-ins: a subvolume is a folder with a .kbsubvol file in it (it moves with the folder, as a
# subvolume does); `btrfs subvolume list -o` lists those below a folder, `show` says whether one is.


def _bin(tmp_path: Path, fsroot: str) -> Path:
    b = tmp_path / "bin"
    b.mkdir(exist_ok=True)
    top = "$KIBOTO_PROMOTE_ROOT/run/kiboto-promote-top"
    tools = {
        "findmnt": f'case "$*" in *FSROOT*) echo "{fsroot}" ;; *) echo "/dev/vda2[/x]" ;; esac\n',
        "mount": "exit 0\n",
        "umount": "exit 0\n",
        "update-grub": "exit 0\n",
        # the finishing step's writes are put on the disk (sync stands in; it says when it ran)
        "sync": 'echo "sync $*" >> "$KIBOTO_PROMOTE_ROOT/events.log"\n',
        "mv": (
            'x=; while [ $# -gt 2 ]; do case "$1" in --exchange) x=1 ;; esac; shift; done\n'
            'if [ -n "$x" ]; then /bin/mv "$1" "$1.x" && /bin/mv "$2" "$1" && /bin/mv "$1.x" "$2"\n'
            'else /bin/mv "$1" "$2"; fi\n'
        ),
        "btrfs": (
            f'T="{top}"\n'
            'case "$1 $2" in\n'
            '  "subvolume list") find "$4" -mindepth 2 -name .kbsubvol | sort | while read -r m; do\n'
            '      p=${m#"$T/"}; echo "ID 300 gen 1 top level 256 path <FS_TREE>/${p%/.kbsubvol}"; done ;;\n'
            '  "subvolume show") [ -f "$3/.kbsubvol" ] ;;\n'
            "  *) exit 1 ;;\n"
            "esac\n"
        ),
    }
    for name, body in tools.items():
        (b / name).write_text("#!/bin/sh\n" + body, encoding="utf-8")
        (b / name).chmod(0o755)
    return b


def _home(root: Path, rel: str, files: dict[str, str] | None = None) -> None:
    (root / rel).mkdir(parents=True, exist_ok=True)
    (root / rel / ".kbsubvol").write_text("", encoding="utf-8")
    for k, v in (files or {}).items():
        (root / rel / k).write_text(v, encoding="utf-8")


def _finishing(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "root"
    top = root / "run" / "kiboto-promote-top"
    _system(top / "@rootfs", "6.12.60", "@rootfs")  # the system that was main, with the real homes
    _home(top / "@rootfs", f"{HOMES}/sam", {"notes.txt": "mine"})
    _home(top / "@rootfs", f"{HOMES}/ann", {"a.txt": "ann's"})
    _system(top / be.STAGED, "6.12.48", be.STAGED)  # the copy: empty places where the homes are
    (top / be.STAGED / HOMES / "sam").mkdir(parents=True)
    (top / be.STAGED / HOMES / "ann").mkdir(parents=True)
    (top / be.STAGED / HOMES / "ann" / "left.txt").write_text("in the copy", encoding="utf-8")
    _system(top / ROLLBACK, "6.12.55", ROLLBACK)  # a copy that still holds a folder from before
    _home(top / ROLLBACK, f"{HOMES}/joe", {"j.txt": "joe's"})
    _home(top / ROLLBACK, f"{HOMES}/sam", {"old.txt": "older sam"})
    (root / "etc" / "kiboto").mkdir(parents=True)
    (root / "etc" / "fstab").write_text("UUID=abc / btrfs defaults,subvol=@kiboto-staged 0 0\n", encoding="utf-8")
    (root / be.PENDING).write_text("{}", encoding="utf-8")
    return root, top


def _finish(tmp_path: Path, root: Path, fsroot: str, source: str = ROLLBACK):
    script = tmp_path / "finish.sh"
    mark = json.dumps({"name": BACKUP, "made_at": 1764633600, "kind": "rollback", "before": ""})
    script.write_text(be.finish_script(BACKUP, mark, source), encoding="utf-8")
    path = f"{_bin(tmp_path, fsroot)}:{os.environ['PATH']}"
    env = {**os.environ, "PATH": path, "KIBOTO_PROMOTE_ROOT": str(root)}
    return subprocess.run(["sh", str(script)], env=env, capture_output=True, text=True, check=False)


def test_the_finishing_start_moves_the_private_folders_into_the_new_system(tmp_path):
    root, top = _finishing(tmp_path)
    out = _finish(tmp_path, root, "/@kiboto-staged")
    assert out.returncode == 0, out.stdout + out.stderr
    new = top / "@rootfs"
    assert (new / "boot" / "vmlinuz-6.12.48").exists()  # the copy is the main system
    assert (new / HOMES / "sam" / "notes.txt").read_text(encoding="utf-8") == "mine"  # moved, not copied
    assert not (top / BACKUP / HOMES / "sam" / ".kbsubvol").exists()
    # the new system had a file where ann's folder goes: it keeps it, and ann's stays where it was
    assert (new / HOMES / "ann" / "left.txt").exists() and not (new / HOMES / "ann" / "a.txt").exists()
    assert (top / BACKUP / HOMES / "ann" / "a.txt").exists()
    assert "kept /mnt/storage/homes/ann" in out.stdout
    # the chosen copy's own folder the system lacked comes too; its older sam does not replace today's
    assert (new / HOMES / "joe" / "j.txt").exists() and not (top / ROLLBACK / HOMES / "joe").exists()
    assert (top / ROLLBACK / HOMES / "sam" / "old.txt").exists() and not (new / HOMES / "sam" / "old.txt").exists()
    assert not (root / be.PENDING).exists()


def test_a_power_cut_half_way_is_finished_at_the_next_start(tmp_path):
    root, top = _finishing(tmp_path)
    # the exchange and the rename happened, then the power went before any folder moved
    (top / "@rootfs").rename(top / BACKUP)
    (top / be.STAGED).rename(top / "@rootfs")
    (root / "etc" / "fstab").write_text("UUID=abc / btrfs defaults,subvol=@rootfs 0 0\n", encoding="utf-8")
    out = _finish(tmp_path, root, "/@rootfs")
    assert out.returncode == 0, out.stdout + out.stderr
    assert (top / "@rootfs" / HOMES / "sam" / "notes.txt").exists()
    assert json.loads((top / BACKUP / be.MARK).read_text(encoding="utf-8"))["kind"] == "rollback"
    # run again (another power cut after the moves): nothing moves twice, nothing is lost
    (root / be.PENDING).write_text("{}", encoding="utf-8")
    again = _finish(tmp_path, root, "/@rootfs")
    assert again.returncode == 0 and (top / "@rootfs" / HOMES / "sam" / "notes.txt").exists()
    assert "moved" not in again.stdout


def test_a_folder_that_cannot_be_renamed_stays_and_its_place_is_put_back(tmp_path):
    root, top = _finishing(tmp_path)
    b = _bin(tmp_path, "/@kiboto-staged")
    (b / "python3").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (b / "python3").chmod(0o755)
    out = _finish(tmp_path, root, "/@kiboto-staged", source="")
    assert out.returncode == 0, out.stdout + out.stderr
    assert "could not move /mnt/storage/homes/sam" in out.stdout
    assert (top / BACKUP / HOMES / "sam" / "notes.txt").exists()
    assert (top / "@rootfs" / HOMES / "sam").is_dir() and not os.listdir(top / "@rootfs" / HOMES / "sam")


def test_the_finishing_script_refuses_a_source_it_could_not_quote():
    with pytest.raises(ValueError):
        be.finish_script(BACKUP, "{}", "@kiboto-pre-x'; rm -rf /'")
