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

import calendar
import contextlib
import glob
import json
import math
import os
import re
import shutil
import stat
import subprocess
import time
from collections.abc import Callable
from typing import Any

from backend.config import HOST_PROC, logger
from backend.errors import SaidError
from backend.fsutil import read_small_file
from backend.services import boot_carry, boot_look, boot_nested, boot_pictures, release_floor

BOOT_ENV_PREFIX = "kiboto-pre-"
_COPY_NAME = re.compile(r"^@" + re.escape(BOOT_ENV_PREFIX) + r"[A-Za-z0-9._+-]{1,80}$")
MAX_BOOT_ENVS = 5
APT_GAP_S = 12 * 3600  # apt's hook keeps at most one copy in this time
COPY_ROOM_BYTES = 2 * 10**9  # below this free on the system disk no new copy is kept: it holds on to what changes
TOP = "/run/kiboto-boot-envs"  # the btrfs top level, mounted only while root works on it
TOP_LOCK = "/run/kiboto-boot-envs.lock"
GRUB_DEFAULT_FILE = "/etc/default/grub"
BOOT_ID = "/proc/sys/kernel/random/boot_id"


def _kernel_cmdline(default_grub: str | None = None) -> str:
    """The usual start's own words for the kernel (falling back to "quiet"), so a copy starts like the
    main system: GRUB_CMDLINE_LINUX_DEFAULT from /etc/default/grub, then from the files in grub.d,
    where the splash and the console's colours are (91-kiboto-look.cfg). Each may add to the one before."""
    default_grub = default_grub or GRUB_DEFAULT_FILE
    words = ""
    for path in [default_grub, *sorted(glob.glob(glob.escape(default_grub) + ".d/*.cfg"))]:
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except (OSError, UnicodeDecodeError):
            logger.debug("boot_environments: could not read %s", path, exc_info=True)
            continue
        for line in lines:
            s = line.strip()
            if not s.startswith("GRUB_CMDLINE_LINUX_DEFAULT="):
                continue
            val = re.sub(
                r"\$(GRUB_CMDLINE_LINUX_DEFAULT\b|\{GRUB_CMDLINE_LINUX_DEFAULT\})",
                lambda _: words,  # noqa: B023  used at once
                s.split("=", 1)[1].strip().strip('"').strip("'"),
            )
            cleaned = " ".join(val.split())
            if cleaned and not any(c in cleaned for c in (";", "`", "$")):
                words = cleaned
    return words or "quiet"


def with_iommu_flags(kargs: str) -> str:
    """The IOMMU flags Kiboto's own GRUB file adds (VMs, ADR 0013): a copy started from the menu
    keeps passthrough working like the main system."""
    from backend.services import vm_pci

    words = kargs.split()
    return " ".join([*words, *(f for f in vm_pci.written_flags() if f not in words)])


def _acquire_top_lock(lock_path: str | None = None):
    """The top level's lock (one mount of it at a time). Not re-entrant: flock on a second open of
    the same file waits for the first, so code holding it never calls code that takes it."""
    import contextlib
    import fcntl

    path = TOP_LOCK if lock_path is None else lock_path  # read when called: tests point it elsewhere

    @contextlib.contextmanager
    def _cm():
        parent = os.path.dirname(path) or "/run"
        if not os.path.isdir(parent) or not os.access(parent, os.W_OK):
            yield
            return
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            with contextlib.suppress(OSError):
                fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    return _cm()


GRUB_SCRIPT = boot_pictures.MENU_SCRIPT
MENU_TITLE = "Kiboto: start from before an update"  # the submenu that lists the copies
NEWEST_ID = "kiboto-newest-copy"  # the newest copy's second entry, on the menu's first page
GRUB_SCRIPT_IN_COPY = "etc/grub.d/42_kiboto_boot_envs"  # the same file inside a copy
APT_HOOK = "/etc/apt/apt.conf.d/51kiboto-boot-env"
MAIN_SINCE = "/etc/kiboto/main-since"  # in a copy that became the main system: when (seconds)
MARK = "etc/kiboto/boot-env.json"  # inside each copy: what it is, for the copy once started
STATUS_NAME = "boot-environments.json"
OFFLINE_CACHE_DIR = "/var/cache/kiboto/offline"
# "Start from this copy once" (A4): GRUB can't write its environment on btrfs (grub-reboot sticks
# forever there), but it can on the FAT EFI partition: the choice lives in a file of its own there,
# and GRUB clears it before it starts the copy, so the start after that is the usual system again
ESP = "/boot/efi"
ONCE_ENV = "EFI/kiboto/grubenv"
ONCE_VAR = "kiboto_once"
TRIAL_ENV = "EFI/kiboto/trial.env"
TRIAL_STATE_VAR = "kiboto_trial_state"
TRIAL_FALLBACK_VAR = "kiboto_trial_fallback"
TRIAL_MARK = "# kiboto: boot trial"
_BLOCK, _BLOCK_BYTES = b"# GRUB Environment Block\n", 1024  # what such a file begins with, and its size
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


APT_TAG = "packages"  # apt's hook names its copies kiboto-pre-packages-<time>
_ZFS_STAMP = re.compile(r"-(\d{8}-\d{6})$")


def _zfs_copies(dataset: str, runner: Run) -> list[dict[str, Any]]:
    """The system's ZFS snapshots as _copies gives btrfs copies (newest first, with made_at and
    kind), so the same retention keeps them: the time and the kind are in the name."""
    out = []
    for snap in _zfs_list(dataset, runner):
        m = _ZFS_STAMP.search(snap["name"])
        try:
            made = float(calendar.timegm(time.strptime(m.group(1), "%Y%m%d-%H%M%S"))) if m else 0.0
        except ValueError:
            made = 0.0
        kind = "apt" if snap["name"].startswith(f"{BOOT_ENV_PREFIX}{APT_TAG}-") else "kiboto"
        out.append({**snap, "made_at": made, "kind": kind})
    return _newest_first(out)


def _zfs_snapshot(
    dataset: str, name: str, runner: Run, kind: str = "kiboto", now: float | None = None
) -> dict[str, Any]:
    """A snapshot of the ZFS system dataset, kept as btrfs copies are (to_prune): the newest one made
    before a Kiboto update always stays, and apt's hook makes at most one in APT_GAP_S. Daily
    security fixes pushed the copy from before an update out within a few days."""
    zfs_bin = shutil.which("zfs") or "/usr/sbin/zfs"
    made = time.time() if now is None else now
    if kind == "apt":
        newest = _newest_dated(_zfs_copies(dataset, runner))
        if newest and made - newest["made_at"] < APT_GAP_S:
            return {"ok": False, "skipped": True, "reason": "recent_copy", "name": newest["name"]}
    target = f"{dataset}@{name}"
    runner([zfs_bin, "snapshot", target])
    pruned = []
    for old in to_prune(_zfs_copies(dataset, runner)):
        runner([zfs_bin, "destroy", old["target"]])
        pruned.append(old["name"])
    return {"ok": True, "name": name, "target": target, "fs": "zfs", "pruned": pruned}


def _settle(top: str, runner: Run) -> None:
    """After a copy was deleted: waits until btrfs gave its room back, which it does in the background
    and which counts as free only once written down. On a full disk the boot menu's file needs that
    room. At most a minute, and never a reason to fail: the copy is gone either way."""
    btrfs = shutil.which("btrfs") or "/usr/bin/btrfs"
    for cmd in (["timeout", "60", btrfs, "subvolume", "sync", top], [btrfs, "filesystem", "sync", top]):
        try:
            runner(cmd)
        except (OSError, subprocess.SubprocessError) as e:
            logger.info("[Boot envs] the freed room is counted later: %s", e)


PACKAGE_FOLDERS = ("var/cache/apt/archives", "var/cache/apt/archives/partial")


def _leave_out_packages(copy: str) -> int:
    """The update packages Debian downloaded leave a copy just made (only that one): apt's hook makes
    the copy after the download, so it held on to every package, and clearing them out of the running
    system freed nothing until the copy went. apt downloads one again if it is ever needed there. No
    link inside the copy is followed: it would lead into the running system."""
    from backend.services.dir_fds import open_dir_nofollow

    gone = 0
    for place in PACKAGE_FOLDERS:
        try:
            folder = open_dir_nofollow(copy, place)
        except OSError:
            continue
        try:
            for name in os.listdir(folder):
                if name.endswith(".deb") and stat.S_ISREG(os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode):
                    os.unlink(name, dir_fd=folder)
                    gone += 1
        except OSError as e:  # the copy is whole either way
            logger.info("[Boot envs] update packages stay in the copy: %s", e)
        finally:
            os.close(folder)
    return gone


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
            mark = None
        if not isinstance(mark, dict):
            mark = {}
        # no date in the mark is a date not known (0): never the folder's time, which is the system's own
        # (a snapshot keeps it) and listed the copy as the oldest, the first to be pruned
        made = _when_made(mark.get("made_at"))
        out.append(
            {
                "name": name,
                "made_at": made,
                "before": str(mark.get("before") or ""),
                # an empty or unreadable mark (a power cut while it was written) says nothing: the copy
                # is listed as of a kind not known, never as a copy before package updates
                "kind": str(mark.get("kind") or "") or UNKNOWN_KIND,
                # the private folders (subvolumes) the copy left out: a snapshot never takes them along
                "nested": [str(p) for p in mark.get("nested") or [] if isinstance(p, str)][:50],
            }
        )
    return _newest_first(out)


