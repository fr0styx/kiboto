"""Copies of the system to start from: boot environments on a btrfs system disk.

Kiboto's install image formats the system disk as btrfs, with the system in the subvolume
@rootfs (Debian's layout) and Docker's data in @docker beside it. Before each Kiboto update and
before Debian's packages change, root keeps a copy: a writable snapshot of the running system,
named @kiboto-pre-<what>-<when>, on the same disk, next to @rootfs. The newest five are kept.
GRUB lists each one under "Kiboto: start from before an update"; starting from one runs the
system, the Kiboto version and its settings as they were then. Docker's data (@docker) is the
same in every copy. The next ordinary start is the current system again.

Root does the work (the update helper, apt's hook); the web process only reads the list that root
writes to DATA_DIR/boot-environments.json and what the running system's mounts say. A ZFS system
disk keeps its snapshots (kiboto-pre-*) but gets no menu entries. ext4 has neither.
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from typing import Any

from backend.config import HOST_PROC, logger
from backend.errors import SaidError

BOOT_ENV_PREFIX = "kiboto-pre-"
_COPY_NAME = re.compile(r"^@" + re.escape(BOOT_ENV_PREFIX) + r"[A-Za-z0-9._+-]{1,80}$")
MAX_BOOT_ENVS = 5
APT_GAP_S = 12 * 3600  # apt's hook keeps at most one copy in this time
TOP = "/run/kiboto-boot-envs"  # the btrfs top level, mounted only while root works on it
TOP_LOCK = "/run/kiboto-boot-envs.lock"
GRUB_DEFAULT_FILE = "/etc/default/grub"


def _kernel_cmdline(default_grub: str | None = None) -> str:
    default_grub = default_grub or GRUB_DEFAULT_FILE
    """Reads GRUB_CMDLINE_LINUX_DEFAULT (falling back to 'quiet') so boot env entries preserve IOMMU/console flags."""
    try:
        with open(default_grub, encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if s.startswith("GRUB_CMDLINE_LINUX_DEFAULT="):
                    val = s.split("=", 1)[1].strip().strip('"').strip("'")
                    cleaned = " ".join(val.split())
                    if cleaned and not any(c in cleaned for c in ("\n", "\r", ";", "`", "$")):
                        return cleaned
    except OSError:
        logger.debug("boot_environments: could not read %s", default_grub, exc_info=True)
    return "quiet"


def _acquire_top_lock(lock_path: str = TOP_LOCK):
    import contextlib
    import fcntl

    @contextlib.contextmanager
    def _cm():
        parent = os.path.dirname(lock_path) or "/run"
        if not os.path.isdir(parent) or not os.access(parent, os.W_OK):
            yield
            return
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            with contextlib.suppress(OSError):
                fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    return _cm()


GRUB_SCRIPT = "/etc/grub.d/42_kiboto_boot_envs"
APT_HOOK = "/etc/apt/apt.conf.d/51kiboto-boot-env"
MARK = "etc/kiboto/boot-env.json"  # inside each copy: what it is, for the copy once started
STATUS_NAME = "boot-environments.json"
OFFLINE_CACHE_DIR = "/var/cache/kiboto/offline"
# "Start from this copy once" (A4): GRUB can't write its environment on btrfs (grub-reboot sticks
# forever there), but it can on the FAT EFI partition: the choice lives in a file of its own there,
# and GRUB clears it before it starts the copy, so the start after that is the usual system again
ESP = "/boot/efi"
ONCE_ENV = "EFI/kiboto/grubenv"
ONCE_VAR = "kiboto_once"
ONCE_MARK = "# kiboto: start once"
_SAFE_TAG_RE = re.compile(r"^[a-zA-Z0-9._-]{1,48}$")
Run = Callable[[list[str]], subprocess.CompletedProcess[str]]


def _read_first(*paths: str) -> str:
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                return f.read()
        except OSError:
            continue
    return ""


def _read_proc_mounts() -> str:
    return _read_first(os.path.join(HOST_PROC, "mounts"), "/proc/mounts")


def _read_mdstat() -> str:
    return _read_first(os.path.join(HOST_PROC, "mdstat"), "/proc/mdstat")


def _subvol(opts: str) -> str:
    for opt in opts.split(","):
        if opt.startswith("subvol="):
            return opt.split("=", 1)[1].lstrip("/")
    return ""


_FROM_COPY: list[bool] = []


def running_from_copy() -> bool:
    """Whether this start is from a copy of the system kept before an update (it stays so until the
    next restart, so it is asked once)."""
    if not _FROM_COPY:
        try:
            _FROM_COPY.append(bool(detect_root_layout().get("started_from_copy")))
        except (OSError, ValueError, RuntimeError):
            _FROM_COPY.append(False)
    return _FROM_COPY[0]


FROM_COPY_SAID = (
    "This start is from a copy of the system from before an update: restart into the current system first.",
    "system_from_copy",
)


def detect_root_layout(
    *,
    mounts_text: str | None = None,
    mdstat_text: str | None = None,
) -> dict[str, Any]:
    """The system disk as the mounts show it: file system, its subvolume, mirror and encryption."""
    raw = _read_proc_mounts() if mounts_text is None else mounts_text
    root_source = ""
    root_fs = "unknown"
    root_opts = ""
    boot_apart = False
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        if parts[1] == "/" and root_fs in ("unknown", "rootfs"):
            root_source, root_fs, root_opts = parts[0], parts[2], parts[3]
        elif parts[1] == "/boot":
            boot_apart = True  # kernels outside the system's subvolume: no menu entries

    md = _read_mdstat() if mdstat_text is None else mdstat_text
    encrypted_root = root_source.startswith("/dev/mapper/") or "crypt" in root_source.lower()
    mirrored = (
        root_source.startswith("/dev/md")
        or ("raid1" in md.lower() and (root_source.startswith("/dev/md") or encrypted_root))
        or "raid1" in root_opts.lower()
    )
    subvol = _subvol(root_opts) if root_fs == "btrfs" else ""
    return {
        "root_fs": root_fs,
        "root_source": root_source,
        "root_subvol": subvol,
        "mirrored": mirrored,
        "encrypted_root": encrypted_root,
        "supports_boot_envs": root_fs in ("zfs", "btrfs"),
        "menu_entries": root_fs == "btrfs" and not boot_apart,
        "started_from_copy": subvol.startswith("@" + BOOT_ENV_PREFIX),
    }


def _default_run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    from backend import machine_key

    rc, out, err = machine_key.run(cmd, timeout=300)
    if rc != 0:
        raise subprocess.CalledProcessError(rc, cmd, output=out, stderr=err)
    return subprocess.CompletedProcess(cmd, rc, stdout=out, stderr=err)


def _clean_tag(text: str) -> str:
    tag = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(text or "update").strip()).strip("-") or "update"
    return tag if _SAFE_TAG_RE.fullmatch(tag) else tag[:48]


def _stamp(now: float | None) -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime(time.time() if now is None else now))


# --- ZFS system disk: snapshots only ---------------------------------------------------------------


def _zfs_list(dataset: str, runner: Run) -> list[dict[str, str]]:
    zfs_bin = shutil.which("zfs") or "/usr/sbin/zfs"
    out: list[dict[str, str]] = []
    try:
        res = runner([zfs_bin, "list", "-H", "-t", "snapshot", "-o", "name,creation", "-S", "creation", dataset])
    except (OSError, subprocess.SubprocessError):
        logger.debug("boot_environments: zfs list failed", exc_info=True)
        return out
    for line in (res.stdout or "").splitlines():
        parts = line.split("\t", 1)
        full = parts[0].strip()
        name = full.split("@", 1)[1] if "@" in full else full
        if name.startswith(BOOT_ENV_PREFIX):
            out.append(
                {"name": name, "target": full, "created": parts[1].strip() if len(parts) > 1 else "", "fs": "zfs"}
            )
    return out


def _zfs_snapshot(dataset: str, name: str, runner: Run) -> dict[str, Any]:
    zfs_bin = shutil.which("zfs") or "/usr/sbin/zfs"
    target = f"{dataset}@{name}"
    runner([zfs_bin, "snapshot", target])
    pruned = []
    for old in _zfs_list(dataset, runner)[MAX_BOOT_ENVS:]:
        runner([zfs_bin, "destroy", old["target"]])
        pruned.append(old["name"])
    return {"ok": True, "name": name, "target": target, "fs": "zfs", "pruned": pruned}


# --- btrfs system disk: writable copies beside @rootfs, with menu entries -------------------------


def _copies(top: str) -> list[dict[str, Any]]:
    """The copies on the disk mounted at `top`, newest first, each with what its mark says."""
    out = []
    try:
        names = [n for n in os.listdir(top) if n.startswith("@" + BOOT_ENV_PREFIX)]
    except OSError:
        return out
    for name in names:
        try:
            with open(os.path.join(top, name, MARK), encoding="utf-8") as f:
                mark = json.load(f)
        except (OSError, ValueError):
            mark = {}
        made = float(mark.get("made_at") or 0) or os.path.getmtime(os.path.join(top, name))
        out.append(
            {
                "name": name,
                "made_at": made,
                "before": str(mark.get("before") or ""),
                "kind": str(mark.get("kind") or ""),
            }
        )
    return sorted(out, key=lambda c: c["made_at"], reverse=True)


def to_prune(copies: list[dict[str, Any]], keep: int = MAX_BOOT_ENVS, once: str = "") -> list[dict[str, Any]]:
    """The copies that go (newest first in, as _copies gives them): all but `keep`, where the newest
    copy made before a Kiboto update always stays (A4). Debian's daily security fixes make a copy
    every 12 hours, and after a few days they had pushed it out: the one copy most wanted when an
    update goes wrong. The copy chosen to start once (`once`) stays too, until that start (A15)."""
    newest_kiboto = next((c for c in copies if c.get("kind") == "kiboto"), None)
    chosen = next((c for c in copies if once and c.get("name") == once), None)
    kept = [c for c in (newest_kiboto, chosen) if c is not None]
    for c in copies:
        if len(kept) >= keep:
            break
        if c not in kept:
            kept.append(c)
    return [c for c in copies if c not in kept]


def _has_zfs(root: str, version: str) -> bool:
    mods = os.path.join(root, "lib", "modules", version)
    return any(glob.glob(os.path.join(mods, sub, "zfs.ko*")) for sub in ("updates/dkms", "extra"))


def _kernel(boot: str, root: str = "") -> str:
    """The newest kernel version in a copy's /boot that has its initrd beside it ("" when none).
    Where ZFS is built for some kernel of the copy (`root`), only such a kernel, and never the one
    the kernel hook noted as without ZFS: a copy started "from before an update" came up with no
    pools on a kernel whose ZFS build had failed (A7). The hook's rule, kiboto-kernel-zfs.sh."""
    try:
        names = os.listdir(boot)
    except OSError:
        return ""
    found = [n[len("vmlinuz-") :] for n in names if n.startswith("vmlinuz-") and f"initrd.img-{n[8:]}" in names]

    def key(v: str) -> list[Any]:
        return [int(p) if p.isdigit() else p for p in re.split(r"[.-]", v)]

    if root:
        without = _read_first(os.path.join(root, "etc", "kiboto", "kernel-without-zfs")).strip()
        with_zfs = [v for v in found if v != without and _has_zfs(root, v)]
        if with_zfs:
            found = with_zfs
    return sorted(found, key=key)[-1] if found else ""


