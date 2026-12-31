"""Starting from either of two system disks (Kiboto OS, btrfs; root's side).

Everything here comes with a second system disk and goes with it: a machine with one disk has none of
it. put_in_place() writes it, take_out() puts back what was there.

- A step in the early start (HELPER). Debian's waits for a missing disk for ever; this one waits
  15 s, then starts with the disk that is there. A disk that was away holds an old state: when both
  are there and one is behind, the older one is left out until an administrator says to use it again.
- The start partition and swap may be missing (fstab), and swap is compressed memory: a program with
  memory on a disk that fails is stopped.
- While one of the two is away, the other gets a label of its own (mark_alone): two disks that each ran
  alone hold different things under the same id, and are never put together again.
- Both start partitions hold the same files (same()): kept so at every start, by apt's hook after a
  new GRUB, and after Kiboto's own changes. Kernels are on btrfs, so both disks have them anyway."""

from __future__ import annotations

import contextlib
import fcntl
import filecmp
import json
import os
import re
import shutil
import stat
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from backend.config import logger
from backend.errors import SaidError
from backend.fsutil import atomic_write_json, read_json
from backend.services import boot_environments
from backend.services.system_disk_pick import ESP_TYPE, Run, by_id, run_tool

STATE = "/etc/kiboto/system-disk.json"  # root's own note (0600): the job, the disks, what was changed
HELPER = "/etc/initramfs-tools/scripts/local-premount/kiboto-one-disk"
WORK_LOCK = "/run/kiboto-system-disk.lock"
NOTE_LOCK = "/run/kiboto-system-disk-note.lock"
RESUME = "/etc/initramfs-tools/conf.d/resume"
FSTAB = "/etc/fstab"
MEMORY_UNIT = "/etc/systemd/system/kiboto-memory-swap.service"
ALONE_UNIT = "/etc/systemd/system/kiboto-one-of-two.service"
ALONE = "/etc/kiboto/system-disk-alone"  # the label it runs under since it is alone, and the one before
APT_HOOK = "/etc/apt/apt.conf.d/52kiboto-two-disks"
OTHER = "/run/kiboto-start-partition"  # where the other start partition is mounted while it is written
EFI = "/sys/firmware/efi"
WAS = "# kiboto-two-disks was: "
MAY_MISS = ("nofail", "x-systemd.device-timeout=10s")
LABEL = "Kiboto (second disk)"
KEEP_APART = {boot_environments.ONCE_ENV, boot_environments.TRIAL_ENV}  # per-ESP one-shot & trial state

HELPER_TEXT = """#!/bin/sh
# Written by Kiboto (services/system_disk_start.py) with a second system disk; goes with it.
# Two disks hold the system. When one is missing, start with the other. When one was away and is
# behind, leave it out: its old files must not mix with the new ones.
case "$1" in prereqs) echo btrfs; exit 0 ;; esac
. /scripts/functions

say() { echo "Kiboto: $*" > /dev/kmsg 2>/dev/null; }
# how far a disk is, and its label: one of its own once it ran without the other
super() {
  btrfs inspect-internal dump-super "$1" 2>/dev/null | {
    n= l=
    while read -r key value _; do
      case "$key" in generation) n=$value ;; label) l=$value ;; esac
    done
    echo "${n:-0} $l"
  }
}

id=
tries=0
while :; do
  if [ -z "$id" ]; then
    case "$ROOT" in
      UUID=*) id=${ROOT#UUID=} ;;
      *) resolve_device "$ROOT" 2>/dev/null; id=$(blkid -c /dev/null -s UUID -o value "${DEV:-$ROOT}" 2>/dev/null) ;;
    esac
  fi
  best= newest=0 label= old=
  if [ -n "$id" ]; then
    here=$(blkid -c /dev/null -t UUID="$id" -o device 2>/dev/null)
    for disk in $here; do
      s=$(super "$disk")
      if [ "${s%% *}" -gt "$newest" ]; then newest=${s%% *} label=${s#* } best=$disk; fi
    done
    for disk in $here; do
      s=$(super "$disk")
      if [ $((newest - ${s%% *})) -gt 2 ] || [ "${s#* }" != "$label" ]; then
        btrfs device scan --forget "$disk" >/dev/null 2>&1
        old="$old $disk"
      else
        btrfs device scan "$disk" >/dev/null 2>&1
      fi
    done
  fi
  if [ -n "$best" ]; then
    # by its name: the id would find the disk that is left out just as well
    if btrfs device ready "$best" >/dev/null 2>&1; then
      [ -z "$old" ] || { echo "ROOT=$best" >> /conf/param.conf; say "left out, older:$old"; }
      exit 0
    fi
    [ -z "$old" ] || break
  fi
  [ "$tries" -lt 15 ] || break
  tries=$((tries + 1))
  sleep 1
done
[ -n "$best" ] || exit 0
echo "ROOT=$best" >> /conf/param.conf
echo "ROOTFLAGS=\\"${ROOTFLAGS:--o defaults},degraded\\"" >> /conf/param.conf
if [ -n "$old" ]; then say "one system disk was away and is left out:$old"; else say "one system disk is missing"; fi
"""