def _when_made(value: Any) -> float:
    """A mark's made_at as seconds, 0 when it says nothing usable."""
    try:
        made = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return made if made > 0 and math.isfinite(made) else 0.0


def _newest_first(copies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Newest first, a copy of a date not known before all (it may be the newest: it is never guessed)."""
    return sorted(copies, key=lambda c: c.get("made_at") or float("inf"), reverse=True)


def _newest_dated(copies: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The newest copy whose date is known (apt's hook waits APT_GAP_S after it)."""
    return next((c for c in copies if c.get("made_at")), None)


ROW_KEYS = ("name", "made_at", "before", "kind")
UNKNOWN_KIND = "unknown"


def _row(c: dict[str, Any]) -> dict[str, Any]:
    """A copy as the list in the web user's folder keeps it."""
    row: dict[str, Any] = {k: c.get(k, "") for k in ROW_KEYS}
    if c.get("nested"):
        row["nested"] = list(c["nested"])
    if c.get("holds"):
        row["holds"] = [dict(h) for h in c["holds"]]
    return row


def _copies_seen(top: str, runner: Run) -> list[dict[str, Any]]:
    """The copies with the folders each still holds (a system that was main before "Make permanent"
    carried them): the page offers to bring them back, and they are why such a copy is not deleted."""
    here = set(boot_nested.nested(top, "@rootfs", runner))
    return [{**c, "holds": boot_nested.holds(top, c["name"], here, runner)} for c in _copies(top)]


def to_prune(
    copies: list[dict[str, Any]], keep: int = MAX_BOOT_ENVS, once: str = "", trial: str = ""
) -> list[dict[str, Any]]:
    """The copies that go (newest first in, as _copies gives them): all but `keep`, where the newest
    copy made before a Kiboto update always stays (A4). Debian's daily security fixes make a copy
    every 12 hours, and after a few days they had pushed it out: the one copy most wanted when an
    update goes wrong. The copy chosen to start once (`once`) and any active boot-trial fallback
    (`trial`) stay too, until that start (A15). The
    system that was main before "Make permanent" (a rollback copy) stays until the owner deletes it,
    and does not count among the `keep` (OSIMAGE-2: it was pruned two days later). Nor does a copy
    of a date not known (its mark empty or unreadable): only the owner deletes it, never a prune."""
    others = [c for c in copies if c.get("kind") != "rollback" and c.get("made_at")]
    newest_kiboto = next((c for c in others if c.get("kind") == "kiboto"), None)
    chosen = next((c for c in others if once and c.get("name") == once), None)
    fallback = next((c for c in others if trial and c.get("name") == trial), None)
    kept: list[dict[str, Any]] = []
    for c in (newest_kiboto, chosen, fallback):
        if c is not None and c not in kept:
            kept.append(c)
    for c in others:
        if len(kept) >= keep:
            break
        if c not in kept:
            kept.append(c)
    return [c for c in others if c not in kept]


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
    made = copy.get("made_at") or 0
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(made)) if made else "date not known"
    if copy["kind"] == "kiboto" and copy["before"]:
        return f"Before Kiboto {copy['before']} ({when})"
    if copy["kind"] == "rollback":
        return f"Before a copy was made the main system ({when})"
    if copy["kind"] == "apt":
        return f"Before package updates ({when})"
    if copy["kind"] == "kiboto":
        return f"Before a Kiboto update ({when})"
    return f"A copy of the system, of a kind not known ({when})"


def once_block(esp_uuid: str) -> str:
    """GRUB reads the one-time choice and automatic boot-trial watchdog state from the FAT32 EFI
    partition (save_env works on FAT, not btrfs). A manual one-time choice (`kiboto_once`) always
    takes priority; otherwise an armed boot trial flips pending -> booting on the first start and
    automatically rolls back to its pre-update copy if the new kernel reboots before confirming."""
    env = f"($kbesp)/{ONCE_ENV}"
    trial = f"($kbesp)/{TRIAL_ENV}"
    return (
        f"{ONCE_MARK}\n"
        f"{TRIAL_MARK}\n"
        "insmod fat\n"
        f"if search --no-floppy --fs-uuid --set=kbesp {esp_uuid}; then\n"
        "  set kiboto_override=0\n"
        f"  if [ -f {env} ]; then\n"
        f"    load_env -f {env} {ONCE_VAR}\n"
        f'    if [ -n "${{{ONCE_VAR}}}" ]; then\n'
        f'      set default="${{kiboto_more}}kiboto-boot-envs>${{{ONCE_VAR}}}"\n'
        f"      set {ONCE_VAR}=\n"
        f"      save_env -f {env} {ONCE_VAR}\n"
        "      set kiboto_override=1\n"
        "    fi\n"
        "  fi\n"
        '  if [ "${kiboto_override}" = "0" ]; then\n'
        f"    if [ -f {trial} ]; then\n"
        f"      load_env -f {trial} {TRIAL_STATE_VAR} {TRIAL_FALLBACK_VAR}\n"
        f'      if [ -n "${{{TRIAL_FALLBACK_VAR}}}" ]; then\n'
        f'        if [ "${{{TRIAL_STATE_VAR}}}" = "pending" ]; then\n'
        f"          set {TRIAL_STATE_VAR}=booting\n"
        f"          save_env -f {trial} {TRIAL_STATE_VAR}\n"
        f'        elif [ "${{{TRIAL_STATE_VAR}}}" = "booting" ]; then\n'
        f'          set default="${{kiboto_more}}kiboto-boot-envs>${{{TRIAL_FALLBACK_VAR}}}"\n'
        f"          set {TRIAL_STATE_VAR}=rolled_back\n"
        f"          save_env -f {trial} {TRIAL_STATE_VAR}\n"
        f'        elif [ "${{{TRIAL_STATE_VAR}}}" = "rolled_back" ]; then\n'
        f'          set default="${{kiboto_more}}kiboto-boot-envs>${{{TRIAL_FALLBACK_VAR}}}"\n'
        "        fi\n"
        "      fi\n"
        "    fi\n"
        "  fi\n"
        "fi\n"
    )


def _main_since() -> float:
    """When a copy became the system that is main now ("Make permanent"); 0 when none did."""
    return _when_made(_read_first(MAIN_SINCE).strip())


def _newest_before_update(copies: list[dict[str, Any]], since: float = 0.0) -> dict[str, Any] | None:
    """The copy the boot menu's first page offers: the newest one from before an update, its date known.
    None when a copy became the main system after that one was made: it may be newer than the system
    that runs now, and was not made before this system's last update. All of them stay under "More"."""
    newest = next((c for c in copies if c.get("kver") and c["kind"] in ("kiboto", "apt") and c.get("made_at")), None)
    since = max([since, *(c["made_at"] for c in copies if c["kind"] == "rollback" and c.get("made_at"))])
    return newest if newest and newest["made_at"] > since else None