def _label(copy: dict[str, Any]) -> str:
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(copy["made_at"]))
    if copy["kind"] == "kiboto" and copy["before"]:
        return f"Before Kiboto {copy['before']} ({when})"
    return f"Before package updates ({when})"


def once_block(esp_uuid: str) -> str:
    """GRUB reads the one-time choice from the EFI partition, makes it the default and clears it
    before starting it (save_env works on FAT)."""
    env = f"($kbesp)/{ONCE_ENV}"
    return (
        f"{ONCE_MARK}\n"
        "insmod fat\n"
        f"if search --no-floppy --fs-uuid --set=kbesp {esp_uuid}; then\n"
        f"  if [ -f {env} ]; then\n"
        f"    load_env -f {env} {ONCE_VAR}\n"
        f'    if [ -n "${{{ONCE_VAR}}}" ]; then\n'
        f'      set default="kiboto-boot-envs>${{{ONCE_VAR}}}"\n'
        f"      set {ONCE_VAR}=\n"
        f"      save_env -f {env} {ONCE_VAR}\n"
        "    fi\n"
        "  fi\n"
        "fi\n"
    )


def grub_script(
    top: str,
    uuid: str,
    copies: list[dict[str, Any]],
    esp_uuid: str = "",
    cmdline: str | None = None,
) -> str:
    """The /etc/grub.d script that lists the copies (a fixed menu, written again with every change)."""
    kargs = _kernel_cmdline() if cmdline is None else cmdline
    entries = []
    for c in copies:
        kver = _kernel(os.path.join(top, c["name"], "boot"), os.path.join(top, c["name"]))
        if not kver:
            continue
        sub = c["name"]
        entries.append(
            f"  menuentry '{_label(c)}' --id 'kiboto-be-{sub}' {{\n"
            "    insmod part_gpt\n    insmod part_msdos\n    insmod btrfs\n"
            f"    search --no-floppy --fs-uuid --set=root {uuid}\n"
            f"    linux /{sub}/boot/vmlinuz-{kver} root=UUID={uuid} ro rootflags=subvol={sub} {kargs}\n"
            f"    initrd /{sub}/boot/initrd.img-{kver}\n  }}\n"
        )
    body = ""
    if entries:
        body = "submenu 'Kiboto: start from before an update' --id kiboto-boot-envs {\n" + "".join(entries) + "}\n"
        if esp_uuid and re.fullmatch(r"[0-9A-Fa-f-]{4,36}", esp_uuid):
            body += once_block(esp_uuid)
    return (
        "#!/bin/sh\n# Written by Kiboto: the copies of the system kept before updates.\ncat <<'EOF'\n" + body + "EOF\n"
    )


