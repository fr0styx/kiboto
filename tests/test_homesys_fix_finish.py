"""The finishing start of "Make permanent" survives a power cut at any step.

A trial cut the power 0.2 s after the first private folder moved: the note that the finish was
pending was already gone (so it never ran again), the rollback copy's mark was an empty file (the
page listed the copy with no kind, the boot menu as a copy before package updates) and the menu was
the old one. Now each file is written whole and put on the disk before the rename, the note goes
only once the menu is written and on the disk, and every step may run twice."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from backend.services import boot_environments as be

BACKUP = "@kiboto-pre-rollback-20261202-000000"
SOURCE = "@kiboto-pre-2.1.1-20261201-010203"
HOMES = "mnt/storage/homes"
MARK = {"name": BACKUP, "made_at": 1764633600, "kind": "rollback", "before": ""}


def _bin(tmp_path: Path, fsroot: str) -> Path:
    """Stand-ins: a subvolume is a folder with a .kbsubvol file in it; sync and update-grub say when
    they ran and whether the pending note was still there; update-grub fails while grub-fails exists."""
    b = tmp_path / "bin"
    b.mkdir(exist_ok=True)
    top = "$KIBOTO_PROMOTE_ROOT/run/kiboto-promote-top"
    log = '"$KIBOTO_PROMOTE_ROOT/events.log"'
    pending = f'"$KIBOTO_PROMOTE_ROOT/{be.PENDING}"'
    tools = {
        "findmnt": f'case "$*" in *FSROOT*) echo "{fsroot}" ;; *) echo "/dev/vda2[/x]" ;; esac\n',
        "mount": "exit 0\n",
        "umount": "exit 0\n",
        "sync": f'echo "sync $*" >> {log}\n',
        "update-grub": (
            f'[ -f {pending} ] && p=yes || p=no; echo "update-grub pending=$p" >> {log}\n'
            '[ -e "$KIBOTO_PROMOTE_ROOT/grub-fails" ] && exit 1\nexit 0\n'
        ),
        "mv": (
            'x=; while [ $# -gt 2 ]; do case "$1" in --exchange) x=1 ;; esac; shift; done\n'
            f'echo "mv $1 $2" >> {log}\n'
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


def _system(root: Path, kernel: str, subvol: str) -> None:
    (root / "boot").mkdir(parents=True)
    (root / "boot" / f"vmlinuz-{kernel}").write_bytes(b"k")
    (root / "etc" / "kiboto").mkdir(parents=True)
    (root / "etc" / "fstab").write_text(f"UUID=abc / btrfs defaults,subvol={subvol} 0 0\n", encoding="utf-8")


def _home(root: Path, rel: str, files: dict[str, str]) -> None:
    (root / rel).mkdir(parents=True, exist_ok=True)
    (root / rel / ".kbsubvol").write_text("", encoding="utf-8")
    for k, v in files.items():
        (root / rel / k).write_text(v, encoding="utf-8")


def _machine(tmp_path: Path) -> tuple[Path, Path]:
    """The start after "Make permanent": running from the staged copy, sam's folder in the old system."""
    root = tmp_path / "root"
    top = root / "run" / "kiboto-promote-top"
    _system(top / "@rootfs", "6.12.60", "@rootfs")
    _home(top / "@rootfs", f"{HOMES}/sam", {"notes.txt": "mine"})
    _home(top / "@rootfs", f"{HOMES}/ann", {"a.txt": "ann's"})
    _system(top / be.STAGED, "6.12.48", be.STAGED)
    (top / be.STAGED / HOMES / "sam").mkdir(parents=True)
    (top / be.STAGED / HOMES / "ann").mkdir(parents=True)
    (root / "etc" / "kiboto").mkdir(parents=True)
    (root / "etc" / "fstab").write_text("UUID=abc / btrfs defaults,subvol=@kiboto-staged 0 0\n", encoding="utf-8")
    (root / be.PENDING).write_text("{}", encoding="utf-8")
    (root / be.FINISH_WANTS).parent.mkdir(parents=True)
    (root / be.FINISH_WANTS).write_text("", encoding="utf-8")
    return root, top


def _finish(tmp_path: Path, root: Path, fsroot: str) -> subprocess.CompletedProcess[str]:
    script = tmp_path / "finish.sh"
    script.write_text(be.finish_script(BACKUP, json.dumps(MARK), SOURCE), encoding="utf-8")
    path = f"{_bin(tmp_path, fsroot)}:{os.environ['PATH']}"
    env = {**os.environ, "PATH": path, "KIBOTO_PROMOTE_ROOT": str(root)}
    return subprocess.run(["sh", str(script)], env=env, capture_output=True, text=True, check=False)