def grub_script(
    top: str,
    uuid: str,
    copies: list[dict[str, Any]],
    esp_uuid: str = "",
    cmdline: str | None = None,
    staged: dict[str, Any] | None = None,
) -> str:
    """The /etc/grub.d script that lists the copies (a fixed menu, written again with every change).
    A copy may name its kernel ("kver": the system made a copy only at the next start); `staged` is
    the copy that becomes the main system at the next start (its entry is chosen for that start).
    With Kiboto's boot menu the copies are under "More" and the newest one also on the first page:
    packaging/brand/grub/more asks this script for those two parts (KIBOTO_MENU) and says in grub.cfg
    that they are listed. Without it (an older copy's own menu) the script lists the copies itself."""
    kargs = with_iommu_flags(_kernel_cmdline()) if cmdline is None else cmdline

    def entry(title: str, options: str, sub: str, kver: str) -> str:
        return (
            f"  menuentry '{title}' {options} {{\n"
            "    insmod part_gpt\n    insmod part_msdos\n    insmod btrfs\n"
            f"    search --no-floppy --fs-uuid --set=root {uuid}\n"
            f"    linux /{sub}/boot/vmlinuz-{kver} root=UUID={uuid} ro rootflags=subvol={sub} {kargs}\n"
            f"    initrd /{sub}/boot/initrd.img-{kver}\n  }}\n"
        )

    entries = []
    if staged and staged.get("kver"):
        entries.append(
            entry("Make the chosen copy the main system", f"--id '{PROMOTE_ID}'", STAGED, str(staged["kver"]))
        )
    startable = []
    for c in copies:
        root = os.path.join(top, c["name"])
        kver = str(c.get("kver") or "") or _kernel(os.path.join(root, "boot"), root)
        if not kver:
            continue
        startable.append({**c, "kver": kver})
        entries.append(entry(_label(c), f"--id 'kiboto-be-{c['name']}'", c["name"], kver))
    if not entries:
        return "#!/bin/sh\n# Written by Kiboto: the copies of the system kept before updates (none now).\n"
    first = ""
    newest = _newest_before_update(startable, _main_since())
    if newest:
        has, version = release_floor.kiboto_in_copy(os.path.join(top, newest["name"]))
        said = boot_pictures.copy_words(newest["made_at"], release_floor.shown(version) if has and version else "")
        picture = boot_pictures.copy_picture(newest["name"])
        classes = f"--class {picture} --class {boot_pictures.COPY}"
        first = f"{boot_pictures.note(picture, said)}\n" + entry(
            boot_pictures.plain(said), f"{classes} --id '{NEWEST_ID}'", newest["name"], str(newest["kver"])
        )
    once = once_block(esp_uuid) if esp_uuid and re.fullmatch(r"[0-9A-Fa-f-]{4,36}", esp_uuid) else ""
    body = "".join(entries)
    return (
        "#!/bin/sh\n# Written by Kiboto: the copies of the system kept before updates.\n"
        "case ${KIBOTO_MENU:-} in\n"
        f"newest)\n  cat <<'EOF'\n{first}EOF\n  exit ;;\n"
        "esac\n"
        # listed already, in the grub.cfg being written
        'if [ -n "${KIBOTO_MENU:-}" ] || ! grep -q \'^# kiboto: copies listed\' "${KIBOTO_CFG:-/proc/$$/fd/1}" 2>/dev/null; then\n'
        f"  cat <<'EOF'\nsubmenu '{MENU_TITLE}' --id kiboto-boot-envs {{\n{body}}}\nEOF\n"
        "fi\n"
        '[ -z "${KIBOTO_MENU:-}" ] || exit 0\n'
        f"cat <<'EOF'\n{once}EOF\n"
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
            f.flush()
            os.fsync(f.fileno())  # on the disk before the rename: a power cut never leaves it empty
        os.replace(part, path)
        _sync_folder(folder)
    finally:
        if os.path.lexists(part):
            os.remove(part)


def free_bytes(place: str) -> int:
    """Free space on the file system `place` is on (OSError when it can't be read). One place to
    read it, so the tests never depend on the free space of the machine that runs them."""
    return int(shutil.disk_usage(place).free)


def _sync_folder(folder: str) -> None:
    """The folder's own entry (a rename into it) on the disk too."""
    try:
        fd = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return
    try:
        with contextlib.suppress(OSError):  # a filesystem that cannot sync a folder: the rename is still whole
            os.fsync(fd)
    finally:
        os.close(fd)


def _btrfs_copy(
    layout: dict[str, Any],
    kind: str,
    before: str,
    runner: Run,
    now: float | None,
    top: str,
    grub_script_path: str,
    esp: str = ESP,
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
                newest = _newest_dated(_copies(top))
                if newest and made - newest["made_at"] < APT_GAP_S:
                    return {"ok": False, "skipped": True, "reason": "recent_copy", "name": newest["name"]}
            if free_bytes(top) < COPY_ROOM_BYTES:
                logger.warning("[Boot envs] no copy of the system was kept: the system disk is almost full")
                return {"ok": False, "skipped": True, "reason": "low_space"}
            runner([btrfs, "subvolume", "snapshot", os.path.join(top, root_subvol), os.path.join(top, name)])
            left_out = boot_nested.nested(top, root_subvol, runner)
            copy = os.path.join(top, name)
            fstab = os.path.join(copy, "etc", "fstab")
            _write(fstab, _fstab_for(_read_first(fstab), root_subvol, name))
            os.makedirs(os.path.join(copy, "etc", "kiboto"), exist_ok=True)
            mark = {"name": name, "made_at": made, "kind": kind, "before": before, "nested": left_out}
            _write(os.path.join(copy, MARK), json.dumps(mark))
            _leave_out_packages(copy)
            pruned = []
            # the copy chosen to start once is kept until that start (GRUB clears the choice then). When
            # the choice can't be read none goes this time: the next copy made takes them
            try:
                trial_copy = _active_trial_copy(runner, esp)
                extra = to_prune(_copies(top), once=once_choice(runner, esp), trial=trial_copy)
            except (OSError, subprocess.SubprocessError) as e:
                logger.warning(
                    "[Boot envs] no older copy is deleted: the choice for the next start is not known: %s", e
                )
                extra = []
            for old in extra:
                runner([btrfs, "subvolume", "delete", os.path.join(top, old["name"])])
                pruned.append(old["name"])
            kept = _copies_seen(top, runner)
            if layout.get("menu_entries"):
                uuid = (runner(["blkid", "-s", "UUID", "-o", "value", str(layout["root_source"])]).stdout or "").strip()
                _write(grub_script_path, grub_script(top, uuid, kept, esp_uuid(runner, esp)), 0o755)
            return {"ok": True, "name": name, "fs": "btrfs", "pruned": pruned, "kept": kept}
        finally:
            runner(["umount", top])


# --- Making a copy the main system ("Make permanent") ---------------------------------------------
#
# The running system can't be swapped while it runs: renaming @rootfs under it and running
# update-grub there builds the menu from the renamed subvolume (the old system starts again, now
# counted as a copy), and a power cut between two renames leaves no @rootfs at all. So the swap is
# done by the copy itself, at the start after "Make permanent":
#   1. root (here) snapshots the copy to @kiboto-staged, gives it GRUB's modules from the current
#      system (they must match the GRUB core already installed), its fstab for that start, the menu it
#      will need afterwards and a one-time unit; the current system's menu gets an entry that starts
#      @kiboto-staged, chosen for the next start only (the same EFI-variable choice as "start once").
#   2. that start runs kiboto-promote-finish before Kiboto and Docker: fstab to @rootfs, then one
#      atomic exchange of @rootfs and @kiboto-staged (renameat2 RENAME_EXCHANGE, `mv --exchange`),
#      then the old system is renamed to a rollback copy and update-grub runs in the new @rootfs.
# A power cut before the exchange: the next start is the old system, unchanged. After it: the new
# @rootfs starts from its own menu and the unit finishes the rest. Kiboto never restarts the machine.

STAGED = "@kiboto-staged"
PROMOTE_ID = "kiboto-promote"
PENDING = "etc/kiboto/promote-pending.json"
FINISH_SCRIPT = "usr/local/sbin/kiboto-promote-finish"
FINISH_UNIT_NAME = "kiboto-promote-finish.service"
FINISH_UNIT = "etc/systemd/system/" + FINISH_UNIT_NAME
FINISH_WANTS = "etc/systemd/system/multi-user.target.wants/" + FINISH_UNIT_NAME
_GRUB_PLATFORMS = ("x86_64-efi", "i386-pc", "arm64-efi", "fonts")

FINISH_UNIT_TEXT = f"""[Unit]
Description=Kiboto: finish making a copy the main system
After=local-fs.target
Before=docker.service kiboto.service kiboto-door.service
ConditionPathExists=/{PENDING}

[Service]
Type=oneshot
ExecStart=/{FINISH_SCRIPT}
TimeoutStartSec=15min

[Install]
WantedBy=multi-user.target
"""


def finish_script(backup: str, mark: str, source: str = "") -> str:
    """The shell script the copy runs at the start after "Make permanent" (it may be a copy from
    before this Kiboto version, so it carries everything it needs). `source` is the copy made the
    main system: private folders it still holds come along when the system lacks them."""
    if not _COPY_NAME.fullmatch(backup) or "'" in mark or (source and not _COPY_NAME.fullmatch(source)):
        raise ValueError("bad rollback name")
    return f"""#!/bin/sh
# Written by Kiboto: makes this copy the main system (@rootfs). Runs once, at the start that
# "Make permanent" chose; the system that was main becomes the copy {backup}.
set -u
R="${{KIBOTO_PROMOTE_ROOT:-}}"  # "" on the machine; a test's folder in tests
PENDING="$R/{PENDING}"
[ -f "$PENDING" ] || exit 0
BACKUP='{backup}'
SOURCE='{source}'
TOP="$R/run/kiboto-promote-top"
say() {{ echo "kiboto-promote: $*"; }}
# what was written so far is on the system disk (syncfs of that disk alone: no pool is woken). A
# power cut 0.2 s after a step once kept the later steps' removals but not their files' contents.
flush() {{ sync -f "$TOP" 2>/dev/null || sync; }}
# $1.kbpromote, written whole, goes on the disk, then is renamed over $1, and the rename too
put() {{ sync "$1.kbpromote" && mv "$1.kbpromote" "$1" && flush; }}
{boot_nested.FINISH_PART.strip()}
# fstab ($1) with / on subvolume $2, written whole then renamed into place
root_on() {{
  awk -v sv="$2" 'BEGIN {{ OFS = "\\t" }}
    !/^[[:space:]]*#/ && NF >= 4 && $2 == "/" {{
      n = split($4, o, ","); s = ""
      for (i = 1; i <= n; i++) if (o[i] !~ /^subvol(id)?=/) s = s (s == "" ? "" : ",") o[i]
      $4 = s (s == "" ? "" : ",") "subvol=" sv
    }}
    {{ print }}' "$1" > "$1.kbpromote" && put "$1"
}}
here=$(findmnt -no FSROOT /)
dev=$(findmnt -no SOURCE / | sed 's/\\[.*$//')
mkdir -p "$TOP" && chmod 700 "$TOP"
mount -o subvolid=5 "$dev" "$TOP" || {{ say "the system disk could not be opened"; exit 1; }}
trap 'umount "$TOP" 2>/dev/null' EXIT
case "$here" in
  /{STAGED})
    root_on "$R/etc/fstab" @rootfs || {{ say "fstab could not be written"; exit 1; }}
    # -T: both are folders, and mv would otherwise exchange @rootfs with a path inside the copy
    if ! mv --exchange -T "$TOP/@rootfs" "$TOP/{STAGED}"; then
      say "the copy could not be swapped in: the next start is the system as it was"
      root_on "$R/etc/fstab" {STAGED}
      exit 1
    fi
    flush
    ;;
  /@rootfs)
    # started again after a power cut that came after the exchange: what is left is done now (each
    # step below may run twice: a folder already moved or renamed is not there to move again)
    [ -d "$TOP/{STAGED}" ] || [ -d "$TOP/$BACKUP" ] || {{ rm -f "$PENDING" "$R/{FINISH_WANTS}"; flush; exit 0; }}
    ;;
  *)
    say "not started from the copy being made the main system ($here)"
    exit 0
    ;;
esac
if [ -d "$TOP/{STAGED}" ]; then
  mv -T "$TOP/{STAGED}" "$TOP/$BACKUP" || {{ say "the previous system could not be named $BACKUP"; exit 1; }}
  flush
fi
# people's private folders (subvolumes inside the system) come into the new system
carry_all "$BACKUP"
[ -n "$SOURCE" ] && [ -d "$TOP/$SOURCE" ] && carry_all "$SOURCE"
flush
root_on "$TOP/$BACKUP/etc/fstab" "$BACKUP" || {{ say "the fstab of $BACKUP could not be written"; exit 1; }}
mkdir -p "$TOP/$BACKUP/etc/kiboto"
# the rollback copy's mark, whole or not at all: an empty one listed the copy as of no kind
printf '%s\\n' '{mark}' > "$TOP/$BACKUP/{MARK}.kbpromote" && put "$TOP/$BACKUP/{MARK}" ||
  {{ say "the mark of $BACKUP could not be written: tried again at the next start"; exit 1; }}
if ! update-grub; then
  say "update-grub failed: the boot menu is the one this copy had; tried again at the next start"
  exit 1
fi
TRIAL="$R{ESP}/{TRIAL_ENV}"
if [ -f "$TRIAL" ] && command -v grub-editenv >/dev/null 2>&1; then
  grub-editenv "$TRIAL" set {TRIAL_STATE_VAR}=ok >/dev/null 2>&1 || true
  grub-editenv "$TRIAL" unset {TRIAL_FALLBACK_VAR} >/dev/null 2>&1 || true
fi
flush
# only now, with the menu on the disk: a cut before this runs the steps above again at the next start
rm -f "$PENDING" "$R/{FINISH_WANTS}"
flush
say "this copy is the main system now; the previous one is $BACKUP"
exit 0
"""


def _status_note(data_dir: str, key: str, booted_at: float | None = None) -> str:
    note = _read_status(data_dir).get(key)
    if not isinstance(note, dict) or not note.get("name"):
        return ""
    boot = _booted_at() if booted_at is None else booted_at
    return str(note["name"]) if float(note.get("at") or 0) > boot else ""


def noted_promote(data_dir: str = "", booted_at: float | None = None) -> str:
    """The copy chosen to become the main system at the next start ("" when none, or used), as the
    page shows it. Root goes by its own note (chosen_main), never by this one in the web user's folder."""
    return _status_note(data_dir, "promote", booted_at)


def chosen_main(top: str, booted_at: float | None = None) -> str:
    """Root, with the system disk's top level mounted at `top`: the copy that becomes the main system at
    the next start, by the note root left in the staged copy when it was chosen; "" when none is. One
    from before this start was not used then (the usual system started), and is not chosen any more."""
    staged = os.path.join(top, STAGED)
    raw = None if os.path.islink(staged) else read_small_file(os.path.join(staged, PENDING), 1 << 16)
    try:
        note = json.loads(raw or b"{}")
        name, at, start = str(note.get("from") or ""), float(note.get("at") or 0), str(note.get("boot") or "")
    except (ValueError, TypeError, AttributeError, RecursionError):
        return ""
    if not _COPY_NAME.fullmatch(name):
        return ""
    this = _this_start()
    if start and this:  # by the start's own id: a clock set meanwhile changes nothing
        return name if start == this else ""
    return name if at > (_booted_at() if booted_at is None else booted_at) else ""


def _this_start() -> str:
    """The kernel's own id of this start of the machine, new at every one; "" where there is none."""
    return _read_first(BOOT_ID).strip()


def chosen_main_on(layout: dict[str, Any], run_fn: Run | None = None, top: str = "") -> str:
    """Root: chosen_main() of this machine's system disk; "" where copies can't become the main system.
    OSError or SubprocessError when the disk can't be read: whether one is chosen is not known then."""
    if layout.get("root_fs") != "btrfs" or not layout.get("root_source") or layout.get("started_from_copy"):
        return ""
    runner, top = run_fn or _default_run, top or TOP
    with _acquire_top_lock():
        os.makedirs(top, mode=0o700, exist_ok=True)
        runner(["mount", "-o", "subvolid=5", str(layout["root_source"]), top])
        try:
            return chosen_main(top)
        finally:
            runner(["umount", top])


def _note(data_dir: str, key: str, value: dict[str, Any] | None) -> None:
    status = _read_status(data_dir)
    if value:
        status[key] = value
    else:
        status.pop(key, None)
    try:
        _write(_status_file(data_dir), json.dumps(status, indent=1))
    except OSError:
        logger.warning("[Boot envs] the list of copies could not be written", exc_info=True)


def _grub_modules_from(current: str, staged: str) -> None:
    """GRUB's modules as the current system has them: the GRUB core on the disk loads them from
    @rootfs/boot/grub, and a copy from before a GRUB update has others."""
    for sub in _GRUB_PLATFORMS:
        src = os.path.join(current, "boot", "grub", sub)
        if not os.path.isdir(src) or os.path.islink(src):
            continue
        dst = os.path.join(staged, "boot", "grub", sub)
        if os.path.lexists(dst):
            if os.path.isdir(dst) and not os.path.islink(dst):
                shutil.rmtree(dst)
            else:
                os.remove(dst)
        shutil.copytree(src, dst, symlinks=True)


def _list_into(staged: str, data_dir: str, copies: list[dict[str, Any]]) -> None:
    """The list of copies, written into the staged copy's own data folder (when it is in the copy:
    a data folder elsewhere is the same after the swap, and refresh_list puts it right)."""
    path = boot_carry.inside(staged, _status_file(data_dir))
    if not os.path.isdir(os.path.dirname(path)):
        return
    rows = [_row(c) for c in copies]
    try:
        _write(path, json.dumps({"copies": rows}, indent=1))
    except OSError:
        logger.warning("[Boot envs] the list of copies could not be written into the copy", exc_info=True)


def refresh_list(
    data_dir: str = "",
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    top: str = TOP,
    grub_script_path: str = GRUB_SCRIPT,
) -> bool:
    """Root, at every start of the root service: the list the page shows follows the copies on the
    system disk (after "Make permanent" the list is the copy's own, from the day it was made).
    Returns whether it changed. The system disk only: nothing here wakes a drive.
    A menu script from before "More" (packaging/brand/grub/more) is written again in today's form,
    once the start-up look itself is in place; the menu is noted as waiting until update-grub is done."""
    info = detect_root_layout() if layout is None else layout
    if info.get("root_fs") != "btrfs" or not info.get("root_source"):
        return False
    runner = run_fn or _default_run
    menu = _read_first(grub_script_path)
    here = bool(info.get("menu_entries") and not info.get("started_from_copy"))
    waits = boot_look.waiting()
    # a machine from the install image has it written by apply.sh (boot_look.keep_current)
    again = here and waits and not os.path.exists(boot_look.FROM_IMAGE)
    # never while a copy is to become the main system: its entry is in there
    older_menu = here and not waits and "menuentry" in menu and "KIBOTO_MENU" not in menu and PROMOTE_ID not in menu
    try:
        with _acquire_top_lock():
            os.makedirs(top, mode=0o700, exist_ok=True)
            runner(["mount", "-o", "subvolid=5", str(info["root_source"]), top])
            try:
                copies = _copies_seen(top, runner)
                if older_menu:
                    disk = (
                        runner(["blkid", "-s", "UUID", "-o", "value", str(info["root_source"])]).stdout or ""
                    ).strip()
                    script = grub_script(top, disk, copies, esp_uuid(runner))
                    boot_look.note_menu()
                    _write(grub_script_path, script, 0o755)
            finally:
                runner(["umount", top])
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("[Boot envs] the system disk could not be read for the list of copies: %s", e)
        return False
    if older_menu or again:
        try:
            runner(["update-grub"])
            os.remove(boot_look.note_menu())
        except (OSError, subprocess.SubprocessError) as e:
            logger.warning("[Boot envs] update-grub failed; the menu is written again at the next start: %s", e)
    if info.get("menu_entries"):
        try:
            _sync_trial_note(data_dir, read_boot_trial(runner))
        except (OSError, subprocess.SubprocessError):
            logger.debug("[Boot envs] boot-trial state could not be refreshed", exc_info=True)
    saved = _read_status(data_dir).get("copies")
    now = [(c["name"], _row(c).get("holds") or []) for c in copies]
    if now == [(r.get("name"), r.get("holds") or []) for r in saved or [] if isinstance(r, dict)]:
        return False
    save_list(data_dir, copies)
    return True


def names_on_disk(*, layout: dict[str, Any] | None = None, run_fn: Run | None = None, top: str = TOP) -> list[str]:
    """Root: the copies there really are, not the list the page has. Raises when the disk can't be read."""
    info = detect_root_layout() if layout is None else layout
    if info.get("root_fs") != "btrfs" or not info.get("root_source"):
        return []
    runner = run_fn or _default_run
    with _acquire_top_lock():
        os.makedirs(top, mode=0o700, exist_ok=True)
        runner(["mount", "-o", "subvolid=5", str(info["root_source"]), top])
        try:
            return [str(c["name"]) for c in _copies(top)]
        finally:
            runner(["umount", top])


def _drop_staged(top: str, runner: Run, btrfs: str) -> None:
    if os.path.isdir(os.path.join(top, STAGED)):
        runner([btrfs, "subvolume", "delete", os.path.join(top, STAGED)])


def promote_copy(
    name: str,
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    top: str = TOP,
    esp: str = ESP,
    grub_script_path: str = GRUB_SCRIPT,
    data_dir: str = "",
    now: float | None = None,
    user_id: str = "",
    password: str = "",
    older_ok: bool | release_floor.AdminWord | None = None,
) -> dict[str, Any]:
    """Root: `name` becomes the main system at the next start; the current one is kept as a copy.
    Nothing restarts here: the person restarts when they are ready. A copy older than the release
    floor only with an administrator's password (`older_ok`, older_copy_refused)."""
    allowed = _older_ok(older_ok, user_id, password)
    info = detect_root_layout() if layout is None else layout
    runner = run_fn or _default_run
    if info.get("root_fs") != "btrfs" or not info.get("menu_entries"):
        raise SaidError("This system disk keeps no copies the boot menu can start.", "boot_once_no_menu")
    if info.get("started_from_copy") or str(info.get("root_subvol") or "") != "@rootfs":
        raise SaidError(
            "This start is from a copy. Restart into the current system, then make the copy permanent.",
            "boot_promote_in_copy",
        )
    if not _COPY_NAME.fullmatch(str(name or "")):
        raise SaidError("There is no such copy.", "boot_once_unknown")
    uuid_esp = esp_uuid(runner, esp)
    if not uuid_esp:
        raise SaidError("This machine has no EFI partition to keep the choice on.", "boot_once_no_esp")
    btrfs = shutil.which("btrfs") or "/usr/bin/btrfs"
    made = time.time() if now is None else now
    backup = f"@{BOOT_ENV_PREFIX}rollback-{_stamp(made)}"
    root = str(info["root_source"])
    carried: dict[str, list[str]] = {"keys": [], "passwords": []}
    folders: dict[str, list[dict[str, str]]] = {"move": [], "stay": []}
    with _acquire_top_lock():
        os.makedirs(top, mode=0o700, exist_ok=True)
        runner(["mount", "-o", "subvolid=5", root, top])
        try:
            copies = _copies(top)
            if name not in [c["name"] for c in copies]:
                raise SaidError("There is no such copy.", "boot_once_unknown")
            older_copy_refused(os.path.join(top, name), allowed)
            current = os.path.join(top, "@rootfs")
            staged = os.path.join(top, STAGED)
            disk = (runner(["blkid", "-s", "UUID", "-o", "value", root]).stdout or "").strip()
            _drop_staged(top, runner, btrfs)  # one left by an earlier choice that never started
            runner([btrfs, "subvolume", "snapshot", os.path.join(top, name), staged])
            staged_ok = False
            try:
                kver = _kernel(os.path.join(staged, "boot"), staged)
                if not os.path.isdir(staged) or not kver:
                    raise SaidError("This copy has no kernel to start.", "boot_promote_no_kernel")
                with contextlib.suppress(FileNotFoundError):
                    os.remove(os.path.join(staged, MARK))
                fstab = os.path.join(staged, "etc", "fstab")
                _write(fstab, _fstab_for(_read_first(fstab), name, STAGED))
                _grub_modules_from(current, staged)
                # today's keys it lacks and today's changed passwords go into it (OSIMAGE-2)
                carried = boot_carry.carry_forward(staged, data_dir)
                # people's private folders move into it at that start (boot_nested; the finish script)
                folders = boot_nested.plan(top, "@rootfs", name, staged, runner)
                # the menu the new main system needs: the copies, and the system that is main now
                rollback = {
                    "name": backup,
                    "made_at": made,
                    "kind": "rollback",
                    "before": "",
                    "kver": _kernel(os.path.join(current, "boot"), current),
                }
                # the copy made main stays a copy too; every copy on the disk is listed, as in the
                # page's list (cut to five here, the menu dropped the oldest copy the list showed)
                after = [rollback, *copies]
                # the list the page reads after the swap is the copy's own (its data folder is in it):
                # written now as the disk will be then, since the copy's Kiboto may be too old to
                # read the disk again at its start
                _list_into(staged, data_dir, [rollback, *copies])
                os.makedirs(os.path.join(staged, "etc", "grub.d"), exist_ok=True)
                _write(os.path.join(staged, GRUB_SCRIPT_IN_COPY), grub_script(top, disk, after, uuid_esp), 0o755)
                mark = json.dumps({"name": backup, "made_at": made, "kind": "rollback", "before": ""})
                os.makedirs(os.path.dirname(os.path.join(staged, FINISH_SCRIPT)), exist_ok=True)
                _write(os.path.join(staged, FINISH_SCRIPT), finish_script(backup, mark, name), 0o755)
                os.makedirs(os.path.dirname(os.path.join(staged, FINISH_UNIT)), exist_ok=True)
                _write(os.path.join(staged, FINISH_UNIT), FINISH_UNIT_TEXT)
                wants = os.path.join(staged, FINISH_WANTS)
                os.makedirs(os.path.dirname(wants), exist_ok=True)
                if os.path.lexists(wants):
                    os.remove(wants)
                os.symlink("/" + FINISH_UNIT, wants)
                os.makedirs(os.path.join(staged, "etc", "kiboto"), exist_ok=True)
                chosen = {"from": name, "backup": backup, "at": time.time(), "boot": _this_start()}
                _write(os.path.join(staged, PENDING), json.dumps(chosen))
                _write(os.path.join(staged, MAIN_SINCE.lstrip("/")), f"{made}\n")
                # this system's menu: an entry that starts the staged copy, chosen for the next start
                _write(
                    grub_script_path,
                    grub_script(top, disk, copies, uuid_esp, staged={"name": STAGED, "kver": kver, "from": name}),
                    0o755,
                )
                staged_ok = True
            finally:
                if not staged_ok:  # half made: nothing of it stays
                    _drop_staged(top, runner, btrfs)
        finally:
            runner(["umount", top])
    # outside the lock: taking it back (_undo_promote) takes the lock itself, and flock is not
    # re-entrant, so a failed menu update waited on itself for ever
    try:
        runner(["update-grub"])
        res = _editenv(runner, _choice_file(runner, esp), "set", f"{ONCE_VAR}={PROMOTE_ID}")
        if res.returncode != 0:
            raise SaidError(
                "The choice could not be saved: " + (res.stderr or res.stdout or "").strip()[:200],
                "boot_once_not_saved",
                why=(res.stderr or res.stdout or "").strip()[:200],
            )
    except (OSError, subprocess.SubprocessError, ValueError):
        _undo_promote(info, runner, top, esp, grub_script_path, data_dir)
        raise
    _note(data_dir, "once", None)
    _note(data_dir, "promote", {"name": name, "at": time.time(), "backup": backup})
    return {"ok": True, "promote": name, "previous_saved_as": backup, "carried": carried, "folders": folders}


def _shutting_down(run_fn: Run | None = None) -> bool:
    """The machine is being shut down or restarted (systemd says "stopping"), not a service restart."""
    runner = run_fn or _default_run
    try:
        said = runner(["systemctl", "is-system-running"]).stdout or ""
    except subprocess.CalledProcessError as exc:
        # is-system-running exits 1 for every state but "running", so "stopping" comes back as a failure
        said = exc.output or exc.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return False
    return str(said).strip() == "stopping"


def carry_at_shutdown(
    data_dir: str = "",
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    top: str = TOP,
) -> dict[str, Any]:
    """Root, as the machine shuts down after "Make permanent" (OS10-OS-2): the sign-in details are
    carried into the staged copy again with the same code as at the click (boot_carry), so a password
    changed, a passkey removed or a token revoked in between is the copy's too. Kiboto has stopped
    by then, so the accounts are as they will be left. Whenever a copy is to become the main system by
    root's own note in it (chosen_main), and never into a copy that is started. Says what was carried,
    or why nothing was."""
    info = detect_root_layout() if layout is None else layout
    if info.get("root_fs") != "btrfs" or not info.get("root_source") or info.get("started_from_copy"):
        return {"carried": False, "why": "no_copies_here"}
    runner = run_fn or _default_run
    with _acquire_top_lock():
        os.makedirs(top, mode=0o700, exist_ok=True)
        runner(["mount", "-o", "subvolid=5", str(info["root_source"]), top])
        try:
            name = chosen_main(top)
            if not name:
                return {"carried": False, "why": "nothing_chosen"}
            carried = boot_carry.carry_forward(os.path.join(top, STAGED), data_dir)
        finally:
            runner(["umount", top])
    logger.warning(
        "[Boot envs] carried into %s at shutdown: %d key(s), passwords of %s",
        name,
        len(carried.get("keys") or []),
        ", ".join(carried.get("passwords") or []) or "nobody new",
    )
    return {"carried": True, "promote": name, **carried}


def promote_preview(
    name: str,
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    top: str = TOP,
    data_dir: str = "",
) -> dict[str, Any]:
    """Root, reading only: what making `name` the main system would put back and what it keeps from
    today (boot_carry.preview), for the confirmation."""
    info = detect_root_layout() if layout is None else layout
    runner = run_fn or _default_run
    if info.get("root_fs") != "btrfs" or not info.get("menu_entries"):
        raise SaidError("This system disk keeps no copies the boot menu can start.", "boot_once_no_menu")
    if not _COPY_NAME.fullmatch(str(name or "")):
        raise SaidError("There is no such copy.", "boot_once_unknown")
    with _acquire_top_lock():
        os.makedirs(top, mode=0o700, exist_ok=True)
        runner(["mount", "-o", "subvolid=5", str(info["root_source"]), top])
        try:
            copy = next((c for c in _copies(top) if c["name"] == name), None)
            if copy is None:
                raise SaidError("There is no such copy.", "boot_once_unknown")
            seen = boot_carry.preview(os.path.join(top, name), data_dir)
            folders = boot_nested.plan(top, "@rootfs", name, os.path.join(top, name), runner)
        finally:
            runner(["umount", top])
    return {"name": name, "made_at": copy["made_at"], **seen, "folders": folders}


def write_menu(run_fn: Run | None = None, top: str = TOP, grub_script_path: str = GRUB_SCRIPT) -> None:
    """Root: the menu's list of copies written again, with the start partition that is in use now (the
    choice "start once" is read from it, by its id). Not while a copy is to become the main system."""
    info = detect_root_layout()
    runner = run_fn or _default_run
    if not info.get("menu_entries") or PROMOTE_ID in _read_first(grub_script_path):
        return
    root = str(info["root_source"])
    with _acquire_top_lock():
        os.makedirs(top, mode=0o700, exist_ok=True)
        runner(["mount", "-o", "subvolid=5", root, top])
        try:
            disk = (runner(["blkid", "-s", "UUID", "-o", "value", root]).stdout or "").strip()
            _write(grub_script_path, grub_script(top, disk, _copies(top), esp_uuid(runner)), 0o755)
        finally:
            runner(["umount", top])
    runner(["update-grub"])


def _undo_promote(info: dict[str, Any], runner: Run, top: str, esp: str, grub_script_path: str, data_dir: str) -> bool:
    """The staged copy gone, this system's menu without its entry and the next start the usual one
    (root; called by cancel_once and when "Make permanent" fails half way). True when there was one."""
    btrfs = shutil.which("btrfs") or "/usr/bin/btrfs"
    root = str(info.get("root_source") or "")
    if not root or info.get("root_fs") != "btrfs":
        return False
    found = False
    with _acquire_top_lock():
        os.makedirs(top, mode=0o700, exist_ok=True)
        runner(["mount", "-o", "subvolid=5", root, top])
        try:
            found = os.path.isdir(os.path.join(top, STAGED))
            _drop_staged(top, runner, btrfs)
            if found or PROMOTE_ID in _read_first(grub_script_path):
                disk = (runner(["blkid", "-s", "UUID", "-o", "value", root]).stdout or "").strip()
                _write(grub_script_path, grub_script(top, disk, _copies(top), esp_uuid(runner, esp)), 0o755)
                found = True
        finally:
            runner(["umount", top])
    if found:
        try:
            runner(["update-grub"])
        except (OSError, subprocess.SubprocessError):
            logger.warning("[Boot envs] update-grub failed after taking back a copy made permanent", exc_info=True)
    _clear_choice(runner, esp, only=PROMOTE_ID)
    _note(data_dir, "promote", None)
    return found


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
    esp: str = ESP,
) -> dict[str, Any]:
    """Keeps a copy of the system before an update (root only). Never raises for an unsupported disk."""
    info = detect_root_layout() if layout is None else layout
    runner = run_fn or _default_run
    fs = info.get("root_fs")
    if fs == "zfs":
        dataset = str(info.get("root_source") or "")
        if not dataset:
            return {"ok": False, "skipped": True, "reason": "unknown_zfs_root"}
        name = f"{BOOT_ENV_PREFIX}{_clean_tag(target_version)}-{_stamp(now)}"
        return _zfs_snapshot(dataset, name, runner, kind=kind, now=now)
    if fs != "btrfs":
        return {"ok": False, "skipped": True, "reason": f"unsupported_root_fs:{fs}"}
    res = _btrfs_copy(info, kind, target_version, runner, now, top, grub_script_path, esp=esp)
    if res.get("ok"):
        grub_ok = False
        if info.get("menu_entries"):
            try:
                runner(["update-grub"])
                grub_ok = True
            except (OSError, subprocess.SubprocessError):
                logger.warning("[Boot envs] update-grub failed; the menu lists the copies at its next run")
            boot_pictures.refresh_apart()
        if kind == "apt" and grub_ok:
            trial = arm_boot_trial(str(res["name"]), layout=info, run_fn=runner, esp=esp, data_dir=data_dir)
            if trial.get("armed"):
                res["boot_trial"] = trial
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


def _damaged(env: str) -> bool:
    """The file of the choice is no whole environment block, as after a power cut (often empty): neither
    GRUB nor grub-editenv can use it. OSError when it can't be read at all."""
    with open(env, "rb") as f:
        raw = f.read(_BLOCK_BYTES)
    return len(raw) < _BLOCK_BYTES or not raw.startswith(_BLOCK)


def _choice_file(runner: Run, esp: str) -> str:
    """Where the choice for the next start is kept, made (anew) when it is not there or damaged."""
    env = os.path.join(esp, ONCE_ENV)
    if not os.path.isfile(env) or _damaged(env):
        os.makedirs(os.path.dirname(env), exist_ok=True)
        _editenv(runner, env, "create")
    return env


def _clear_choice(runner: Run, esp: str, only: str = "") -> None:
    """Nothing chosen for the next start any more (`only` when that is what was)."""
    if not os.path.isfile(os.path.join(esp, ONCE_ENV)):
        return
    env = _choice_file(runner, esp)
    if not only or f"{ONCE_VAR}={only}" in (_editenv(runner, env, "list").stdout or ""):
        _editenv(runner, env, "unset", ONCE_VAR)


def once_choice(runner: Run | None = None, esp: str = ESP) -> str:
    """Root: the copy chosen for the next start only ("" when none). A damaged file holds no choice and is
    made anew. OSError or SubprocessError when it can't be read: the choice is not known then."""
    env, runner = os.path.join(esp, ONCE_ENV), runner or _default_run
    if not os.path.isfile(env):
        return ""
    if _damaged(env):
        logger.warning("[Boot envs] the file of the choice for the next start was damaged: nothing was chosen")
        try:
            _choice_file(runner, esp)
        except (OSError, subprocess.SubprocessError) as e:
            logger.warning("[Boot envs] it could not be made anew: %s", e)
        return ""
    out = _editenv(runner, env, "list").stdout or ""
    m = re.search(rf"^{ONCE_VAR}=kiboto-be-(@{re.escape(BOOT_ENV_PREFIX)}[A-Za-z0-9._-]+)$", out, re.M)
    return m.group(1) if m else ""


def _trial_file(runner: Run, esp: str) -> str:
    """The FAT32 EFI GRUB environment file for automatic boot-trial rollback."""
    env = os.path.join(esp, TRIAL_ENV)
    if not os.path.isfile(env) or _damaged(env):
        os.makedirs(os.path.dirname(env), exist_ok=True)
        _editenv(runner, env, "create")
    return env


def read_boot_trial(runner: Run | None = None, esp: str = ESP) -> dict[str, str]:
    """Reads the current boot-trial state from the EFI partition (`state`, `fallback`, `copy`).
    Returns an empty dict when no trial file exists or the file is damaged."""
    env, run = os.path.join(esp, TRIAL_ENV), runner or _default_run
    if not os.path.isfile(env):
        return {}
    if _damaged(env):
        logger.warning("[Boot envs] boot-trial environment file was damaged; ignoring trial state")
        return {}
    out = _editenv(run, env, "list").stdout or ""
    state_m = re.search(rf"^{TRIAL_STATE_VAR}=([a-z_]+)$", out, re.M)
    fb_m = re.search(rf"^{TRIAL_FALLBACK_VAR}=(kiboto-be-(@{re.escape(BOOT_ENV_PREFIX)}[A-Za-z0-9._+-]+))$", out, re.M)
    if not state_m and not fb_m:
        return {}
    return {
        "state": state_m.group(1) if state_m else "",
        "fallback": fb_m.group(1) if fb_m else "",
        "copy": fb_m.group(2) if fb_m else "",
    }


_ACTIVE_TRIAL_STATES = ("pending", "booting", "rolled_back")


def _active_trial_copy(runner: Run, esp: str = ESP) -> str:
    """Copy name reserved by an active boot trial (pending, booting, or rolled_back), else ""."""
    trial = read_boot_trial(runner, esp)
    return trial.get("copy", "") if trial.get("state") in _ACTIVE_TRIAL_STATES else ""


def _sync_trial_note(data_dir: str, trial: dict[str, str]) -> None:
    if not data_dir:
        return
    state = str(trial.get("state") or "")
    copy = str(trial.get("copy") or "")
    note = {"state": state, "copy": copy} if state in _ACTIVE_TRIAL_STATES else None
    cur = _read_status(data_dir).get("boot_trial")
    if cur != note:
        _note(data_dir, "boot_trial", note)


def noted_trial(data_dir: str = "") -> dict[str, str] | None:
    """Web-readable summary of an active or rolled-back boot trial from boot-environments.json."""
    raw = _read_status(data_dir).get("boot_trial")
    if not isinstance(raw, dict):
        return None
    state = str(raw.get("state") or "")
    if state not in _ACTIVE_TRIAL_STATES:
        return None
    return {"state": state, "copy": str(raw.get("copy") or "")}


def arm_boot_trial(
    name: str,
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    esp: str = ESP,
    data_dir: str = "",
) -> dict[str, Any]:
    """Arms automatic boot-trial rollback on UEFI btrfs installs after a pre-apt snapshot.
    Safe no-op on BIOS installs, encrypted /boot (menu_entries=False), or non-btrfs roots."""
    info = detect_root_layout() if layout is None else layout
    runner = run_fn or _default_run
    if info.get("root_fs") != "btrfs" or not info.get("menu_entries") or info.get("started_from_copy"):
        return {"armed": False, "reason": "unsupported"}
    if not _COPY_NAME.fullmatch(name or ""):
        return {"armed": False, "reason": "invalid_copy"}
    if not esp_uuid(runner, esp):
        return {"armed": False, "reason": "no_esp"}
    fallback = f"kiboto-be-{name}"
    try:
        env = _trial_file(runner, esp)
        res = _editenv(runner, env, "set", f"{TRIAL_STATE_VAR}=pending", f"{TRIAL_FALLBACK_VAR}={fallback}")
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("[Boot envs] boot-trial watchdog could not be armed: %s", e)
        return {"armed": False, "reason": "write_failed"}
    if res.returncode != 0:
        logger.warning("[Boot envs] boot-trial watchdog write failed: %s", (res.stderr or res.stdout or "").strip())
        return {"armed": False, "reason": "write_failed"}
    _sync_trial_note(data_dir, {"state": "pending", "copy": name})
    logger.info("[Boot envs] armed automatic boot-trial rollback to %s", name)
    return {"armed": True, "state": "pending", "fallback": fallback, "copy": name}


def clear_boot_trial(
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    esp: str = ESP,
    data_dir: str = "",
    force: bool = False,
) -> dict[str, Any]:
    """Confirms a healthy boot into the main system and clears an active boot trial on the EFI
    partition. With `force=False` (startup confirmation), never disarms `pending` before a real
    reboot and preserves `rolled_back` while running from a copy. With `force=True` (explicit
    headless unpin via cancel_once), clears `trial.env` even when `started_from_copy=True` so
    the next reboot returns to `@rootfs`."""
    info = detect_root_layout() if layout is None else layout
    runner = run_fn or _default_run
    if info.get("root_fs") != "btrfs" or not info.get("menu_entries"):
        return {"cleared": False, "reason": "unsupported"}
    env = os.path.join(esp, TRIAL_ENV)
    if not os.path.isfile(env):
        return {"cleared": False, "reason": "no_trial"}
    try:
        current = read_boot_trial(runner, esp)
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("[Boot envs] could not read boot-trial state: %s", e)
        return {"cleared": False, "reason": "read_failed"}
    state = current.get("state", "")
    if not force and info.get("started_from_copy"):
        _sync_trial_note(data_dir, current)
        return {"cleared": False, "reason": "started_from_copy", "state": state}
    if not force and state == "pending":
        _sync_trial_note(data_dir, current)
        return {"cleared": False, "reason": "pending", "state": "pending"}
    if state in ("", "ok") and not current.get("fallback"):
        _sync_trial_note(data_dir, {})
        return {"cleared": False, "reason": "already_ok", "state": state or "ok"}
    try:
        env = _trial_file(runner, esp)
        res = _editenv(runner, env, "set", f"{TRIAL_STATE_VAR}=ok")
        if res.returncode != 0:
            logger.warning("[Boot envs] could not confirm boot trial: %s", (res.stderr or res.stdout or "").strip())
            return {"cleared": False, "reason": "write_failed"}
        _editenv(runner, env, "unset", TRIAL_FALLBACK_VAR)
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("[Boot envs] could not confirm boot trial: %s", e)
        return {"cleared": False, "reason": "write_failed"}
    _sync_trial_note(data_dir, {})
    logger.info("[Boot envs] confirmed healthy boot; cleared boot-trial state (was %s)", state or "unknown")
    return {"cleared": True, "previous_state": state, "state": "ok"}


def older_copy_refused(copy_root: str, older_ok: bool | release_floor.AdminWord) -> None:
    """A copy whose Kiboto is older than the release floor (or whose version can't be read) starts
    only with an administrator's password, checked by the root service (OS10-DOOR-7): it would
    bring back holes fixed since. A copy without Kiboto has none of Kiboto's to bring back."""
    has, found = release_floor.kiboto_in_copy(copy_root)
    if has and release_floor.below_floor(found) and not release_floor.allowed(older_ok):
        raise SaidError(release_floor.SAID, "older_needs_password")


def _older_ok(
    older_ok: bool | release_floor.AdminWord | None, user_id: str, password: str
) -> bool | release_floor.AdminWord:
    return release_floor.AdminWord(user_id, password) if older_ok is None else older_ok


def start_once(
    name: str,
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    esp: str = ESP,
    top: str = TOP,
    grub_script_path: str = GRUB_SCRIPT,
    data_dir: str = "",
    user_id: str = "",
    password: str = "",
    older_ok: bool | release_floor.AdminWord | None = None,
) -> dict[str, Any]:
    """Root: the next start runs `name`, a copy kept before an update; the one after it the usual
    system. Nothing restarts here: the person restarts when they are ready. A copy older than the
    release floor only with an administrator's password (`older_ok`, older_copy_refused)."""
    allowed = _older_ok(older_ok, user_id, password)
    info = detect_root_layout() if layout is None else layout
    runner = run_fn or _default_run
    if info.get("root_fs") != "btrfs" or not info.get("menu_entries"):
        raise SaidError("This system disk keeps no copies the boot menu can start.", "boot_once_no_menu")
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
        _none_to_become_main(top)
        copies = _copies_seen(top, runner)
        if name not in [c["name"] for c in copies]:
            raise SaidError("There is no such copy.", "boot_once_unknown")
        older_copy_refused(os.path.join(top, name), allowed)
        if ONCE_MARK not in _read_first(grub_script_path):  # a menu written before this existed
            disk = (runner(["blkid", "-s", "UUID", "-o", "value", root]).stdout or "").strip()
            _write(grub_script_path, grub_script(top, disk, copies, uuid), 0o755)
            menu_written = True
    finally:
        runner(["umount", top])
    if menu_written:
        runner(["update-grub"])
    res = _editenv(runner, _choice_file(runner, esp), "set", f"{ONCE_VAR}=kiboto-be-{name}")
    if res.returncode != 0:
        why = (res.stderr or res.stdout or "").strip()[:200]
        raise SaidError(f"The choice could not be saved: {why}", "boot_once_not_saved", why=why)
    save_list(data_dir, copies, once={"name": name, "at": time.time()})
    return {"ok": True, "once": name}


def _none_to_become_main(top: str) -> None:
    if chosen_main(top):
        raise SaidError(
            "A copy is chosen to become the main system at the next start. Cancel that first.", "boot_once_promoting"
        )


_HOLDS_UNKNOWN = (
    "This copy still holds a folder kept apart from the system, such as a private folder. "
    "Kiboto never deletes such a folder with a copy, so the copy stays.",
    "boot_delete_holds_some",
)


def delete_copy(
    name: str,
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    esp: str = ESP,
    top: str = TOP,
    grub_script_path: str = GRUB_SCRIPT,
    data_dir: str = "",
) -> dict[str, Any]:
    """Root: deletes a copy of the system the person chose (it frees what the copy holds on to on a
    full system disk). Never the copy chosen for the next start, nor while a copy is to become the
    main system or this start is from a copy. The name is looked for on the disk itself."""
    info = detect_root_layout() if layout is None else layout
    runner = run_fn or _default_run
    if info.get("root_fs") != "btrfs" or not info.get("root_source"):
        raise SaidError("There is no such copy.", "boot_once_unknown")
    if info.get("started_from_copy"):
        raise SaidError(
            "This start is from a copy already. Restart to return to the current system first.", "boot_once_in_copy"
        )
    if not _COPY_NAME.fullmatch(name or ""):
        raise SaidError("There is no such copy.", "boot_once_unknown")
    if once_choice(runner, esp) == name:
        raise SaidError("This copy is chosen for the next start. Cancel that first.", "boot_delete_chosen")
    if _active_trial_copy(runner, esp) == name:
        raise SaidError(
            "This copy is reserved as the automatic rollback target. Confirm or cancel the update first.",
            "boot_delete_chosen",
        )
    btrfs = shutil.which("btrfs") or "/usr/bin/btrfs"
    root = str(info["root_source"])
    with _acquire_top_lock():
        os.makedirs(top, mode=0o700, exist_ok=True)
        runner(["mount", "-o", "subvolid=5", root, top])
        try:
            _none_to_become_main(top)
            if name not in [c["name"] for c in _copies(top)]:
                raise SaidError("There is no such copy.", "boot_once_unknown")
            # never with a private folder inside (a system that was main before "Make permanent"
            # carried them): btrfs refuses it half way, and Kiboto never deletes them
            holds = boot_nested.nested(top, name, runner)
            if holds:
                sentence, key, params = boot_nested.holds_refusal(holds)
                raise SaidError(sentence, key, **params)
            try:
                runner([btrfs, "subvolume", "delete", os.path.join(top, name)])
            except subprocess.CalledProcessError as e:
                why = str(e.stderr or e.output or e.returncode).strip()[:200]
                if "not empty" in why.lower():  # one the list did not show: said plainly, never raw
                    raise SaidError(*_HOLDS_UNKNOWN) from e
                raise SaidError(f"The copy could not be deleted: {why}", "boot_delete_failed", why=why) from e
            _settle(top, runner)
            kept = _copies_seen(top, runner)
            if info.get("menu_entries"):
                disk = (runner(["blkid", "-s", "UUID", "-o", "value", root]).stdout or "").strip()
                _write(grub_script_path, grub_script(top, disk, kept, esp_uuid(runner, esp)), 0o755)
        finally:
            runner(["umount", top])
    if info.get("menu_entries"):
        try:
            runner(["update-grub"])
        except (OSError, subprocess.SubprocessError):
            logger.warning("[Boot envs] update-grub failed; the menu lists the copies at its next run")
        boot_pictures.refresh_apart()
    save_list(data_dir, kept)
    logger.warning("[Boot envs] deleted the copy %s", name)
    return {"ok": True, "deleted": name}


def copies_to_clean(
    layout: dict[str, Any],
    *,
    run_fn: Run | None = None,
    esp: str = ESP,
    top: str = TOP,
) -> list[str]:
    """Root: the copies beyond the ones that are kept (to_prune), for the system disk's clean-up. They
    go at every new copy already, so there is one only where that failed. Never the copy chosen for the
    next start, nor one that holds a private folder; none at all while this start is from a copy or one
    is becoming the main system, or when the disk can't be looked at."""
    runner = run_fn or _default_run
    source = str(layout.get("root_source") or "")
    if not source or layout.get("started_from_copy"):
        return []
    if layout.get("root_fs") == "zfs":
        return [c["name"] for c in to_prune(_zfs_copies(source, runner))]
    if layout.get("root_fs") != "btrfs" or layout.get("root_subvol") != "@rootfs":
        return []
    try:
        chosen = once_choice(runner, esp)
        trial_copy = _active_trial_copy(runner, esp)
        with _acquire_top_lock():
            os.makedirs(top, mode=0o700, exist_ok=True)
            runner(["mount", "-o", "subvolid=5", source, top])
            try:
                if os.path.lexists(os.path.join(top, STAGED)):
                    return []
                extra = [c["name"] for c in to_prune(_copies(top), once=chosen, trial=trial_copy)]
                return [n for n in extra if n not in (chosen, trial_copy) and not boot_nested.nested(top, n, runner)]
            finally:
                runner(["umount", top])
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("[Boot envs] the copies could not be looked at for the clean-up: %s", e)
        return []


def delete_extra(name: str, layout: dict[str, Any], *, run_fn: Run | None = None, data_dir: str = "") -> bool:
    """Root: deletes one of copies_to_clean(), under delete_copy's own rules; False when it stays."""
    runner = run_fn or _default_run
    try:
        if layout.get("root_fs") == "zfs":
            source = str(layout.get("root_source") or "")
            if name not in [c["name"] for c in to_prune(_zfs_copies(source, runner))]:
                return False
            runner([shutil.which("zfs") or "/usr/sbin/zfs", "destroy", f"{source}@{name}"])
            return True
        delete_copy(name, layout=layout, run_fn=runner, data_dir=data_dir)
        return True
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        logger.info("[Boot envs] the copy %s stays: %s", name, e)
        return False


def cancel_once(
    run_fn: Run | None = None,
    esp: str = ESP,
    data_dir: str = "",
    layout: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Root: the next start is the usual system after all (a copy chosen to become the main system
    or pinned by a rolled-back boot trial included). GRUB's choice first: it alone decides the next
    start, and needs no look at the system disk."""
    runner = run_fn or _default_run
    _clear_choice(runner, esp)
    if _read_status(data_dir).get("once"):
        _note(data_dir, "once", None)
    info = detect_root_layout() if layout is None else layout
    try:
        if read_boot_trial(runner, esp).get("state") == "rolled_back":
            clear_boot_trial(layout=info, run_fn=runner, esp=esp, data_dir=data_dir, force=True)
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("[Boot envs] could not unpin rolled-back boot trial: %s", e)
    if not info.get("started_from_copy"):  # looked for on the disk, whatever the page's list says
        _undo_promote(info, runner, TOP, esp, GRUB_SCRIPT, data_dir)
    return {"ok": True, "once": ""}


def _status_file(data_dir: str) -> str:
    if not data_dir:
        from backend.config import DATA_DIR as data_dir
    return os.path.join(data_dir, STATUS_NAME)


def _read_status(data_dir: str) -> dict[str, Any]:
    """The list as the web user's folder has it. Root reads it (the apt hook, the root service):
    a FIFO or a link to /dev/zero in its place stalled every apt run, so it is read safely."""
    raw = read_small_file(_status_file(data_dir))
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def save_list(data_dir: str, kept: list[dict[str, Any]], once: dict[str, Any] | None = None) -> None:
    """The list the web process shows (it cannot open the disk's top level, nor the EFI partition
    where the one-time choice is: that is noted here too)."""
    rows = [_row(c) for c in kept]
    status = _read_status(data_dir)
    data: dict[str, Any] = {"copies": rows}
    keep_once = status.get("once") if once is None else once
    if keep_once:
        data["once"] = keep_once
    if isinstance(status.get("promote"), dict):
        data["promote"] = status["promote"]
    if isinstance(status.get("boot_trial"), dict):
        data["boot_trial"] = status["boot_trial"]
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
    """The web side's view of the one-time choice (root asks once_choice): noted by root, and not yet used (GRUB clears the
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
        f"if [ -x {py} ]; then cd {cur} && DATA_DIR={data_dir} timeout 120 {py} -m backend.services.boot_environments "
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
            made = _when_made(r.get("made_at"))
            out.append(
                {
                    "name": str(r["name"]),
                    "fs": "btrfs",
                    "kind": str(r.get("kind") or ""),
                    "before": str(r.get("before") or ""),
                    "made_at": made,
                    "created": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(made)) if made else "",
                    "nested": [boot_nested.label(p) for p in r.get("nested") or [] if isinstance(p, str)][:50],
                    "holds": _holds_of(r),
                }
            )
    return out


def _holds_of(row: dict[str, Any]) -> list[dict[str, Any]]:
    """The folders a listed copy still holds, named for the page, each with whether it can come back."""
    out = []
    for h in row.get("holds") or []:
        if isinstance(h, dict) and isinstance(h.get("path"), str):
            out.append({**boot_nested.label(h["path"]), "back": bool(h.get("back"))})
    return out[:50]


def bring_back_folders(
    name: str,
    *,
    layout: dict[str, Any] | None = None,
    run_fn: Run | None = None,
    top: str = TOP,
    data_dir: str = "",
) -> dict[str, Any]:
    """Root: the private folders the copy `name` still holds go back into the running system, without
    rolling it back (boot_nested.bring_back). The name is looked for on the disk itself."""
    info = detect_root_layout() if layout is None else layout
    runner = run_fn or _default_run
    if info.get("root_fs") != "btrfs" or not info.get("root_source"):
        raise SaidError("There is no such copy.", "boot_once_unknown")
    if info.get("started_from_copy") or str(info.get("root_subvol") or "") != "@rootfs":
        raise SaidError(
            "This start is from a copy already. Restart to return to the current system first.", "boot_once_in_copy"
        )
    if not _COPY_NAME.fullmatch(name or ""):
        raise SaidError("There is no such copy.", "boot_once_unknown")
    with _acquire_top_lock():
        os.makedirs(top, mode=0o700, exist_ok=True)
        runner(["mount", "-o", "subvolid=5", str(info["root_source"]), top])
        try:
            if name not in [c["name"] for c in _copies(top)]:
                raise SaidError("There is no such copy.", "boot_once_unknown")
            res = boot_nested.bring_back(top, name, runner)
            kept = _copies_seen(top, runner)
        finally:
            runner(["umount", top])
    save_list(data_dir, kept)
    return {"ok": True, "name": name, **res}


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
        "promote_pending": noted_promote(data_dir) if info.get("menu_entries") else "",
        "boot_trial": noted_trial(data_dir) if info.get("menu_entries") else None,
        "offline_cache_present": os.path.isdir(offline_cache_dir),
    }