MEMORY_TEXT = """# Written by Kiboto with a second system disk; goes with it.
[Unit]
Description=Kiboto: compressed memory in place of the swap partition

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/sh -c 'modprobe zram; kb=$$(awk "/^MemTotal/ {print int(\\$$2 / 4)}" /proc/meminfo); \\
  [ "$$kb" -le 4194304 ] || kb=4194304; d=$$(zramctl --find --size "$${kb}KiB" --algorithm zstd) && \\
  mkswap "$$d" >/dev/null && swapon -p 100 "$$d" && echo "$$d" > /run/kiboto-memory-swap'
ExecStop=/bin/sh -c 'd=$$(cat /run/kiboto-memory-swap) && swapoff "$$d" && zramctl --reset "$$d"'

[Install]
WantedBy=multi-user.target
"""


ALONE_TEXT = f"""# Written by Kiboto with a second system disk; goes with it.
[Unit]
Description=Kiboto: this system disk runs without the other one
DefaultDependencies=no
After=systemd-remount-fs.service
Before=sysinit.target

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'case ",$$(findmnt -no OPTIONS /)," in *,degraded,*) ;; *) exit 0 ;; esac; \\
  now=$$(btrfs filesystem label /) || exit 0; [ "$$(head -n 1 {ALONE} 2>/dev/null)" = "$$now" ] && [ -n "$$now" ] && exit 0; \\
  new=kiboto-$$(cut -c 1-8 /proc/sys/kernel/random/uuid); btrfs filesystem label / "$$new" && \\
  printf "%%s\\n%%s\\n" "$$new" "$$now" > {ALONE} && btrfs filesystem sync /'

[Install]
WantedBy=sysinit.target
"""

_mine = threading.local()


