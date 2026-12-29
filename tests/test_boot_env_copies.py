"""Copies of the system on a btrfs system disk: made beside @rootfs, own fstab, five kept, menu entries."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from backend.services import boot_environments as be

MOUNTS = (
    "/dev/vda2 / btrfs rw,relatime,space_cache=v2,subvolid=256,subvol=/@rootfs 0 0\n"
    "/dev/vda2 /var/lib/docker btrfs rw,relatime,subvolid=257,subvol=/@docker 0 0\n"
    "/dev/vda1 /boot/efi vfat rw 0 0\n"
)
FSTAB = (
    "# /etc/fstab\n"
    "UUID=abcd / btrfs defaults,subvol=@rootfs 0 0\n"
    "UUID=abcd /var/lib/docker btrfs defaults,subvol=@docker 0 0\n"
    "UUID=ef01 /boot/efi vfat umask=0077 0 1\n"
)


def _disk(tmp_path: Path) -> Path:
    """A pretend top level: @rootfs with a kernel and an fstab."""
    top = tmp_path / "top"
    (top / "@rootfs" / "boot").mkdir(parents=True)
    (top / "@rootfs" / "etc").mkdir()
    (top / "@rootfs" / "etc" / "fstab").write_text(FSTAB)
    for v in ("6.12.48+deb13-amd64", "6.12.57+deb13-amd64"):
        (top / "@rootfs" / "boot" / f"vmlinuz-{v}").write_text("k")
        (top / "@rootfs" / "boot" / f"initrd.img-{v}").write_text("i")
    (top / "@rootfs" / "boot" / "vmlinuz-6.13.0-amd64").write_text("k")  # no initrd: never chosen
    return top


def _runner(top: Path, calls: list[list[str]]):
    import shutil as sh

    def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[1:3] == ["subvolume", "snapshot"]:
            sh.copytree(cmd[3], cmd[4], symlinks=True)
        elif cmd[1:3] == ["subvolume", "delete"]:
            sh.rmtree(cmd[3])
        elif cmd[0] == "blkid":
            return subprocess.CompletedProcess(cmd, 0, stdout="abcd\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    return run


def test_the_layout_names_the_running_subvolume():
    info = be.detect_root_layout(mounts_text=MOUNTS, mdstat_text="")
    assert info["root_fs"] == "btrfs" and info["root_subvol"] == "@rootfs"
    assert info["menu_entries"] is True and info["started_from_copy"] is False
    copy = be.detect_root_layout(mounts_text=MOUNTS.replace("/@rootfs", "/@kiboto-pre-x-1"), mdstat_text="")
    assert copy["started_from_copy"] is True
    apart = be.detect_root_layout(mounts_text=MOUNTS + "/dev/vda3 /boot ext4 rw 0 0\n", mdstat_text="")
    assert apart["menu_entries"] is False


def test_a_copy_is_made_beside_the_system_with_its_own_fstab_and_menu_entry(tmp_path):
    top = _disk(tmp_path)
    calls: list[list[str]] = []
    grub = tmp_path / "42_kiboto_boot_envs"
    data = tmp_path / "data"
    data.mkdir()
    layout = be.detect_root_layout(mounts_text=MOUNTS, mdstat_text="")
    res = be.create_pre_upgrade_snapshot(
        "2.1.1 (93e69b8)",
        layout=layout,
        run_fn=_runner(top, calls),
        now=1764471600.0,
        top=str(top),
        grub_script_path=str(grub),
        data_dir=str(data),
    )
    name = "@kiboto-pre-2.1.1-93e69b8-20251130-030000"
    assert res["ok"] is True and res["name"] == name
    assert calls[0] == ["mount", "-o", "subvolid=5", "/dev/vda2", str(top)]
    assert calls[-2] == ["umount", str(top)] and calls[-1] == ["update-grub"]
    fstab = (top / name / "etc" / "fstab").read_text()
    assert f"defaults,subvol={name}" in fstab.split("\n")[1]
    assert "subvol=@docker" in fstab and "/boot/efi" in fstab
    assert json.loads((top / name / be.MARK).read_text())["before"] == "2.1.1 (93e69b8)"
    menu = grub.read_text()
    assert "submenu 'Kiboto: start from before an update'" in menu
    assert f"linux /{name}/boot/vmlinuz-6.12.57+deb13-amd64 root=UUID=abcd ro rootflags=subvol={name}" in menu
    assert f"initrd /{name}/boot/initrd.img-6.12.57+deb13-amd64" in menu
    assert "Before Kiboto 2.1.1 (93e69b8)" in menu
    listed = be.list_boot_environments(layout=layout, data_dir=str(data))
    assert [c["name"] for c in listed] == [name] and listed[0]["kind"] == "kiboto"


def test_the_newest_five_are_kept(tmp_path):
    top = _disk(tmp_path)
    calls: list[list[str]] = []
    layout = be.detect_root_layout(mounts_text=MOUNTS, mdstat_text="")
    for i in range(7):
        be.create_pre_upgrade_snapshot(
            f"2.1.{i}",
            layout=layout,
            run_fn=_runner(top, calls),
            now=1764471600.0 + i * 86400,
            top=str(top),
            grub_script_path=str(tmp_path / "g"),
        )
    left = sorted(p.name for p in top.iterdir() if p.name.startswith("@kiboto-pre-"))
    assert len(left) == 5 and left[0].startswith("@kiboto-pre-2.1.2-")
    assert (top / "@rootfs").is_dir()


def test_apt_keeps_at_most_one_copy_in_twelve_hours(tmp_path):
    top = _disk(tmp_path)
    calls: list[list[str]] = []
    layout = be.detect_root_layout(mounts_text=MOUNTS, mdstat_text="")
    kw = {"layout": layout, "run_fn": _runner(top, calls), "top": str(top), "grub_script_path": str(tmp_path / "g")}
    first = be.create_pre_upgrade_snapshot("packages", kind="apt", now=1000.0, **kw)
    again = be.create_pre_upgrade_snapshot("packages", kind="apt", now=1000.0 + 3600, **kw)
    later = be.create_pre_upgrade_snapshot("packages", kind="apt", now=1000.0 + 13 * 3600, **kw)
    assert first["ok"] and again["reason"] == "recent_copy" and later["ok"]
    assert "Before package updates" in (tmp_path / "g").read_text()


def test_no_copy_of_a_copy_and_none_on_ext4(tmp_path):
    layout = be.detect_root_layout(mounts_text=MOUNTS.replace("/@rootfs", "/@kiboto-pre-x-1"), mdstat_text="")
    res = be.create_pre_upgrade_snapshot("2.1.1", layout=layout, run_fn=lambda c: None, top=str(tmp_path))
    assert res == {"ok": False, "skipped": True, "reason": "started_from_copy"}
    ext4 = be.detect_root_layout(mounts_text="/dev/sda2 / ext4 rw 0 0\n", mdstat_text="")
    assert be.create_pre_upgrade_snapshot("2.1.1", layout=ext4)["skipped"] is True


def test_the_disk_is_unmounted_even_when_the_snapshot_fails(tmp_path):
    calls: list[list[str]] = []

    def run(cmd):
        calls.append(cmd)
        if "snapshot" in cmd:
            raise subprocess.CalledProcessError(1, cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    layout = be.detect_root_layout(mounts_text=MOUNTS, mdstat_text="")
    try:
        be.create_pre_upgrade_snapshot("2.1.1", layout=layout, run_fn=run, top=str(tmp_path / "t"))
    except subprocess.CalledProcessError:
        pass
    assert calls[-1] == ["umount", str(tmp_path / "t")]


def test_the_update_goes_on_when_no_copy_can_be_kept(monkeypatch):
    def broken(*a, **k):
        raise OSError("mount failed")

    monkeypatch.setattr(be, "create_pre_upgrade_snapshot", broken)
    assert be.before_update("2.1.1", "/tmp")["ok"] is False


def test_apt_hook_only_where_copies_can_be_kept(tmp_path):
    hook = tmp_path / "apt.conf.d" / "51kiboto-boot-env"
    hook.parent.mkdir()
    btrfs = be.detect_root_layout(mounts_text=MOUNTS, mdstat_text="")
    assert be.keep_hooks("/opt/kiboto", "/var/lib/kiboto", layout=btrfs, hook=str(hook)) is True
    text = hook.read_text()
    assert "DPkg::Pre-Invoke" in text and "before-apt" in text and "; true" in text
    assert "DATA_DIR=/var/lib/kiboto" in text
    assert be.keep_hooks("/opt/kiboto", "/var/lib/kiboto", layout=btrfs, hook=str(hook)) is False
    ext4 = be.detect_root_layout(mounts_text="/dev/sda2 / ext4 rw 0 0\n", mdstat_text="")
    assert be.keep_hooks("/opt/kiboto", "/var/lib/kiboto", layout=ext4, hook=str(hook)) is True
    assert not hook.exists()


def test_the_status_says_when_this_start_is_from_a_copy(tmp_path):
    mark = tmp_path / "boot-env.json"
    mark.write_text(json.dumps({"before": "2.1.1 (93e69b8)", "made_at": 1764471600.0}))
    layout = be.detect_root_layout(mounts_text=MOUNTS.replace("/@rootfs", "/@kiboto-pre-2.1.1-x"), mdstat_text="")
    assert be.started_from(layout, mark_path=str(mark)) == {
        "name": "@kiboto-pre-2.1.1-x",
        "before": "2.1.1 (93e69b8)",
        "made_at": 1764471600.0,
    }
    assert be.started_from(be.detect_root_layout(mounts_text=MOUNTS, mdstat_text="")) is None


def test_apt_hook_command_line(monkeypatch, capsys):
    monkeypatch.setattr(be, "create_pre_upgrade_snapshot", lambda *a, **k: {"ok": True, "name": "@kiboto-pre-p-1"})
    assert be.main(["x", "before-apt"]) == 0
    assert "@kiboto-pre-p-1" in capsys.readouterr().out
    assert be.main(["x"]) == 2


def test_the_install_image_uses_btrfs_and_gives_docker_its_own_subvolume():
    root = Path(__file__).resolve().parents[1]
    assert "d-i partman/default_filesystem string btrfs" in (root / "packaging/image/preseed.cfg").read_text()
    late = (root / "packaging/image/late.sh").read_text()
    assert "btrfs subvolume create /mnt/kiboto-top/@docker" in late
    assert "/var/lib/docker btrfs defaults,subvol=@docker" in late


def test_the_update_helper_keeps_a_copy_named_for_the_new_version(monkeypatch):
    from backend.services import native_update

    seen = []
    monkeypatch.setattr(be, "before_update", lambda shown, data_dir: seen.append((shown, data_dir)) or {"ok": True})
    native_update._keep_a_copy("/opt/kiboto/releases/2.1.1-93e69b8-20261130040000", "/var/lib/kiboto")
    native_update._keep_a_copy("/opt/kiboto/releases/2.1.0-20261130031906", "/var/lib/kiboto")
    assert seen == [("2.1.1 (93e69b8)", "/var/lib/kiboto"), ("2.1.0", "/var/lib/kiboto")]


def test_the_copy_step_comes_after_the_data_snapshot_and_before_the_switch():
    import inspect

    from backend.services import native_update

    src = inspect.getsource(native_update._switch)  # apply's steps, one update at a time
    assert src.index('"before-update"') < src.index("_keep_a_copy(rel, data_dir)") < src.index("point_at(rel, prefix)")


def test_the_copy_chosen_to_start_once_is_not_pruned_before_that_start():
    """A15: a newer copy pushed out the chosen one, and GRUB started the usual system."""
    copies = [{"name": f"@kiboto-pre-{i}", "kind": "apt" if i != 2 else "kiboto", "made_at": 10 - i} for i in range(6)]
    gone = [c["name"] for c in be.to_prune(copies, keep=3, once="@kiboto-pre-5")]
    assert "@kiboto-pre-5" not in gone and "@kiboto-pre-2" not in gone
    assert gone == ["@kiboto-pre-1", "@kiboto-pre-3", "@kiboto-pre-4"]
    assert [c["name"] for c in be.to_prune(copies, keep=3)] == ["@kiboto-pre-3", "@kiboto-pre-4", "@kiboto-pre-5"]


def test_a_copys_menu_entry_starts_a_kernel_that_has_zfs(tmp_path):
    """A7: a security fix's kernel whose ZFS build failed started from the copy with no pools."""
    copy = tmp_path / "copy"
    boot = copy / "boot"
    boot.mkdir(parents=True)
    for v in ("6.12.57+deb13-amd64", "6.12.63+deb13-amd64"):
        (boot / f"vmlinuz-{v}").write_text("k")
        (boot / f"initrd.img-{v}").write_text("i")
    dkms = copy / "lib" / "modules" / "6.12.57+deb13-amd64" / "updates" / "dkms"
    dkms.mkdir(parents=True)
    (dkms / "zfs.ko.xz").write_text("")
    assert be._kernel(str(boot)) == "6.12.63+deb13-amd64"  # no root given: the newest, as before
    assert be._kernel(str(boot), str(copy)) == "6.12.57+deb13-amd64"  # the newest with ZFS
    extra = copy / "lib" / "modules" / "6.12.63+deb13-amd64" / "extra"
    extra.mkdir(parents=True)
    (extra / "zfs.ko").write_text("")
    assert be._kernel(str(boot), str(copy)) == "6.12.63+deb13-amd64"
    (copy / "etc" / "kiboto").mkdir(parents=True)
    (copy / "etc" / "kiboto" / "kernel-without-zfs").write_text("6.12.63+deb13-amd64\n")
    assert be._kernel(str(boot), str(copy)) == "6.12.57+deb13-amd64"  # the hook said it has none