def _fstab_for(text: str, root_subvol: str, name: str) -> str:
    """The copy's fstab: its own subvolume at /, everything else (Docker's @docker, /boot/efi) as is."""
    out = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 4 and not line.lstrip().startswith("#") and fields[1] == "/":
            opts = [o for o in fields[3].split(",") if not o.startswith(("subvol=", "subvolid="))]
            fields[3] = ",".join([*opts, f"subvol={name}"])
            line = "\t".join(fields)
        out.append(line)
    return "\n".join(out) + "\n"


def _write(path: str, text: str, mode: int = 0o644) -> None:
    """Root writes the file whole, never through a link: the list of copies is in the web user's
    data folder, where a fixed "<file>.part" could have been a link to /etc/default/grub or
    /etc/shadow, opened and chmodded by root. A new file of a random name is made in the folder
    (O_EXCL), and the rename puts it in place of a link rather than through it. In a folder of
    someone else's (the web user's), the file is theirs, as it was."""
    import tempfile

    folder = os.path.dirname(path) or "."
    fd, part = tempfile.mkstemp(dir=folder, prefix=f".{os.path.basename(path)}.", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            os.fchmod(f.fileno(), mode)
            owner = os.stat(folder, follow_symlinks=False)
            if os.geteuid() == 0 and owner.st_uid != 0:
                os.fchown(f.fileno(), owner.st_uid, owner.st_gid)
        os.replace(part, path)
    finally:
        if os.path.lexists(part):
            os.remove(part)


def _btrfs_copy(
    layout: dict[str, Any],
    kind: str,
    before: str,
    runner: Run,
    now: float | None,
    top: str,
    grub_script_path: str,
    data_dir: str = "",
) -> dict[str, Any]:
    root_subvol = layout.get("root_subvol") or ""
    if not root_subvol:
        return {"ok": False, "skipped": True, "reason": "no_subvolume"}
    if layout.get("started_from_copy"):
        return {"ok": False, "skipped": True, "reason": "started_from_copy"}
    btrfs = shutil.which("btrfs") or "/usr/bin/btrfs"
    name = f"@{BOOT_ENV_PREFIX}{_clean_tag(before or kind)}-{_stamp(now)}"
    with _acquire_top_lock():
        os.makedirs(top, mode=0o700, exist_ok=True)
        runner(["mount", "-o", "subvolid=5", str(layout["root_source"]), top])
        try:
            made = time.time() if now is None else now
            if kind == "apt":
                newest = next(iter(_copies(top)), None)
                if newest and made - newest["made_at"] < APT_GAP_S:
                    return {"ok": False, "skipped": True, "reason": "recent_copy", "name": newest["name"]}
            runner([btrfs, "subvolume", "snapshot", os.path.join(top, root_subvol), os.path.join(top, name)])
            copy = os.path.join(top, name)
            fstab = os.path.join(copy, "etc", "fstab")
            _write(fstab, _fstab_for(_read_first(fstab), root_subvol, name))
            os.makedirs(os.path.join(copy, "etc", "kiboto"), exist_ok=True)
            _write(
                os.path.join(copy, MARK), json.dumps({"name": name, "made_at": made, "kind": kind, "before": before})
            )
            pruned = []
            # the copy chosen to start once is kept until that start; a choice noted before this start
            # was used then (or GRUB cleared it) and keeps nothing any longer
            once = noted_once(data_dir)
            for old in to_prune(_copies(top), once=once):
                runner([btrfs, "subvolume", "delete", os.path.join(top, old["name"])])
                pruned.append(old["name"])
            kept = _copies(top)
            if layout.get("menu_entries"):
                uuid = (runner(["blkid", "-s", "UUID", "-o", "value", str(layout["root_source"])]).stdout or "").strip()
                _write(grub_script_path, grub_script(top, uuid, kept, esp_uuid(runner)), 0o755)
            return {"ok": True, "name": name, "fs": "btrfs", "pruned": pruned, "kept": kept}
        finally:
            runner(["umount", top])


def promote_copy(
    name: str,
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    top: str = TOP,
    grub_script_path: str = GRUB_SCRIPT,
    data_dir: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """Permanently promotes a btrfs boot environment copy to become the primary @rootfs subvolume."""
    if not _COPY_NAME.fullmatch(str(name or "")):
        raise ValueError("Invalid boot environment copy name.")
    info = detect_root_layout() if layout is None else layout
    if info.get("root_fs") != "btrfs":
        raise ValueError("Permanent boot environment promotion requires a btrfs system disk.")
    if not info.get("menu_entries"):
        raise ValueError("Permanent boot environment promotion is unavailable when /boot is on a separate partition.")
    runner = run_fn or _default_run
    btrfs = shutil.which("btrfs") or "/usr/bin/btrfs"
    target_root = str(info.get("root_subvol") or "@rootfs")
    backup_name = f"@{BOOT_ENV_PREFIX}rollback-{_stamp(now)}"
    with _acquire_top_lock():
        os.makedirs(top, mode=0o700, exist_ok=True)
        runner(["mount", "-o", "subvolid=5", str(info["root_source"]), top])
        try:
            src_copy = os.path.join(top, name)
            if not os.path.isdir(src_copy):
                raise ValueError(f"Boot environment {name} was not found.")
            cur_root = os.path.join(top, target_root)
            staged_root = os.path.join(top, f"{target_root}.new")
            if os.path.exists(staged_root):
                runner([btrfs, "subvolume", "delete", staged_root])
            snap_res = runner([btrfs, "subvolume", "snapshot", src_copy, staged_root])
            if snap_res.returncode != 0 or not os.path.isdir(staged_root):
                why = (snap_res.stderr or snap_res.stdout or "snapshot failed").strip()[:200]
                raise RuntimeError(f"Could not prepare promoted boot environment: {why}")
            mark_file = os.path.join(staged_root, MARK)
            if os.path.exists(mark_file):
                os.remove(mark_file)
            fstab_path = os.path.join(staged_root, "etc", "fstab")
            if os.path.exists(fstab_path):
                with open(fstab_path, encoding="utf-8") as f:
                    _write(fstab_path, _fstab_for(f.read(), name, target_root))
            backup_path = os.path.join(top, backup_name)
            moved_old = False
            try:
                if os.path.isdir(cur_root):
                    os.rename(cur_root, backup_path)
                    moved_old = True
                os.rename(staged_root, cur_root)
            except OSError:
                if moved_old and not os.path.exists(cur_root) and os.path.exists(backup_path):
                    os.rename(backup_path, cur_root)
                raise
            if moved_old:
                os.makedirs(os.path.join(backup_path, "etc", "kiboto"), exist_ok=True)
                _write(
                    os.path.join(backup_path, MARK),
                    json.dumps(
                        {
                            "name": backup_name,
                            "made_at": time.time() if now is None else now,
                            "kind": "rollback",
                            "before": target_root,
                        }
                    ),
                )
                bk_fstab = os.path.join(backup_path, "etc", "fstab")
                if os.path.exists(bk_fstab):
                    with open(bk_fstab, encoding="utf-8") as f:
                        _write(bk_fstab, _fstab_for(f.read(), target_root, backup_name))
            kept = _copies(top)
            uuid = (runner(["blkid", "-s", "UUID", "-o", "value", str(info["root_source"])]).stdout or "").strip()
            _write(grub_script_path, grub_script(top, uuid, kept, esp_uuid(runner)), 0o755)
            try:
                runner(["update-grub"])
            except (OSError, subprocess.SubprocessError):
                logger.warning("[Boot envs] update-grub failed after promoting %s", name, exc_info=True)
            cancel_once(run_fn=runner, data_dir=data_dir)
            save_list(data_dir, kept, once={})
            return {"ok": True, "promoted": name, "previous_saved_as": backup_name, "kept": kept}
        finally:
            runner(["umount", top])


def create_pre_upgrade_snapshot(
    target_version: str,
    *,
    kind: str = "kiboto",
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    now: float | None = None,
    top: str = TOP,
    grub_script_path: str = GRUB_SCRIPT,
    data_dir: str = "",
) -> dict[str, Any]:
    """Keeps a copy of the system before an update (root only). Never raises for an unsupported disk."""
    info = detect_root_layout() if layout is None else layout
    runner = run_fn or _default_run
    fs = info.get("root_fs")
    if fs == "zfs":
        dataset = str(info.get("root_source") or "")
        if not dataset:
            return {"ok": False, "skipped": True, "reason": "unknown_zfs_root"}
        return _zfs_snapshot(dataset, f"{BOOT_ENV_PREFIX}{_clean_tag(target_version)}-{_stamp(now)}", runner)
    if fs != "btrfs":
        return {"ok": False, "skipped": True, "reason": f"unsupported_root_fs:{fs}"}
    res = _btrfs_copy(info, kind, target_version, runner, now, top, grub_script_path, data_dir=data_dir)
    if res.get("ok"):
        if info.get("menu_entries"):
            try:
                runner(["update-grub"])
            except (OSError, subprocess.SubprocessError):
                logger.warning("[Boot envs] update-grub failed; the menu lists the copies at its next run")
        if data_dir:
            save_list(data_dir, res["kept"])
    return res


def esp_uuid(runner: Run, esp: str = ESP) -> str:
    """The EFI partition's id, "" when there is none mounted (a machine started the old way)."""
    try:
        return (runner(["findmnt", "-no", "UUID", "-M", esp]).stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _editenv(runner: Run, env: str, *args: str) -> subprocess.CompletedProcess[str]:
    editenv = shutil.which("grub-editenv") or "/usr/bin/grub-editenv"
    return runner([editenv, env, *args])


def once_choice(runner: Run | None = None, esp: str = ESP) -> str:
    """The copy chosen for the next start only ("" when none)."""
    env = os.path.join(esp, ONCE_ENV)
    if not os.path.isfile(env):
        return ""
    out = _editenv(runner or _default_run, env, "list").stdout or ""
    m = re.search(rf"^{ONCE_VAR}=kiboto-be-(@{re.escape(BOOT_ENV_PREFIX)}[A-Za-z0-9._-]+)$", out, re.M)
    return m.group(1) if m else ""


def start_once(
    name: str,
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    esp: str = ESP,
    top: str = TOP,
    grub_script_path: str = GRUB_SCRIPT,
    data_dir: str = "",
) -> dict[str, Any]:
    """Root: the next start runs `name`, a copy kept before an update; the one after it the usual
    system. Nothing restarts here: the person restarts when they are ready."""
    info = detect_root_layout() if layout is None else layout
    runner = run_fn or _default_run
    if info.get("root_fs") != "btrfs" or not info.get("menu_entries"):
        raise SaidError("This system disk keeps no copies the start menu can start.", "boot_once_no_menu")
    if info.get("started_from_copy"):
        raise SaidError(
            "This start is from a copy already. Restart to return to the current system first.", "boot_once_in_copy"
        )
    # the copy is looked for on the disk itself: the list in the web user's data folder is only
    # what the page shows, and anyone running as that user could have put a name of theirs in it
    if not _COPY_NAME.fullmatch(name or ""):
        raise SaidError("There is no such copy.", "boot_once_unknown")
    uuid = esp_uuid(runner, esp)
    if not uuid:
        raise SaidError("This machine has no EFI partition to keep the choice on.", "boot_once_no_esp")
    root = str(info["root_source"])
    os.makedirs(top, mode=0o700, exist_ok=True)
    runner(["mount", "-o", "subvolid=5", root, top])
    menu_written = False
    try:
        copies = _copies(top)
        if name not in [c["name"] for c in copies]:
            raise SaidError("There is no such copy.", "boot_once_unknown")
        if ONCE_MARK not in _read_first(grub_script_path):  # a menu written before this existed
            disk = (runner(["blkid", "-s", "UUID", "-o", "value", root]).stdout or "").strip()
            _write(grub_script_path, grub_script(top, disk, copies, uuid), 0o755)
            menu_written = True
    finally:
        runner(["umount", top])
    if menu_written:
        runner(["update-grub"])
    env = os.path.join(esp, ONCE_ENV)
    if not os.path.isfile(env):
        os.makedirs(os.path.dirname(env), exist_ok=True)
        _editenv(runner, env, "create")
    res = _editenv(runner, env, "set", f"{ONCE_VAR}=kiboto-be-{name}")
    if res.returncode != 0:
        why = (res.stderr or res.stdout or "").strip()[:200]
        raise SaidError(f"The choice could not be saved: {why}", "boot_once_not_saved", why=why)
    save_list(data_dir, copies, once={"name": name, "at": time.time()})
    return {"ok": True, "once": name}


def cancel_once(run_fn: Run | None = None, esp: str = ESP, data_dir: str = "") -> dict[str, Any]:
    """Root: the next start is the usual system after all."""
    env = os.path.join(esp, ONCE_ENV)
    if os.path.isfile(env):
        _editenv(run_fn or _default_run, env, "unset", ONCE_VAR)
    status = _read_status(data_dir)
    if status.get("once"):
        status.pop("once")
        _write(_status_file(data_dir), json.dumps(status, indent=1))
    return {"ok": True, "once": ""}


def _status_file(data_dir: str) -> str:
    if not data_dir:
        from backend.config import DATA_DIR as data_dir
    return os.path.join(data_dir, STATUS_NAME)


def _read_status(data_dir: str) -> dict[str, Any]:
    """The list as the web user's folder has it. Root reads it (the apt hook, the root service):
    a FIFO or a link to /dev/zero in its place stalled every apt run, so it is read safely."""
    from backend.fsutil import read_small_file

    raw = read_small_file(_status_file(data_dir))
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def save_list(data_dir: str, kept: list[dict[str, Any]], once: dict[str, Any] | None = None) -> None:
    """The list the web process shows (it cannot open the disk's top level, nor the EFI partition
    where the one-time choice is: that is noted here too)."""
    rows = [{"name": c["name"], "made_at": c["made_at"], "before": c["before"], "kind": c["kind"]} for c in kept]
    data: dict[str, Any] = {"copies": rows}
    keep_once = _read_status(data_dir).get("once") if once is None else once
    if keep_once:
        data["once"] = keep_once
    try:
        _write(_status_file(data_dir), json.dumps(data, indent=1))
    except OSError:
        logger.warning("[Boot envs] the list of copies could not be written", exc_info=True)


def _booted_at(stat_path: str = "") -> float:
    """When this machine started. HOST_PROC is the container's view of the host and is not there on
    Kiboto OS itself, where /proc is the machine's own (seen on the test machine: 0 made every note
    look unused)."""
    for path in (stat_path,) if stat_path else (os.path.join(HOST_PROC, "stat"), "/proc/stat"):
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    if line.startswith("btime "):
                        return float(line.split()[1])
        except (OSError, ValueError, IndexError):
            continue
    return 0.0


def noted_once(data_dir: str = "", booted_at: float | None = None) -> str:
    """The web side's view of the one-time choice: noted by root, and not yet used (GRUB clears the
    real one at the next start; a note older than this start was used then)."""
    once = _read_status(data_dir).get("once")
    if not isinstance(once, dict) or not once.get("name"):
        return ""
    boot = _booted_at() if booted_at is None else booted_at
    return str(once["name"]) if float(once.get("at") or 0) > boot else ""


def before_update(target_version: str, data_dir: str) -> dict[str, Any]:
    """The update helper's step, after Kiboto stopped: a failure is logged and the update goes on."""
    try:
        res = create_pre_upgrade_snapshot(target_version, kind="kiboto", data_dir=data_dir)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        logger.warning("[Boot envs] no copy of the system was kept before this update: %s", e)
        return {"ok": False, "error": str(e)}
    if res.get("ok"):
        logger.info("[Boot envs] kept %s before the update", res.get("name"))
    return res


def apt_hook_text(prefix: str, data_dir: str) -> str:
    py = os.path.join(prefix, "current", "venv", "bin", "python")
    cur = os.path.join(prefix, "current")
    cmd = (
        f"if [ -x {py} ]; then cd {cur} && DATA_DIR={data_dir} {py} -m backend.services.boot_environments "
        f"before-apt >/dev/null 2>&1; fi; true"
    )
    return (
        "// Written by Kiboto: a copy of the system to start from is kept before packages change\n"
        "// (btrfs system disk; at most one in 12 hours, the newest five are kept).\n"
        f'DPkg::Pre-Invoke {{ "{cmd}"; }};\n'
    )


def keep_hooks(prefix: str, data_dir: str, layout: dict[str, Any] | None = None, hook: str = APT_HOOK) -> bool:
    """At every start of the root service: apt's hook where copies can be kept, none elsewhere."""
    info = detect_root_layout() if layout is None else layout
    want = info.get("root_fs") == "btrfs" and bool(info.get("root_subvol")) and os.path.isdir(os.path.dirname(hook))
    if not want:
        if os.path.lexists(hook):
            os.remove(hook)
            return True
        return False
    text = apt_hook_text(prefix, data_dir)
    if _read_first(hook) == text:
        return False
    _write(hook, text)
    return True


def list_boot_environments(
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    data_dir: str = "",
) -> list[dict[str, Any]]:
    """The copies, newest first: ZFS snapshots read directly, btrfs copies from root's list."""
    info = detect_root_layout() if layout is None else layout
    if info.get("root_fs") == "zfs":
        dataset = str(info.get("root_source") or "")
        return _zfs_list(dataset, run_fn or _default_run) if dataset else []
    if info.get("root_fs") != "btrfs":
        return []
    if not data_dir:
        from backend.config import DATA_DIR as data_dir
    try:
        with open(os.path.join(data_dir, STATUS_NAME), encoding="utf-8") as f:
            rows = (json.load(f) or {}).get("copies") or []
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for r in rows:
        if isinstance(r, dict) and str(r.get("name") or "").startswith("@" + BOOT_ENV_PREFIX):
            made = float(r.get("made_at") or 0)
            out.append(
                {
                    "name": str(r["name"]),
                    "fs": "btrfs",
                    "kind": str(r.get("kind") or ""),
                    "before": str(r.get("before") or ""),
                    "made_at": made,
                    "created": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(made)) if made else "",
                }
            )
    return out


def started_from(layout: dict[str, Any], mark_path: str = "/" + MARK) -> dict[str, Any] | None:
    """When the machine runs from a copy: which one (its mark), else None."""
    if not layout.get("started_from_copy"):
        return None
    try:
        with open(mark_path, encoding="utf-8") as f:
            mark = json.load(f)
    except (OSError, ValueError):
        mark = {}
    return {
        "name": layout.get("root_subvol") or "",
        "before": str(mark.get("before") or ""),
        "made_at": mark.get("made_at") or 0,
    }


def boot_environment_status(
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    offline_cache_dir: str = OFFLINE_CACHE_DIR,
    data_dir: str = "",
) -> dict[str, Any]:
    """What the dialog shows: the system disk, the copies kept, and whether this start is from one."""
    info = detect_root_layout() if layout is None else layout
    snaps = (
        list_boot_environments(layout=info, run_fn=run_fn, data_dir=data_dir) if info.get("supports_boot_envs") else []
    )
    return {
        **info,
        "max_boot_envs": MAX_BOOT_ENVS,
        "snapshots": snaps,
        "started_from": started_from(info),
        "start_once": noted_once(data_dir) if info.get("menu_entries") else "",
        "offline_cache_present": os.path.isdir(offline_cache_dir),
    }


def main(argv: list[str]) -> int:
    """apt's hook: `python -m backend.services.boot_environments before-apt` (root, DATA_DIR set)."""
    if len(argv) >= 2 and argv[1] == "before-apt":
        from backend.config import DATA_DIR

        try:
            res = create_pre_upgrade_snapshot("packages", kind="apt", data_dir=DATA_DIR)
        except (OSError, subprocess.SubprocessError, ValueError) as e:
            logger.warning("[Boot envs] no copy of the system was kept before the package change: %s", e)
            return 0
        print(res.get("name") or res.get("reason") or "")
        return 0
    print("usage: python -m backend.services.boot_environments before-apt")
    return 2


if __name__ == "__main__":
    import sys

    raise SystemExit(main(sys.argv))