def _events(root: Path) -> list[str]:
    log = root / "events.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_the_note_goes_only_after_the_mark_and_the_menu_are_on_the_disk(tmp_path):
    root, top = _machine(tmp_path)
    out = _finish(tmp_path, root, "/@kiboto-staged")
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads((top / BACKUP / be.MARK).read_text(encoding="utf-8")) == MARK
    assert not (root / be.PENDING).exists() and not (root / be.FINISH_WANTS).exists()
    ev = _events(root)
    mark = str(top / BACKUP / be.MARK)
    # the mark is written to a file of its own, put on the disk, then renamed into place
    synced = ev.index(f"sync {mark}.kbpromote")
    renamed = ev.index(f"mv {mark}.kbpromote {mark}")
    grub = ev.index("update-grub pending=yes")  # the menu is made while the note still says "not done"
    assert synced < renamed < grub
    # the menu is on the disk before the note goes, and the note's removal is put on the disk too
    assert ev[grub + 1].startswith("sync -f ") and ev[-1].startswith("sync -f ")
    assert not (top / BACKUP / f"{be.MARK}.kbpromote").exists()
    # the new fstab too: written whole, put on the disk, renamed over the old one
    fstab = str(root / "etc" / "fstab")
    assert ev.index(f"sync {fstab}.kbpromote") < ev.index(f"mv {fstab}.kbpromote {fstab}")


def test_a_failed_menu_update_leaves_the_finish_for_the_next_start(tmp_path):
    root, top = _machine(tmp_path)
    (root / "grub-fails").write_text("", encoding="utf-8")
    out = _finish(tmp_path, root, "/@kiboto-staged")
    assert out.returncode == 1 and "tried again at the next start" in out.stdout
    assert (root / be.PENDING).exists() and (root / be.FINISH_WANTS).exists()
    assert (top / "@rootfs" / HOMES / "sam" / "notes.txt").exists()  # moved once, and stays moved
    (root / "grub-fails").unlink()
    again = _finish(tmp_path, root, "/@rootfs")  # the next start is the new @rootfs
    assert again.returncode == 0, again.stdout + again.stderr
    assert "moved" not in again.stdout  # nothing moves twice
    assert (top / "@rootfs" / HOMES / "sam" / "notes.txt").read_text(encoding="utf-8") == "mine"
    assert (top / BACKUP / "boot" / "vmlinuz-6.12.60").exists() and not (top / be.STAGED).exists()
    assert not (root / be.PENDING).exists()


def test_the_trials_cut_after_the_first_folder_moved_is_finished_at_the_next_start(tmp_path):
    """As the trial left it, but with the note kept (it now goes last): exchanged, the old system
    renamed, sam's folder moved, ann's not yet, the mark an empty file, the menu not made."""
    root, top = _machine(tmp_path)
    (top / "@rootfs").rename(top / BACKUP)
    (top / be.STAGED).rename(top / "@rootfs")
    (top / "@rootfs" / HOMES / "sam").rmdir()
    (top / BACKUP / HOMES / "sam").rename(top / "@rootfs" / HOMES / "sam")
    (root / "etc" / "fstab").write_text("UUID=abc / btrfs defaults,subvol=@rootfs 0 0\n", encoding="utf-8")
    (top / BACKUP / be.MARK).write_text("", encoding="utf-8")
    out = _finish(tmp_path, root, "/@rootfs")
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout.count("moved") == 1 and f"moved /{HOMES}/ann" in out.stdout
    assert (top / "@rootfs" / HOMES / "sam" / "notes.txt").exists()
    assert (top / "@rootfs" / HOMES / "ann" / "a.txt").exists()
    assert json.loads((top / BACKUP / be.MARK).read_text(encoding="utf-8"))["kind"] == "rollback"
    assert "update-grub pending=yes" in _events(root) and not (root / be.PENDING).exists()