def test_while_started_from_a_copy_no_settings_copy_or_update_is_made(monkeypatch, client, auth_headers):
    """A8: the copy's old settings replaced today's on every pool; updates made then vanished."""
    from backend import runtime
    from backend.services import pool_copy

    monkeypatch.setattr(be, "running_from_copy", lambda: True)
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(pool_copy, "pools", lambda: (_ for _ in ()).throw(AssertionError("pools were read")))
    assert pool_copy.copy_if_due() == {}
    r = client.post("/api/system/updates/apply", json={"channel": "stable"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.system_from_copy"
    from backend import machine_key

    monkeypatch.setattr(machine_key, "active", lambda: True)
    r = client.post("/api/system/host-set/debian", headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.system_from_copy"


def test_running_from_a_copy_is_asked_once(monkeypatch):
    calls = []
    monkeypatch.setattr(be, "_FROM_COPY", [])
    monkeypatch.setattr(be, "detect_root_layout", lambda: calls.append(1) or {"started_from_copy": True})
    assert be.running_from_copy() is True and be.running_from_copy() is True and calls == [1]
    monkeypatch.setattr(be, "_FROM_COPY", [])
    monkeypatch.setattr(be, "detect_root_layout", lambda: (_ for _ in ()).throw(OSError("no /proc")))
    assert be.running_from_copy() is False


def _six_copies(tmp_path, monkeypatch, chosen):
    top = _disk(tmp_path)
    layout = be.detect_root_layout(mounts_text=MOUNTS, mdstat_text="")
    made = []
    for i in range(6):
        if i == 5:  # what GRUB has as the choice for the next start
            monkeypatch.setattr(be, "once_choice", lambda *_a: chosen(made))
        res = be.create_pre_upgrade_snapshot(
            f"2.1.{i}",
            layout=layout,
            run_fn=_runner(top, []),
            now=1764471600.0 + i * 86400,
            top=str(top),
            grub_script_path=str(tmp_path / "g"),
        )
        made.append(res["name"])
    return made, sorted(p.name for p in top.iterdir() if p.name.startswith("@kiboto-pre-"))


def test_without_a_start_once_choice_the_oldest_copy_goes(tmp_path, monkeypatch):
    note = {"once": {"name": "@kiboto-pre-2.1.0-20251130-030000", "at": 9e9}, "promote": {"name": "x", "at": 9e9}}
    monkeypatch.setattr(be, "_read_status", lambda d: dict(note))  # the page's list decides nothing here
    made, left = _six_copies(tmp_path, monkeypatch, lambda made: "")
    assert made[0] not in left and len(left) == 5


def test_a_start_once_choice_not_used_yet_keeps_its_copy(tmp_path, monkeypatch):
    made, left = _six_copies(tmp_path, monkeypatch, lambda made: made[0])
    assert made[0] in left and made[1] not in left


def test_no_copy_goes_while_the_start_once_choice_can_not_be_read(tmp_path, monkeypatch):
    def broken(made):
        raise subprocess.CalledProcessError(1, "grub-editenv")

    made, left = _six_copies(tmp_path, monkeypatch, broken)
    assert left == sorted(made)