def main(argv: list[str]) -> int:
    """apt's hook: `python -m backend.services.boot_environments before-apt` (root, DATA_DIR set);
    the door's unit as it stops: `carry-at-stop` (carry_at_shutdown)."""
    if len(argv) >= 2 and argv[1] == "before-apt":
        from backend.config import DATA_DIR

        try:
            res = create_pre_upgrade_snapshot("packages", kind="apt", data_dir=DATA_DIR)
        except (OSError, subprocess.SubprocessError, ValueError) as e:
            logger.warning("[Boot envs] no copy of the system was kept before the package change: %s", e)
            return 0
        print(res.get("name") or res.get("reason") or "")
        return 0
    if len(argv) >= 2 and argv[1] == "carry-at-stop":  # the door's unit, each time it stops
        return _carry_at_stop()
    if len(argv) >= 2 and argv[1] == "confirm-boot":
        try:
            res = clear_boot_trial()
        except (OSError, subprocess.SubprocessError, ValueError) as e:
            logger.warning("[Boot envs] boot trial confirmation skipped: %s", e)
            return 0
        print(res.get("state") or res.get("reason") or "")
        return 0
    print("usage: python -m backend.services.boot_environments before-apt|carry-at-stop|confirm-boot")
    return 2


def _carry_at_stop() -> int:
    """`carry-at-stop`: after the root service stopped. Only when the machine itself is going down:
    a restart of the service (an update) carries nothing. Never fails the stop."""
    from backend.config import DATA_DIR

    if not _shutting_down():
        return 0
    try:
        res = carry_at_shutdown(DATA_DIR)
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as e:
        logger.warning("[Boot envs] the sign-in details were not carried again at shutdown: %s", e)
        return 0
    print(res.get("promote") or res.get("why") or "")
    return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(main(sys.argv))