def test_a_cut_after_everything_but_the_note_runs_harmlessly_again(tmp_path):
    root, top = _machine(tmp_path)
    assert _finish(tmp_path, root, "/@kiboto-staged").returncode == 0
    (root / be.PENDING).write_text("{}", encoding="utf-8")  # its removal never reached the disk
    again = _finish(tmp_path, root, "/@rootfs")
    assert again.returncode == 0 and "moved" not in again.stdout
    assert json.loads((top / BACKUP / be.MARK).read_text(encoding="utf-8")) == MARK
    assert sorted(p.name for p in top.iterdir()) == sorted(["@rootfs", BACKUP])


def test_nothing_left_to_do_takes_the_note_and_the_unit_away(tmp_path):
    root, top = _machine(tmp_path)
    (top / be.STAGED).rename(top / "elsewhere")  # neither the staged copy nor the rollback copy
    out = _finish(tmp_path, root, "/@rootfs")
    assert out.returncode == 0
    assert not (root / be.PENDING).exists() and not (root / be.FINISH_WANTS).exists()


# --- a copy whose mark says nothing ---------------------------------------------------------------


def test_a_copy_with_an_empty_or_unreadable_mark_is_of_a_kind_not_known(tmp_path):
    top = tmp_path / "top"
    for name, mark in (
        ("@kiboto-pre-rollback-20261202-000000", ""),
        ("@kiboto-pre-x-20261201-000000", "{not json"),
        ("@kiboto-pre-y-20261130-000000", "[1, 2]"),
        ("@kiboto-pre-packages-20261129-000000", json.dumps({"made_at": 5, "kind": "apt", "before": "packages"})),
    ):
        (top / name / "etc" / "kiboto").mkdir(parents=True)
        (top / name / be.MARK).write_text(mark, encoding="utf-8")
    (top / "@kiboto-pre-z-20261128-000000").mkdir()  # no mark at all
    kinds = {c["name"]: c["kind"] for c in be._copies(str(top))}
    assert kinds.pop("@kiboto-pre-packages-20261129-000000") == "apt"
    assert set(kinds.values()) == {be.UNKNOWN_KIND}
    unknown = {"name": "x", "made_at": 0, "kind": be.UNKNOWN_KIND, "before": ""}
    assert be._label(unknown) == "A copy of the system, of a kind not known (date not known)"
    assert be._label({**unknown, "kind": "apt"}).startswith("Before package updates")
    assert be._label({**unknown, "kind": "kiboto"}).startswith("Before a Kiboto update")
    assert be._label({**unknown, "kind": "kiboto", "before": "2.1.3"}).startswith("Before Kiboto 2.1.3")


def test_a_copy_of_a_date_not_known_is_never_pruned_and_lists_first(tmp_path):
    """A 0-byte mark was dated by its folder's time (the system's own, which a snapshot keeps): it
    sorted as the oldest copy and was the first one pruned."""
    top = tmp_path / "top"
    empty = "@kiboto-pre-packages-20261206-000000"
    (top / empty / be.MARK).parent.mkdir(parents=True)
    (top / empty / be.MARK).write_bytes(b"")
    os.utime(top / empty, (1.0, 1.0))  # the folder's time is the system's, long ago
    for i in range(be.MAX_BOOT_ENVS + 2):
        name = f"@kiboto-pre-packages-2026120{i}-120000"
        (top / name / be.MARK).parent.mkdir(parents=True)
        mark = {"made_at": 1_764_000_000 + i * 3600, "kind": "apt", "before": "packages"}
        (top / name / be.MARK).write_text(json.dumps(mark), encoding="utf-8")
    copies = be._copies(str(top))
    assert copies[0]["name"] == empty and copies[0]["made_at"] == 0
    gone = {c["name"] for c in be.to_prune(copies)}
    assert empty not in gone
    assert len(gone) == 2  # the two oldest dated copies; the undated one does not count among the kept
    assert be._newest_dated(copies) is copies[1]


def test_a_date_that_says_nothing_is_a_date_not_known():
    for value in (None, "", "soon", -5, float("nan"), float("inf"), [1]):
        assert be._when_made(value) == 0.0
    assert be._when_made("12.5") == 12.5


def test_root_writes_each_file_onto_the_disk_before_renaming_it(tmp_path, monkeypatch):
    synced: list[object] = []
    real = os.fsync
    monkeypatch.setattr(be.os, "fsync", lambda fd: (synced.append(fd), real(fd))[1])
    target = tmp_path / "boot-env.json"
    be._write(str(target), '{"kind": "rollback"}')
    assert target.read_text(encoding="utf-8") == '{"kind": "rollback"}'
    assert len(synced) == 2  # the file, then its folder
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".part")]