@contextlib.contextmanager
def alone(wait: float = 0) -> Iterator[None]:
    """The check, the note and the start of one job, and of no other one in between: over all of root's
    processes. A second one is refused, after `wait` seconds."""
    if getattr(_mine, "held", False):  # one of these jobs asks another one of them
        yield
        return
    fd = os.open(WORK_LOCK, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as e:
                if time.monotonic() >= end:
                    raise SaidError("Kiboto is working on its system disks already.", "sysdisk_working") from e
                time.sleep(0.2)
        _mine.held = True
        yield
    finally:
        _mine.held = False
        os.close(fd)


def mark_alone(run: Run = run_tool) -> bool:
    """The file system gets a label of its own while the other disk is away: the early start tells by it
    that the two have gone separate ways, whatever their counters say. Once for each time alone."""
    code, said = run(["btrfs", "filesystem", "label", "/"], timeout=30)
    now = said.strip()
    if code != 0 or (now and alone_since()[:1] == [now]):
        return False
    new = f"kiboto-{os.urandom(4).hex()}"
    code, said = run(["btrfs", "filesystem", "label", "/", new], timeout=30)
    if code != 0:  # asked again at the next look
        logger.warning("[System disk] no label of its own while it is alone: %s", said.strip()[-200:])
        return False
    _put(ALONE, f"{new}\n{now}\n")
    return True


def alone_since() -> list[str]:
    """[the label it runs under since the other disk is away, the label both had]; [] when it never did."""
    return _read(ALONE).split("\n")[:2]


DISK_UNIT = "kiboto-system-disk"


def disk_busy(run: Run) -> bool:
    """A service that can't be inspected is not safe to overlap with a reset or a disk job."""
    return run(["systemctl", "is-active", DISK_UNIT], timeout=30)[1].strip() not in ("inactive", "failed")


def stop(why: str, sentence: str) -> SaidError:
    """A step that did not work, worded by the page (srv.sysdisk_stop_<why>)."""
    return SaidError(sentence, f"sysdisk_stop_{why}")


def must(run: Run, cmd: list[str], why: str, sentence: str, timeout: float = 300) -> str:
    code, said = run(cmd, timeout=timeout)
    if code != 0:
        logger.warning("[System disk] %s: %s", " ".join(cmd[:3]), said.strip()[-400:])
        raise stop(why, sentence)
    return said


# --- root's note ----------------------------------------------------------------------------------


def state() -> dict[str, Any]:
    data = read_json(STATE, {})
    return data if isinstance(data, dict) else {}


def save(**fields: Any) -> dict[str, Any]:
    """Root's note with these fields changed; None takes one out. One at a time over all of root's
    processes: apt's hook writes here too, while a job writes down its step."""
    os.makedirs(os.path.dirname(STATE), mode=0o755, exist_ok=True)
    fd = os.open(NOTE_LOCK, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        data = {k: v for k, v in {**state(), **fields}.items() if v is not None}
        atomic_write_json(STATE, data)
        os.chmod(STATE, 0o600)
        return data
    finally:
        os.close(fd)


def at_work(kind: str) -> str:
    """For the machine's own screen: the disk that is being filled ("add"), emptied ("remove") or
    moved to ("move") now, "" when none is."""
    job = state().get("job") or {}
    if job.get("kind") != kind or job.get("failed"):
        return ""
    return str(job.get("model") or job.get("id") or "a disk")


# --- fstab ----------------------------------------------------------------------------------------


def _is(line: str, at: str = "", kind: str = "") -> bool:
    part = line.split()
    if line.lstrip().startswith("#") or len(part) < 4:
        return False
    return (not at or part[1] == at) and (not kind or part[2] == kind)


def fstab_for_two(text: str, swaps: set[str]) -> str:
    """fstab for two disks: the start partition may be missing, and the swap partitions of the system
    disk (`swaps`, by file system id) are not used. The line as it was stays above each."""
    if WAS in text:
        return text
    out = []
    for line in text.splitlines():
        if _is(line, at=boot_environments.ESP):
            part = line.split()
            opts = part[3].split(",")
            part[3] = ",".join([*opts, *(o for o in MAY_MISS if o not in opts)])
            out += [WAS + line, " ".join(part)]
        elif _is(line, kind="swap") and line.split()[0].removeprefix("UUID=") in swaps:
            out.append(WAS + line)
        else:
            out.append(line)
    return "\n".join(out) + "\n"


def fstab_for_one(text: str, here: set[str]) -> str:
    """fstab as it was before the second disk. A line comes back only when its file system is still
    there (`here`): the disk that stays may be the second one, which has no swap partition."""
    out: list[str] = []
    lines = iter(text.splitlines())
    for line in lines:
        if not line.startswith(WAS):
            out.append(line)
            continue
        was = line.removeprefix(WAS)
        now = next(lines, "") if _is(was, at=boot_environments.ESP) else ""
        if was.split()[0].removeprefix("UUID=") in here:
            out.append(was)
        elif now:
            part = was.split()
            out.append(" ".join([now.split()[0], *part[1:]]))
    return "\n".join(out) + "\n"


def fstab_start_from(text: str, uuid: str) -> str:
    """fstab with the start partition `uuid` at /boot/efi."""
    out = []
    for line in text.splitlines():
        if _is(line, at=boot_environments.ESP):
            line = re.sub(r"^\S+", f"UUID={uuid}", line, count=1)
        out.append(line)
    return "\n".join(out) + "\n"


# --- putting it in place, and taking it out -------------------------------------------------------


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def _put(path: str, text: str, mode: int = 0o644) -> bool:
    """Writes a file whole; False when it held this already."""
    if _read(path) == text and os.path.exists(path):
        return False
    os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
    boot_environments._write(path, text, mode)
    return True


def _gone(path: str) -> bool:
    try:
        os.unlink(path)
    except FileNotFoundError:
        return False
    return True


def hook_text(prefix: str, data_dir: str) -> str:
    cur = os.path.join(prefix, "current")
    py = os.path.join(cur, "venv", "bin", "python")
    cmd = (
        f"if [ -x {py} ]; then cd {cur} && DATA_DIR={data_dir} timeout 300 {py} -m backend.services.system_disk_pair "
        f"same >/dev/null 2>&1; fi; true"
    )
    return (
        "// Written by Kiboto with a second system disk; goes with it: after packages changed, both\n"
        "// disks get the same start files.\n"
        f'DPkg::Post-Invoke {{ "{cmd}"; }};\n'
    )


def _start_files(run: Run, with_helper: bool) -> None:
    """Every kernel's start file built anew, and looked into: it must hold the helper, or not."""
    must(run, ["update-initramfs", "-u", "-k", "all"], "files", "The start files could not be built.", 900)
    name = HELPER.removeprefix("/etc/initramfs-tools/")
    checked = False
    for version in sorted(os.listdir("/lib/modules")):
        image = f"/boot/initrd.img-{version}"
        if not os.path.exists(image):
            continue
        said = must(run, ["lsinitramfs", image], "files", "The start files could not be read.", 120)
        checked = True
        if (name in said.split()) != with_helper:
            raise stop("files", "The start files could not be built.")
    if not checked:
        raise stop("files", "The start files could not be built.")


def _file_systems(run: Run, kind: str = "") -> set[str]:
    code, said = run(["lsblk", "-J", "-o", "NAME,FSTYPE,UUID"], timeout=30)
    try:
        rows = json.loads(said)["blockdevices"] if code == 0 else []
    except (ValueError, KeyError):
        rows = []
    found, left = set(), list(rows)
    while left:
        n = left.pop()
        left += n.get("children") or []
        if n.get("uuid") and (not kind or n.get("fstype") == kind):
            found.add(str(n["uuid"]))
    return found


def put_in_place(swaps: set[str], prefix: str, data_dir: str, run: Run = run_tool) -> None:
    """What a second disk needs, written before that disk is touched: a cut in between leaves a machine
    that starts as before, only a little more patient. Can be repeated."""
    if "resume_was" not in state():
        save(resume_was=_read(RESUME) if os.path.exists(RESUME) else False)
    changed = _put(HELPER, HELPER_TEXT, 0o755)
    changed = _put(RESUME, "RESUME=none\n") or changed
    if changed or not state().get("helper"):
        _start_files(run, with_helper=True)
        save(helper=True)
    _put(FSTAB, fstab_for_two(_read(FSTAB), swaps))
    _put(APT_HOOK, hook_text(prefix, data_dir))
    _put(MEMORY_UNIT, MEMORY_TEXT)
    run(["systemctl", "daemon-reload"], timeout=60)
    _put(ALONE_UNIT, ALONE_TEXT)
    must(run, ["systemctl", "daemon-reload"], "files", "The start files could not be built.", 60)
    must(run, ["systemctl", "enable", os.path.basename(ALONE_UNIT)], "files", "The start files could not be built.", 60)
    code, said = run(["systemctl", "enable", "--now", os.path.basename(MEMORY_UNIT)], timeout=60)
    if code != 0:
        logger.warning("[System disk] no compressed memory for swap: %s", said.strip()[-300:])
    for uuid in swaps:  # after its stand-in is there; too little memory for that now: at the next start
        path = os.path.realpath(f"/dev/disk/by-uuid/{uuid}")
        if os.path.basename(path) in _read("/proc/swaps"):
            run(["swapoff", path], timeout=300)


def take_out(keep_helper: bool = False, run: Run = run_tool) -> None:
    """The machine as it was with one disk. `keep_helper`: the other disk was gone and not erased. Should
    it ever come back, the helper leaves it out; without it the start would wait for a disk pair."""
    here = _file_systems(run)
    if not here:
        raise stop("read", "The system disk could not be read.")
    _put(FSTAB, fstab_for_one(_read(FSTAB), here))
    _gone(APT_HOOK)
    swap = any(_is(line, kind="swap") for line in _read(FSTAB).splitlines())
    run(["systemctl", "daemon-reload"], timeout=60)
    if swap:
        run(["swapon", "-a"], timeout=60)
        run(["systemctl", "disable", "--now", os.path.basename(MEMORY_UNIT)], timeout=120)
        _gone(MEMORY_UNIT)
        run(["systemctl", "daemon-reload"], timeout=60)
    if keep_helper:
        return
    if os.path.exists(ALONE_UNIT):
        run(["systemctl", "disable", os.path.basename(ALONE_UNIT)], timeout=60)
        _gone(ALONE_UNIT)
        run(["systemctl", "daemon-reload"], timeout=60)
    _gone(ALONE)
    was = state().get("resume_was")
    if was and any(u in str(was) for u in here):
        _put(RESUME, str(was))
    elif was is False:
        _gone(RESUME)
    _gone(HELPER)
    _start_files(run, with_helper=False)
    save(helper=None, resume_was=None)


# --- the start partitions -------------------------------------------------------------------------


@dataclass
class Part:
    """A start partition: on which disk, and its ids."""

    dev: str
    disk: str
    number: int
    partuuid: str
    uuid: str
    size: int


def start_parts(run: Run = run_tool) -> list[Part]:
    """Every EFI start partition, as udev knows them."""
    code, said = run(
        ["lsblk", "-J", "-b", "-o", "NAME,TYPE,PKNAME,PARTTYPE,PARTUUID,UUID,FSTYPE,SIZE,PARTN"], timeout=30
    )
    try:
        rows = json.loads(said)["blockdevices"] if code == 0 else []
    except (ValueError, KeyError):
        rows = []
    out = []
    for row in rows:
        for n in row.get("children") or []:
            if str(n.get("parttype") or "").upper() == ESP_TYPE:
                out.append(
                    Part(
                        dev=str(n["name"]),
                        disk=str(row["name"]),
                        number=int(n.get("partn") or 0),
                        partuuid=str(n.get("partuuid") or "").lower(),
                        uuid=str(n.get("uuid") or ""),
                        size=int(n.get("size") or 0),
                    )
                )
    return out


def mounted_start(parts: list[Part], mounts: str | None = None) -> Part | None:
    """The start partition that is at /boot/efi now."""
    text = boot_environments._read_proc_mounts() if mounts is None else mounts
    for line in text.splitlines():
        part = line.split()
        if len(part) > 2 and part[1] == boot_environments.ESP and part[2] == "vfat":
            dev = os.path.basename(os.path.realpath(part[0]))
            return next((p for p in parts if p.dev == dev), None)
    return None


def _new_volume_id(fd: int) -> None:
    """A copied FAT file system gets an id of its own (both would be the same disk to udev)."""
    fresh = os.urandom(4)
    for sector in (0, 6 * 512):  # the boot sector, and FAT32's copy of it
        head = os.pread(fd, 512, sector)
        if head[82:87] == b"FAT32":
            offset = sector + 67
        elif sector == 0 and head[54:58] == b"FAT1":
            offset = 39
        elif sector == 0:
            raise stop("start", "The start partition could not be read.")
        else:
            continue
        if os.pwrite(fd, fresh, offset) != len(fresh):
            raise stop("start", "The start files could not be copied.")


def copy_start_part(to: str, run: Run = run_tool) -> None:
    """The start partition copied block by block onto the new disk's (`to`, by the id Kiboto gave it):
    Debian brings no program that makes a FAT file system."""
    here = mounted_start(start_parts(run))
    if here is None:
        raise stop("start", "The start partition is not there.")
    esp = boot_environments.ESP
    must(run, ["mount", "-o", "remount,ro", esp], "start", "The start partition is in use.", 60)
    try:
        with open(f"/dev/{here.dev}", "rb", buffering=0) as src:
            dst = os.open(by_id(to), os.O_RDWR | os.O_EXCL | os.O_CLOEXEC)
            try:
                left = here.size
                while left > 0:
                    piece = src.read(min(4 * 1024 * 1024, left))
                    if not piece:
                        raise stop("start", "The start partition could not be read.")
                    left -= len(piece)
                    while piece:
                        done = os.write(dst, piece)
                        if done <= 0:
                            raise stop("start", "The start files could not be copied.")
                        piece = piece[done:]
                _new_volume_id(dst)
                os.fsync(dst)
            finally:
                os.close(dst)
    except OSError as e:
        logger.warning("[System disk] the start partition was not copied: %s", e)
        raise stop("start", "The start files could not be copied.") from e
    finally:
        must(run, ["mount", "-o", "remount,rw", esp], "start", "The start partition is in use.", 60)
    run(["udevadm", "trigger", "--settle", os.path.realpath(by_id(to))], timeout=60)


@contextlib.contextmanager
def _other(part: Part, run: Run) -> Iterator[str]:
    os.makedirs(OTHER, mode=0o700, exist_ok=True)
    if os.path.ismount(OTHER):
        raise stop("start", "The start partition is in use.")
    must(
        run,
        ["mount", "-t", "vfat", "-o", "umask=0077,nosuid,nodev,noexec", by_id(part.partuuid), OTHER],
        "start",
        "The other start partition can't be opened.",
        60,
    )
    try:
        yield OTHER
    finally:
        must(run, ["umount", OTHER], "start", "The other start partition can't be closed.", 60)


def _tree(top: str) -> dict[str, bool]:
    """What is under `top`, by its path there: True for a folder."""
    out: dict[str, bool] = {}

    def unreadable(error: OSError) -> None:
        # An incomplete directory listing must never become a deletion list.
        raise error

    for at, folders, files in os.walk(top, onerror=unreadable):
        for name in folders + files:
            path = os.path.join(at, name)
            mode = os.lstat(path).st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise stop("start", "The start files could not be read.")
            out[os.path.relpath(path, top)] = stat.S_ISDIR(mode)
    return out


def make_same(src: str, dst: str) -> int:
    """`dst` gets the files of `src`, and nothing else stays there: how many changed. A new file is
    written whole beside the old one, then takes its name: a cut leaves one of the two."""
    changed = 0
    have, want = _tree(dst), {p: d for p, d in _tree(src).items() if p not in KEEP_APART}
    for path in sorted(want):
        a, b = os.path.join(src, path), os.path.join(dst, path)
        if want[path]:
            os.makedirs(b, exist_ok=True)
        elif not (path in have and not have[path] and filecmp.cmp(a, b, shallow=False)):
            part = b + ".kiboto-new"
            shutil.copyfile(a, part)
            with open(part, "rb") as f:
                os.fsync(f.fileno())
            os.replace(part, b)
            changed += 1
    for path in sorted(set(have) - set(want), reverse=True):  # what is inside a folder before the folder
        gone = os.path.join(dst, path)
        (os.rmdir if have[path] else os.unlink)(gone)
        changed += 1
    return changed


_ENTRY = re.compile(r"^Boot([0-9A-Fa-f]{4})\*?\s+(.*)$", re.M)


def _entries(run: Run) -> tuple[dict[str, str], list[str]]:
    """The firmware's start entries (number: its line), and their order."""
    code, said = run(["efibootmgr", "-v"], timeout=30)
    if code != 0:
        return {}, []
    order = re.search(r"^BootOrder:\s*(\S+)", said, re.M)
    return dict(_ENTRY.findall(said)), order.group(1).split(",") if order else []


def loader(esp: str) -> str:
    """The start program on a start partition, as the firmware names it."""
    folder = os.path.join(esp, "EFI", "debian")
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return ""
    for begin in ("shim", "grub"):
        for name in names:
            if re.fullmatch(begin + r"(x64|aa64)\.efi", name.lower()):
                return f"\\EFI\\debian\\{name}"
    return ""


def keep_entries(parts: list[Part], esp: str, run: Run = run_tool) -> int:
    """The firmware has an entry for each of these start partitions; one that is missing (some firmware
    forgets a disk that was away once) is made again, last in the order. How many were made."""
    file = loader(esp)
    if not file:
        raise stop("start", "The start files could not be read.")
    made = 0
    for part in parts:
        have, order = _entries(run)
        if not have or not order:
            raise stop("start", "The firmware's start order could not be read.")
        existing = [key for key, line in have.items() if part.partuuid in line.lower()]
        if any(key in order for key in existing):
            continue
        cmd = ["efibootmgr", "--quiet", "--create-only", "--disk", f"/dev/{part.disk}", "--part", str(part.number)]
        if not existing:
            must(
                run,
                [*cmd, "--label", LABEL, "--loader", file],
                "start",
                "The firmware did not accept the new start entry.",
                60,
            )
            current, _ = _entries(run)
            existing = [key for key, line in current.items() if key not in have and part.partuuid in line.lower()]
        if len(existing) != 1:
            raise stop("start", "The firmware's start entry could not be identified.")
        expected = [*order, existing[0]]
        must(
            run,
            ["efibootmgr", "--quiet", "--bootorder", ",".join(expected)],
            "start",
            "The firmware did not accept the new start order.",
            60,
        )
        verified, actual = _entries(run)
        if actual != expected or part.partuuid not in verified.get(existing[0], "").lower():
            raise stop("start", "The firmware's start order could not be verified.")
        made += 1
    return made


def forget_entries(partuuid: str, run: Run = run_tool) -> None:
    """The firmware's entries for a start partition that is no longer Kiboto's go."""
    for number, line in _entries(run)[0].items():
        if partuuid and partuuid.lower() in line.lower():
            run(["efibootmgr", "--quiet", "--delete-bootnum", "--bootnum", number], timeout=60)


def _grub_version(run: Run) -> str:
    code, said = run(["dpkg-query", "-W", "-f=${Version}", "grub-pc-bin"], timeout=30)
    return said.strip() if code == 0 else ""


def same(disks: list[str], run: Run = run_tool) -> dict[str, Any]:
    """Every one of these disks (kernel names, the healthy ones) starts the same system. On EFI: the
    files of the start partition in use go to the others, each has its firmware entry, and when the one
    in use is gone another takes its place. On BIOS: GRUB is put on each again after a new version."""
    if not os.path.isdir(EFI):
        return _same_bios(disks, run)
    parts = [p for p in start_parts(run) if p.disk in disks]
    # Never mirror to an unknown, duplicate, or ambiguous EFI partition.
    if (
        sorted(part.disk for part in parts) != sorted(disks)
        or len({p.partuuid for p in parts}) != len(parts)
        or len({p.uuid.lower() for p in parts}) != len(parts)
        or any(not p.partuuid or not p.uuid or p.number < 1 for p in parts)
    ):
        raise stop("start", "The start partition is not there.")
    here = mounted_start(parts)
    esp = boot_environments.ESP
    switched = False
    if here is None:
        if not parts:
            raise stop("start", "The start partition is not there.")
        here, switched = parts[0], True
        run(["umount", esp], timeout=60)  # one of a disk that is gone may still be there
        _put(FSTAB, fstab_start_from(_read(FSTAB), here.uuid))
        run(["systemctl", "daemon-reload"], timeout=60)
        must(run, ["mount", esp], "start", "The other start partition can't be opened.", 60)
        if mounted_start(parts) != here:
            raise stop("start", "The other start partition could not be identified.")
    if not loader(esp):
        raise stop("start", "The start files could not be read.")
    changed = 0
    for part in parts:
        if part.disk != here.disk:  # a second one on the same disk is not Kiboto's
            with _other(part, run) as other:
                try:
                    changed += make_same(esp, other)
                except OSError as e:
                    logger.warning("[System disk] the start files of %s: %s", part.disk, e)
                    raise stop("start", "The start files could not be copied.") from e
    return {"changed": changed, "entries": keep_entries(parts, esp, run), "switched": switched}


def forget_grub(serial: str) -> None:
    """This disk was erased or emptied: the start program on it is gone, whatever was noted."""
    done = dict(state().get("grub") or {})
    if done.pop(serial, None) is not None:
        save(grub=done or None)


def _same_bios(disks: list[str], run: Run) -> dict[str, Any]:
    version = _grub_version(run)
    done = dict(state().get("grub") or {})
    changed = 0
    for disk in disks:
        code, serial = run(["lsblk", "-dno", "SERIAL", f"/dev/{disk}"], timeout=30)
        key = serial.strip() if code == 0 else ""
        if key and done.get(key) == version:
            continue
        must(
            run,
            ["grub-install", "--target=i386-pc", "--recheck", f"/dev/{disk}"],
            "start",
            "The start program could not be put on the disk.",
        )
        if key:
            done[key] = version
        changed += 1
    if changed:
        save(grub=done)
    return {"changed": changed, "entries": 0, "switched": False}
