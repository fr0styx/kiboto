"""Light machines (LXC system containers), the part that runs as root: in the host door on Kiboto
OS (operations lxc.*), in Kiboto itself in Companion, which has no door and runs as root, as
machines do there.

Every container is unprivileged (lxc_rules.idmap: a slice of account numbers of its own, written
down for the kiboto-lxc account and for root, who runs lxc-start, in /etc/subuid and /etc/subgid) and made only from an image the
signed list names (lxc_images). Root's own record of each one lives beside its LXC configuration in
lxcpath(), a folder only root may write: the web process's files are never read for a path here,
so delete can only remove the disk root made itself. On Kiboto OS the disk lives on a pool chosen
at creation, in the pool's own kind of space: a ZFS dataset, a Btrfs subvolume or a folder
(<pool>/lxc/<name>); in Companion, in Kiboto's data folder.

On Kiboto OS containers run in units of their own (systemd-run, kiboto-lxc-<name>), so a restart
of the door or of Kiboto never stops them; in Companion, lxc-start runs them in the background.
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import shutil
import stat
import tempfile
import threading
import time
from types import SimpleNamespace
from typing import Any

from backend import runtime
from backend.config import DATA_DIR, logger
from backend.services import lxc_disks, lxc_guest, lxc_images, lxc_options, lxc_rules
from backend.services.lxc_rules import Refused

OS_LXCPATH = "/var/lib/kiboto-lxc"  # root's, never the web process's data folder
RECORD = "kiboto.json"
UNIT = "kiboto-lxc-{}"
SUBUID, SUBGID = "/etc/subuid", "/etc/subgid"
LXC_NET_DEFAULTS = "/etc/default/lxc-net"
LXC_NET_TEXT = 'USE_LXC_BRIDGE="true"\n'
# Companion: Docker keeps /proc/sys read-only in Kiboto's container, so lxc-net's IPv6 part (it writes
# net.ipv6 switches there) is off; the light machines' private network is IPv4 with NAT.
LXC_NET_COMPANION_TEXT = 'USE_LXC_BRIDGE="true"\nLXC_IPV6_ENABLE="false"\n'
LXC_NET_SCRIPT = "/usr/libexec/lxc/lxc-net"
LXC_NET_COPY = "/run/kiboto-lxc-net"  # Companion's copy of lxc-net (companion_script)
IP_FORWARD = "/proc/sys/net/ipv4/ip_forward"
# Companion: where light machines' cgroups live (a sibling of Kiboto's own "kiboto", with a seat per
# machine that holds only lxc-start while it starts it), the clean proc and sysfs the kernel wants to see before a container
# with its own user namespace may mount its own, and the per-interface IPv6 switches LXC sets on the
# host side of each machine's link. Proven in a container with Kiboto's settings (21 Dec 2026).
LXC_CGROUP = "kiboto-lxc"
CLEAN_MOUNTS = "/run/kiboto-lxc"
IPV6_CONF = "/proc/sys/net/ipv6/conf"
# Companion's containers: cgroups below lxc-start's own (LXC as root otherwise climbs to the cgroup
# of process 1, Kiboto's, which holds Kiboto and so cannot hand controllers down) and a read-only
# /sys (Docker's sysfs is read-only, so a writable one is refused in a user namespace).
COMPANION_LINES = "lxc.cgroup.relative = 1\nlxc.mount.auto =\nlxc.mount.auto = proc:mixed sys:ro cgroup:mixed\n"
_FORWARD_ON = "echo 1 > " + IP_FORWARD
CGROUP = "/sys/fs/cgroup"
MOUNTINFO = "/proc/self/mountinfo"
NET_DIR = "/sys/class/net"
STOP_WAIT = 60
SHARES = "shares"  # in the machine's own folder (root's): where its unit binds each shared folder root holds
START_WAIT = 30.0  # seconds the held shared folders wait for the unit to check them and start lxc-start
APPARMOR_ON = "/sys/module/apparmor/parameters/enabled"
STATES = ("running", "stopped", "starting", "stopping", "aborting", "freezing", "frozen", "thawed")


def _run(cmd: list[str], timeout: float = 120, **_ignored: Any) -> Any:
    """Starts a program through host_basics.run, the door's own runner (ADR 0006): this module
    starts none itself. Its answer is the program's output, else its error text. It always
    captures text, so a caller's capture_output and text (lxc_images.verify) change nothing."""
    from backend.services import host_basics

    rc, text = host_basics.run(cmd, timeout)
    return SimpleNamespace(returncode=rc, stdout=text, stderr="")


def _must(cmd: list[str], timeout: float, what: str) -> Any:
    done = _run(cmd, timeout)
    if done.returncode != 0:
        text = ((done.stderr or "") + (done.stdout or "")).strip()
        if what == "lxc-start":
            # The last lines are generic instructions about foreground mode and logging.
            # Keep the cause at the front, within the API's 300-character error limit.
            text = text[:280]
        raise RuntimeError(f"{what} failed: {text[-300:]}")
    return done


def companion() -> bool:
    return not runtime.managed_host()


def lxcpath() -> str:
    return os.path.join(DATA_DIR, "lxc") if companion() else OS_LXCPATH


def _inside(base: str, name: str) -> str:
    """base/<name> for a machine's name, which lxc_rules allows only as letters, digits and inner
    dashes; checked again here that the path stays inside base (code scanning follows this form)."""
    root = os.path.normpath(base)
    path = os.path.normpath(os.path.join(root, lxc_rules.check_name(name)))
    if not path.startswith(root + os.sep):
        raise Refused("That is not a light machine's name.")
    return path


def _dir_of(name: str) -> str:
    return _inside(lxcpath(), name)


def _real_dir(path: str) -> bool:
    """A folder that is itself, not a link to one."""
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _make_dir(path: str, mode: int = 0o711) -> None:
    """A folder made by root, or the one there when it is a real folder (never through a link)."""
    with contextlib.suppress(FileExistsError):
        os.mkdir(path, mode)
    if not _real_dir(path) or os.path.realpath(path) != path:
        raise Refused(f"{path} is not a plain folder.")


# --- root's records -----------------------------------------------------------------------------


def read_record(name: str) -> dict[str, Any] | None:
    from backend.fsutil import read_small_file

    raw = read_small_file(os.path.join(_dir_of(name), RECORD), 256 * 1024)
    try:
        rec = json.loads(raw) if raw is not None else None
    except ValueError:
        return None
    ok = isinstance(rec, dict) and isinstance(rec.get("spec"), dict) and rec["spec"].get("name") == name
    return rec if ok else None


def _write_record(rec: dict[str, Any]) -> None:
    from backend.fsutil import atomic_write_text

    atomic_write_text(os.path.join(_dir_of(rec["spec"]["name"]), RECORD), json.dumps(rec, indent=1), 0o600)


def records() -> list[dict[str, Any]]:
    try:
        names = sorted(os.listdir(lxcpath()))
    except OSError:
        return []
    return [rec for n in names if lxc_rules.NAME.fullmatch(n) and (rec := read_record(n))]


# --- what the machine needs once ----------------------------------------------------------------


def _text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


_ACCOUNT_LOCK = threading.Lock()


def companion_records() -> list[dict[str, Any]]:
    """Authoritative inventory for an update. Unlike the UI list, never skip an unreadable disk."""
    path = lxcpath()
    if os.path.realpath(path) != path:
        raise lxc_rules.DiskSafety("The light machines folder is a link.", "lxc_mount")
    try:
        names = os.listdir(path)
    except FileNotFoundError:
        return []
    saved: list[dict[str, Any]] = []
    slots: set[int] = set()
    for name in sorted(names):
        if not lxc_rules.NAME.fullmatch(name):
            continue
        folder = _dir_of(name)
        disk = os.path.join(folder, "rootfs")
        rec = read_record(name) if _real_dir(folder) else None
        if not rec or not isinstance(rec.get("disk"), dict) or rec["disk"].get("rootfs") != disk or not _real_dir(disk):
            raise lxc_rules.DiskSafety(
                f"Cannot verify the saved disk for {name}. Check its data mount. The disk was not changed.",
                "lxc_disk",
                name=name,
            )
        if "id_base" not in rec or "id_index" not in rec:
            raise lxc_rules.DiskSafety(f"The saved account numbers for {name} are missing. Its disk is unchanged.")
        try:
            lxc_rules.idmap(rec["id_base"], rec["id_index"])
        except Refused as exc:
            raise lxc_rules.DiskSafety(str(exc)) from exc
        if rec["id_index"] in slots or (saved and saved[0]["id_base"] != rec["id_base"]):
            raise lxc_rules.DiskSafety(
                "The saved light machines have conflicting account numbers. Their disks are unchanged."
            )
        slots.add(rec["id_index"])
        saved.append(rec)
    return saved


def companion_ids(*, creating: bool = False) -> int | None:
    """Companion keeps the disks and root's records across replacement, but gets a new /etc.
    Restore the original allocation before either a start or a new allocation. Never chown a disk."""
    from backend.fsutil import atomic_write_text

    with _ACCOUNT_LOCK:
        saved = companion_records()
        if not saved:
            if not creating:
                return None
            _ensure_user()
            return id_base()
        base = saved[0]["id_base"]
        # Validate both files before writing either. A retry can finish a partial write.
        _ensure_user()
        files = [(path, _text(path)) for path in (SUBUID, SUBGID)]
        changes = [(path, old, lxc_rules.restore_range(old, base)) for path, old in files]
        for path, old, new in changes:
            if old != new:
                atomic_write_text(path, new, 0o644)
        return base


def id_base() -> int:
    """The kiboto-lxc account's range of numbers, written down in both files the first time, and
    the same range for root: lxc-start runs as root, and newuidmap maps a container's users only
    into a range written down for the account that asks. Root's line is added when it is missing
    (a range written before root's was)."""
    from backend.fsutil import atomic_write_text

    texts = [_text(SUBUID), _text(SUBGID)]
    found = [lxc_rules.own_range(t) for t in texts]
    if found[0] != found[1]:
        raise Refused("The kiboto-lxc account has different ranges in /etc/subuid and /etc/subgid.")
    mine, want = found[0], lxc_rules.SLICE * lxc_rules.SLICES
    base = mine[0] if mine else lxc_rules.free_base(*texts)
    for path, text in zip((SUBUID, SUBGID), texts, strict=True):
        add = "" if mine else f"{lxc_rules.LXC_USER}:{base}:{want}\n"
        if not lxc_rules.covers(text, "root", base, want):
            add += f"root:{base}:{want}\n"
        if add:
            atomic_write_text(path, text + ("" if not text or text.endswith("\n") else "\n") + add, 0o644)
    return base


def _ensure_user() -> None:
    import pwd

    try:
        pwd.getpwnam(lxc_rules.LXC_USER)
    except KeyError:
        cmd = ["useradd", "--system", "--no-create-home", "--home-dir", "/nonexistent"]
        _must([*cmd, "--shell", "/usr/sbin/nologin", lxc_rules.LXC_USER], 30, "useradd")


def companion_script(text: str) -> str:
    """lxc-net as Companion runs it. The script always writes 1 to ip_forward, and that write stops it
    in Kiboto's container (/proc/sys is read-only there) even though forwarding is already on in the
    container's own network: the copy writes it only when it is off. Everything else is LXC's own."""
    return text.replace(_FORWARD_ON, f'[ "$(cat {IP_FORWARD})" = 1 ] || {_FORWARD_ON}', 1)


def ensure_nat() -> None:
    """LXC's private network (lxcbr0, lxc-net) is up: on Kiboto OS as its service, in Companion by
    its own script (companion_script)."""
    from backend.fsutil import atomic_write_text

    want = LXC_NET_COMPANION_TEXT if companion() else LXC_NET_TEXT
    changed = _text(LXC_NET_DEFAULTS) != want
    if changed:
        atomic_write_text(LXC_NET_DEFAULTS, want, 0o644)
    if not changed and os.path.isdir(os.path.join(NET_DIR, lxc_rules.NAT_BRIDGE)):
        return
    if companion():
        if _text(IP_FORWARD).strip() == "0":
            raise Refused(
                "Kiboto's container has IP forwarding off, so light machines on the private network "
                "could not reach the internet. Pick a bridge to your home network for this machine instead."
            )
        atomic_write_text(LXC_NET_COPY, companion_script(_text(LXC_NET_SCRIPT)), 0o700)
        _must(["sh", LXC_NET_COPY, "start"], 60, "lxc-net")
        return
    _must(["systemctl", "enable", "--now", "lxc-net.service"], 60, "lxc-net")
    if changed:
        _must(["systemctl", "restart", "lxc-net.service"], 60, "lxc-net")


def fresh_seat(name: str) -> str:
    """The cgroup lxc-start runs from for this machine (Companion), emptied first. LXC makes the
    machine's cgroups below it and turns its controllers on, after which cgroup v2 takes no process
    into it again (a second start failed with "I/O error"); so each machine has a seat of its own,
    and a stopped machine's is taken down (LXC leaves empty cgroups behind) and made anew."""
    seat = _inside(os.path.join(CGROUP, LXC_CGROUP), name)
    os.makedirs(os.path.dirname(seat), exist_ok=True)
    with open(os.path.join(CGROUP, LXC_CGROUP, "cgroup.subtree_control"), "w", encoding="ascii") as f:
        f.write("+cpu +memory +pids")  # handed on to the seats: LXC turns them on only from the seat down
    if os.path.isdir(seat):
        for root, _dirs, _files in os.walk(seat, topdown=False):
            try:
                os.rmdir(root)
            except OSError as e:
                raise RuntimeError(
                    f"lxc-start failed: something of {name} is still running in {root} ({e.strerror})."
                ) from e
    os.makedirs(seat)
    return seat


def drop_seat(name: str) -> None:
    """A deleted machine's empty seat goes too; one that cannot be taken down stays, harmless."""
    seat = _inside(os.path.join(CGROUP, LXC_CGROUP), name)
    for root, _dirs, _files in os.walk(seat, topdown=False):
        try:
            os.rmdir(root)
        except OSError:
            return


def _mounted_at(where: str) -> bool:
    return any(len(p) > 4 and p[4] == where for p in (r.split() for r in _text(MOUNTINFO).splitlines()))


def companion_room() -> None:
    """What a container with its own user namespace needs inside Kiboto's container before
    lxc-start: its cgroup folder beside Kiboto's; a proc and a sysfs of Kiboto's own that nothing
    is mounted over (Docker hides parts of /proc and /sys, and the kernel lets a user namespace
    mount its own only when a whole one is already visible); and the IPv6 switches of the host
    side's interfaces writable (/proc/sys is read-only, and LXC turns IPv6 link-local addresses off
    on each machine's link). These are Kiboto's own container's: its network and its processes."""
    os.makedirs(os.path.join(CGROUP, LXC_CGROUP), exist_ok=True)
    for kind, opts in (("proc", "nosuid,nodev,noexec"), ("sysfs", "")):
        where = os.path.join(CLEAN_MOUNTS, "proc" if kind == "proc" else "sys")
        if _mounted_at(where):
            continue
        os.makedirs(where, exist_ok=True)
        _must(["mount", "-t", kind, *(["-o", opts] if opts else []), kind, where], 30, f"mounting a clean {kind}")
    if os.path.isdir(IPV6_CONF) and not os.access(IPV6_CONF, os.W_OK) and not _mounted_at(IPV6_CONF):
        _must(["mount", "--bind", IPV6_CONF, IPV6_CONF], 30, "IPv6 switches")
        _must(["mount", "-o", "remount,bind,rw", IPV6_CONF], 30, "IPv6 switches")


def companion_cgroup() -> None:
    """In Companion, Kiboto's own cgroup namespace handed down to LXC: writable, Kiboto's own
    processes moved into a child (cgroup v2 lets only an empty group hand controllers down), and
    cpu, memory and pids handed down. Only what lies in Kiboto's own namespace changes."""
    cgroup = CGROUP
    if not os.access(cgroup, os.W_OK):
        _must(["mount", "-o", "remount,rw", cgroup], 30, "remounting the cgroup folder")
    own = os.path.join(cgroup, "kiboto")
    with contextlib.suppress(FileExistsError):
        os.mkdir(own)
    for pid in _text(os.path.join(cgroup, "cgroup.procs")).split():
        with contextlib.suppress(OSError), open(os.path.join(own, "cgroup.procs"), "w", encoding="ascii") as f:
            f.write(pid)  # a process that ended meanwhile is left out
    with open(os.path.join(cgroup, "cgroup.subtree_control"), "w", encoding="ascii") as f:
        f.write("+cpu +memory +pids")


def prepare() -> int:
    """Everything a container needs on this machine, done once; returns the account range's base."""
    _make_dir(lxcpath(), 0o711)
    os.chmod(lxcpath(), 0o711)  # the containers' own root reaches its disk's folder, nothing more
    if companion():
        base = companion_ids(creating=True)
        assert base is not None
        companion_cgroup()
        return base
    _ensure_user()
    return id_base()


# --- where the disk lives -----------------------------------------------------------------------


def _mount_of(path: str) -> tuple[str, str] | None:
    """(file system, source) of the mount at exactly `path`."""
    found = None
    for raw in _text(MOUNTINFO).splitlines():
        left, _, right = raw.partition(" - ")
        parts, rparts = left.split(), right.split()
        if len(parts) > 4 and len(rparts) > 1 and parts[4].replace("\\040", " ") == path:
            found = (rparts[0], rparts[1])
    return found


def check_pool(pool: Any) -> str:
    """A pool's folder: its real path (no link on the way), inside the storage folders, a mount."""
    from backend.fsutil import in_storage

    ok = isinstance(pool, str) and pool.startswith("/") and os.path.normpath(pool) == pool
    if not ok or in_storage(pool) != pool or _mount_of(pool) is None:
        raise Refused("Pick a pool for the light machine's disk.")
    return pool


def _zfs_mountpoint(dataset: str) -> str:
    return _must(["zfs", "get", "-H", "-o", "value", "mountpoint", dataset], 30, "zfs get").stdout.strip()


_TOP_LOCK = threading.Lock()  # two makes at once on a pool with no <pool>/lxc yet: one makes it, one waits
TOP_WAIT = 10.0  # seconds a <pool>/lxc another program made a moment ago has to show up mounted


def _zfs_top(pool: str, source: str) -> str:
    """<pool>/lxc, the dataset each light machine's own is made in: made once, whoever asks first
    (exists-or-create under a lock; zfs's "already exists" is success, its mount then awaited), and
    refused when it is a folder of its own. Returns its dataset."""
    top, top_ds = os.path.join(pool, "lxc"), f"{source}/lxc"
    with _TOP_LOCK:
        if not os.path.lexists(top):
            done = _run(["zfs", "create", top_ds], 60)
            said = ((done.stderr or "") + (done.stdout or "")).strip()
            if done.returncode != 0 and "already exists" not in said:
                raise RuntimeError(f"zfs create failed: {said[-300:]}")
            deadline = time.monotonic() + (TOP_WAIT if done.returncode else 0)  # zfs mounts its own at once
            while _mount_of(top) != ("zfs", top_ds) and time.monotonic() < deadline:
                time.sleep(0.2)
        if _mount_of(top) != ("zfs", top_ds) or _zfs_mountpoint(top_ds) != top:
            raise Refused(f"{top} is a folder of its own, not Kiboto's place for light machines.")
    return top_ds


def _zfs_disk(name: str, pool: str, source: str) -> dict[str, str]:
    rootfs = os.path.join(pool, "lxc", name)
    top_ds = _zfs_top(pool, source)
    ds = f"{top_ds}/{name}"
    _must(["zfs", "create", ds], 60, "zfs create")
    if _zfs_mountpoint(ds) != rootfs:
        _run(["zfs", "destroy", ds], 60)
        raise Refused("The light machine's dataset did not land where Kiboto put it.")
    return {"rootfs": rootfs, "backing": "zfs", "dataset": ds}


def make_disk(name: str, pool: str) -> dict[str, str]:
    """The new container's empty disk: {"rootfs", "backing", "dataset"}. In Companion, a folder in
    Kiboto's data folder (pool ""); on Kiboto OS, in the pool's own kind of space."""
    if companion():
        rootfs = os.path.join(_dir_of(name), "rootfs")
        _make_dir(rootfs, 0o711)
        lxc_disks.no_handed_down(rootfs)
        return {"rootfs": rootfs, "backing": "dir", "dataset": ""}
    pool = check_pool(pool)
    rootfs = os.path.join(pool, "lxc", name)
    if os.path.lexists(rootfs):
        raise Refused(f"A disk named {name} is already on that pool (kept from before): choose another name.")
    fs, source = _mount_of(pool) or ("", "")
    if fs == "zfs":
        return _zfs_disk(name, pool, source)
    _make_dir(os.path.join(pool, "lxc"), 0o711)
    if fs == "btrfs":
        _must(["btrfs", "subvolume", "create", rootfs], 60, "btrfs subvolume create")
        return {"rootfs": rootfs, "backing": "btrfs", "dataset": ""}
    _make_dir(rootfs, 0o711)
    lxc_disks.no_handed_down(rootfs)  # what the pool's folder hands down is a host number the machine lacks
    return {"rootfs": rootfs, "backing": "dir", "dataset": ""}


SUBVOLUME_INO = 256  # the inode number of the top folder of every Btrfs subvolume


def _lstat(path: str) -> Any:
    return os.lstat(path)


def _nested_subvolumes(top: str) -> list[str]:
    """The Btrfs subvolumes inside the subvolume `top` (Docker inside makes them), deepest first.
    Only real folders are walked, never a link; anything else mounted inside is refused."""
    found: list[str] = []
    todo = [(top, _lstat(top).st_dev)]
    while todo:
        path, dev = todo.pop()
        with os.scandir(path) as entries:
            folders = [e.path for e in entries if e.is_dir(follow_symlinks=False)]
        for sub in folders:
            st = _lstat(sub)
            if not stat.S_ISDIR(st.st_mode):
                continue
            if st.st_dev != dev:  # another file system's folder: a subvolume, or something mounted
                if st.st_ino != SUBVOLUME_INO or _mount_of(sub) is not None:
                    raise Refused(f"Something is mounted inside the light machine's disk ({sub}).")
                found.append(sub)
            todo.append((sub, st.st_dev))
    return sorted(found, key=lambda p: p.count("/"), reverse=True)


def _drop_subvolume(rootfs: str) -> None:
    """The light machine's subvolume and the ones made inside it, the deepest first (a subvolume
    with another inside can't be deleted)."""
    if not _real_dir(rootfs) or os.path.realpath(rootfs) != rootfs:
        raise Refused(f"{rootfs} is not a plain folder.")
    for sub in [*_nested_subvolumes(rootfs), rootfs]:
        _must(["btrfs", "subvolume", "delete", sub], 600, "btrfs subvolume delete")


def drop_disk(disk: dict[str, Any], name: str) -> None:
    """Removes the disk root made for `name`, as its record says, nothing else."""
    rootfs, backing = str(disk.get("rootfs") or ""), disk.get("backing")
    if not (rootfs.endswith(f"/lxc/{name}") or rootfs.endswith(f"/lxc/{name}/rootfs")):
        raise Refused("That disk is not the light machine's own.")
    if backing == "zfs":
        ds = str(disk.get("dataset") or "")
        if not ds.endswith(f"/lxc/{name}"):
            raise Refused("That dataset is not the light machine's own.")
        _must(["zfs", "destroy", "-r", ds], 600, "zfs destroy")
    elif backing == "btrfs":
        _drop_subvolume(rootfs)
    elif _real_dir(rootfs) and os.path.realpath(rootfs) == rootfs:
        shutil.rmtree(rootfs)


# --- the configuration --------------------------------------------------------------------------


def _bridges() -> list[str]:
    from backend.services import vm_net

    return vm_net.bridges_in(vm_net.OWN_NET_DIR)


def _placed(rec: dict[str, Any], link: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """What root made for the machine that its configuration names: the bridges of its interfaces
    (the first is `link`), its extra disks (as mount lines spell them) and `extra` (devices, seccomp)."""
    nics = lxc_options.nic_list(rec["spec"])
    links = [link] + [lxc_rules.link_for(n["network"], _bridges())[0] for n in nics[1:]]
    disks = {did: lxc_rules.fstab_path(p["path"]) for did, p in (rec.get("extra") or {}).items()}
    return {"links": links, "disks": disks, **(extra or {})}


def config_text(rec: dict[str, Any], link: str, extra: dict[str, Any] | None = None) -> str:
    """On Kiboto OS with LXC's generated AppArmor profile (lxc_rules.build_config); Companion's
    containers keep LXC's own choice: there Kiboto itself runs in a container, unconfined."""
    disk, base, index = rec["disk"], int(rec["id_base"]), int(rec["id_index"])
    placed = _placed(rec, link, extra)
    text = lxc_rules.build_config(
        rec["spec"], disk["rootfs"], base, index, link, apparmor=not companion(), placed=placed
    )
    return text + COMPANION_LINES if companion() else text


def write_config(rec: dict[str, Any], link: str, extra: dict[str, Any] | None = None) -> None:
    from backend.fsutil import atomic_write_text

    folder = _dir_of(rec["spec"]["name"])
    extra = {"seccomp": lxc_disks.write_seccomp(folder, rec["spec"]), **(extra or {})}
    atomic_write_text(os.path.join(folder, "config"), config_text(rec, link, extra), 0o640)


_SLICES_LOCK = threading.Lock()
_RESERVED: set[int] = set()  # the slices of makes under way whose record is not written yet


def _reserve_index() -> int:
    """A free slice of account numbers, held for this make from now until it ends (its record is
    written by then, or it failed and the slice is free again): two makes at once, in the door's
    threads, never get the same one."""
    with _SLICES_LOCK:
        used = {r.get("id_index") for r in records()} | _RESERVED
        for i in range(lxc_rules.SLICES):
            if i not in used:
                _RESERVED.add(i)
                return i
    raise Refused(f"Up to {lxc_rules.SLICES} light machines fit on one NAS.")


def _release_index(index: int) -> None:
    with _SLICES_LOCK:
        _RESERVED.discard(index)


def _shares_ok(spec: dict[str, Any]) -> None:
    """Each shared folder is a real folder inside the storage folders (root checks again what the
    web process checked against the person's own access), and none is inside an encrypted folder
    (encrypted_places: the web process's register can only make this stricter)."""
    from backend import encrypted_places
    from backend.fsutil import in_storage

    for s in spec["shares"]:
        if in_storage(s["path"]) != s["path"] or not _real_dir(s["path"]):
            raise Refused(f"{s['path']} is not a shared folder here.")
        why = encrypted_places.refused_for_programs(s["path"])
        if why:
            raise Refused(why)


# --- the operations -----------------------------------------------------------------------------


def _unpack(rec: dict[str, Any], files: dict[str, str], work: str) -> None:
    """lxc-create's own `local` template unpacks the image inside the container's user namespace,
    so its files belong to the container's users from the start."""
    first = os.path.join(work, "first.conf")
    with open(first, "w", encoding="utf-8") as f:
        f.write(config_text(rec, lxc_rules.NAT_BRIDGE))
    name, rootfs = rec["spec"]["name"], rec["disk"]["rootfs"]
    cmd = ["lxc-create", "-n", name, "-P", lxcpath(), "-f", first, "-t", "local", "-B", "dir", "--dir", rootfs]
    _must([*cmd, "--", "--metadata", files["meta.tar.xz"], "--fstree", files["rootfs.tar.xz"]], 1800, "lxc-create")
    write_config(rec, lxc_rules.NAT_BRIDGE)  # the template added lines of its own: Kiboto's alone again


def create_here(spec: dict[str, Any], pool: str, serial: str) -> dict[str, Any]:
    """Makes a container from the signed image list's build `serial` of its system."""
    spec = lxc_rules.checked_spec(spec)
    serial = lxc_rules.check_serial(serial)
    name = spec["name"]
    if lxc_options.needs_admin({}, spec):  # only lxc.configure_admin turns them on, after root checked a password
        raise Refused("A new light machine has no Privileged and no devices: turn them on in its settings.")
    if spec["nesting"]:
        lxc_rules.includes(spec["distro"], True)
    _shares_ok(spec)
    base = prepare()
    if os.path.lexists(_dir_of(name)):
        raise Refused(f"A light machine named {name} is already there.")
    if not companion():
        check_pool(pool)
    index = _reserve_index()
    work_root = os.path.join(lxcpath(), ".images")
    keyring = os.path.join(work_root, "image-key.gpg")
    disk: dict[str, str] | None = None
    made = mine = False
    try:
        _make_dir(work_root, 0o700)
        with tempfile.TemporaryDirectory(dir=work_root) as work:
            listed = lxc_images.signed_index(work, keyring, lxc_images.fetch_https, _run)
            entry = lxc_images.find(listed, spec["distro"], spec["release"], serial)
            files = lxc_images.download(entry, work, keyring, lxc_images.fetch_https, _run)
            try:
                os.mkdir(_dir_of(name), 0o711)  # this make's own: another make of the same name stops here
            except FileExistsError:
                raise Refused(f"A light machine named {name} is already there.") from None
            mine = True
            disk = make_disk(name, pool)
            rec = {"spec": spec, "pool": pool, "disk": disk, "id_base": base, "id_index": index, "serial": serial}
            rec["made_at"] = time.time()
            _write_record(rec)
            _unpack(rec, files, work)
            made = True
    finally:
        if not made:  # nothing half-made stays: its disk and its folder go
            if disk:
                with contextlib.suppress(OSError, RuntimeError, ValueError):
                    drop_disk(disk, name)
            if mine:
                shutil.rmtree(_dir_of(name), ignore_errors=True)
        _release_index(index)  # its record holds it now, or it is free again
    logger.info("[Light machines] %s made from %s %s (%s)", name, spec["distro"], spec["release"], serial)
    return view(rec)


def _record_of(name: str) -> dict[str, Any]:
    rec = read_record(lxc_rules.check_name(name))
    if rec is None:
        raise LookupError(f"There is no light machine named {name}.")
    return rec


def privileged_ok() -> bool:
    """Whether a privileged light machine may run here at all: only on Kiboto OS with AppArmor on
    (its root is this Kiboto's root, held in only by LXC's AppArmor profile and dropped rights).
    Never in Companion, where Kiboto itself runs in a container without AppArmor."""
    return not companion() and _text(APPARMOR_ON).strip() == "Y"


def _risky_ok(spec: dict[str, Any]) -> None:
    o = lxc_options.options_of(spec)
    if o["privileged"] and not privileged_ok():
        raise Refused("A privileged light machine can't be made safe here: it needs Kiboto OS with AppArmor on.")
    if o["devices"] and companion():
        raise Refused("Devices can be given to light machines on Kiboto OS only.")


def configure_here(name: str, changes: dict[str, Any], admin: bool = False) -> dict[str, Any]:
    """New choices, kept for the next start. Turning Privileged on or giving a device only with
    `admin` (configure_admin_here: root checked an administrator's password). A disk's size
    changes now; extra disks are made now and erased only while the machine is off; Privileged
    moves the owner numbers of its files now, so it must be off."""
    rec = _record_of(name)
    old = lxc_rules.checked_spec(rec["spec"])
    spec = lxc_rules.changed_spec(old, changes)
    wants = lxc_options.needs_admin(old, spec)
    if wants and not admin:
        raise Refused("Privileged and devices need an administrator's password.")
    _risky_ok(spec)
    if spec["nesting"]:
        lxc_rules.includes(spec["distro"], True)  # refused now when this LXC has no nesting.conf
    _shares_ok(spec)
    running = state_of(name) != "stopped"
    was_first = lxc_disks.first_id(rec)
    privileged = lxc_options.options_of(spec)["privileged"]
    if privileged != lxc_options.options_of(old)["privileged"] and running:
        raise Refused("Shut the light machine down first to change Privileged.")
    try:
        lxc_disks.apply_disks(rec, old, spec, running, _run)
    finally:
        _write_record(rec)  # the extra disks made or erased are in root's record from now on
    rec["spec"] = spec
    if lxc_disks.first_id(rec) != was_first:
        lxc_disks.shift_all(rec, was_first, lxc_disks.first_id(rec), _mount_of)
    _write_record(rec)
    write_config(rec, lxc_rules.link_for(spec["network"], _bridges())[0])
    if wants:
        logger.warning("[Light machines] %s: %s turned on with an administrator's password", name, ", ".join(wants))
    return view(rec)


def configure_admin_here(name: str, changes: dict[str, Any], user_id: str, password: str) -> dict[str, Any]:
    """configure_here for Privileged and devices: on Kiboto OS root checks the administrator's
    password itself (admin_verifiers), never on the web process's word (ADR 0006)."""
    from backend.services import admin_verifiers

    if admin_verifiers.applies():
        admin_verifiers.check_admin_here(user_id, password)  # PermissionError: nothing changes
    return configure_here(name, changes, admin=True)


def state_of(name: str) -> str:
    done = _run(["lxc-info", "-n", name, "-P", lxcpath(), "-s", "-H"], 15)
    word = (done.stdout or "").strip().lower() if done.returncode == 0 else ""
    return word if word in STATES else "unknown"


def _ips(name: str) -> list[str]:
    done = _run(["lxc-info", "-n", name, "-P", lxcpath(), "-i", "-H"], 15)
    words = (done.stdout or "").split() if done.returncode == 0 else []
    return [w for w in words if len(w) < 46 and all(c in "0123456789abcdef.:" for c in w.lower())][:8]


def stop_wait(rec: dict[str, Any]) -> int:
    """Seconds the machine gets to shut down; a minute as before."""
    return int(lxc_options.options_of(rec["spec"])["stop_timeout"])


def held_shares(name: str, spec: dict[str, Any]) -> list[tuple[int, str]]:
    """Each shared folder held open by root now: reached from / one folder at a time without following a link,
    and only inside the storage folders (door_places.held). LXC looks a mount's folder up by its path again
    when it mounts it, and follows a link there, so a folder swapped for a link to a system folder after root's
    look would be mounted instead. [(fd, place)]: `place` is root's own folder in the machine's folder where
    the unit binds that very folder (_start_unit). The caller closes the fds."""
    from backend import door_places

    top = os.path.join(_dir_of(name), SHARES)
    _make_dir(top, 0o711)
    out: list[tuple[int, str]] = []
    whole = False
    try:
        for i, share in enumerate(spec["shares"]):
            place = os.path.join(top, str(i))
            _make_dir(place, 0o711)
            try:
                out.append((door_places.held(share["path"]), place))
            except (OSError, ValueError):
                raise Refused(f"{share['path']} is not a shared folder here.") from None
        whole = True
        return out
    finally:
        if not whole:  # none stays open when one can't be held
            for fd, _place in out:
                os.close(fd)


def _start_unit(name: str, wait: int = STOP_WAIT, held: list[tuple[int, str]] | None = None) -> None:
    """The machine in a unit of its own. With `held` shared folders, systemd binds each folder root holds open
    (its /proc/<door>/fd/<n>) at its place, in the unit's own mount namespace only (nothing shows on this
    Kiboto, and the binds end with the unit), and the unit starts lxc-start only when each place is that very
    folder (same device and inode, the folder still held): a folder swapped since is never mounted."""
    unit = UNIT.format(name)
    _run(["systemctl", "reset-failed", unit], 15)  # the last run's end, kept by systemd
    props = ["Delegate=yes", "KillMode=mixed", f"TimeoutStopSec={wait + 30}"]
    props.append(f"ExecStop=/usr/bin/lxc-stop -n {name} -P {lxcpath()} -t {wait}")
    start = ["lxc-start", "-F", "-n", name, "-P", lxcpath()]
    me = os.getpid()
    for fd, place in held or []:
        props.append(f"BindPaths=-/proc/{me}/fd/{fd}:{place}")  # "-": ExecStop and the like go on without it
    if held:
        checks = [f"test {shlex.quote(place)} -ef /proc/{me}/fd/{fd}" for fd, place in held]
        start = ["sh", "-c", " && ".join([*checks, "exec " + shlex.join(start)])]
    cmd = ["systemd-run", "--unit", unit, "--quiet", "--collect"]
    for p in props:
        cmd += ["-p", p]
    _must([*cmd, "--", *start], 60, "systemd-run")
    if held:
        _until_started(name, unit)


def _until_started(name: str, unit: str) -> None:
    """Holds the shared folders (the caller closes them after) until lxc-start runs, which is after the unit's
    check of them, or until the unit ended (a folder swapped since root's look: it is not started)."""
    deadline = time.monotonic() + START_WAIT
    while time.monotonic() < deadline:
        if state_of(name) not in ("stopped", "unknown"):
            return
        said = (_run(["systemctl", "is-active", unit], 15).stdout or "").strip()
        if said not in ("active", "activating"):
            logger.warning("[Light machines] %s did not start (a shared folder changed while it started?)", name)
            return
        time.sleep(0.1)


def _start_companion(name: str) -> None:
    """Detached lxc-start often prints only ABORTING. Read the first actual error from a
    private per-attempt log. Never leave it on the guest disk or expose the full log."""
    from backend.fsutil import read_small_file

    companion_cgroup()
    companion_room()
    enter = f'echo $$ > {os.path.join(fresh_seat(name), "cgroup.procs")} && exec "$@"'
    with tempfile.TemporaryDirectory(prefix="kiboto-lxc-") as work:
        log = os.path.join(work, "start.log")
        cmd = ["sh", "-c", enter, "sh", "lxc-start", "-d", "-l", "ERROR", "-o", log, "-n", name, "-P", lxcpath()]
        try:
            _must(cmd, 120, "lxc-start")
        except RuntimeError as exc:
            raw = read_small_file(log, 64 * 1024)
            if raw:
                errors = [
                    line.split(" ERROR ", 1)[1].strip()
                    for line in raw.decode("utf-8", "replace").splitlines()
                    if " ERROR " in line
                ]
                # LXC may log a transient busy controller before its monitor moves
                # into its own group, even on a successful boot.
                if errors:
                    reason = next((e for e in errors if "delegate_controllers" not in e), errors[0])
                    raise RuntimeError(f"lxc-start failed: {reason[:280]}") from exc
            raise


def _vlans_ok(spec: dict[str, Any], links: list[str]) -> None:
    """A VLAN tag needs a bridge that filters VLANs (LXC refuses the start otherwise): said first."""
    for n, link in zip(lxc_options.nic_list(spec), links, strict=False):
        if n.get("vlan") and _text(os.path.join(NET_DIR, link, "bridge", "vlan_filtering")).strip() != "1":
            raise Refused(f"{link} does not filter VLANs, so VLAN tag {n['vlan']} can't be used on it.")


RATE_WAIT = 15.0  # seconds a started machine's interface has to show up for its rate limit


def _rate_limits(spec: dict[str, Any]) -> None:
    """Each interface's rate limit, both ways, on its host side (tc)."""
    for i, n in enumerate(lxc_options.nic_list(spec)):
        if not n.get("rate_mbps"):
            continue
        dev = lxc_options.pair_name(spec["name"], i)
        deadline = time.monotonic() + RATE_WAIT
        while not os.path.isdir(os.path.join(NET_DIR, dev)) and time.monotonic() < deadline:
            time.sleep(0.25)
        rate = f"{n['rate_mbps']}mbit"
        steps = [
            ["tc", "qdisc", "replace", "dev", dev, "root", "tbf", "rate", rate, "burst", "256kb", "latency", "50ms"],
            ["tc", "qdisc", "replace", "dev", dev, "handle", "ffff:", "ingress"],
            ["tc", "filter", "replace", "dev", dev, "parent", "ffff:", "protocol", "all", "u32", "match", "u32"]
            + ["0", "0", "police", "rate", rate, "burst", "256kb", "drop"],
        ]
        for cmd in steps:
            done = _run(cmd, 15)
            if done.returncode != 0:
                logger.warning(
                    "[Light machines] %s: the rate limit of %s was not set: %s", spec["name"], dev, done.stdout
                )
                break


def _tidy_acls(rec: dict[str, Any]) -> None:
    """A disk made before its pool's handed-down access lists were left out loses them (lxc_disks.tidy_acls); the
    machine starts either way."""
    try:
        lxc_disks.tidy_acls(rec)
    except (OSError, ValueError, LookupError) as e:
        logger.warning("[Light machines] %s: access lists not tidied: %s", rec["spec"]["name"], e)


def start_here(name: str) -> dict[str, Any]:
    rec = _record_of(name)
    if companion() and companion_ids() != rec.get("id_base"):
        raise lxc_rules.DiskSafety("Could not confirm this light machine's saved account range.")
    state = state_of(name)
    if state == "running":
        return view(rec)
    if companion() and state != "stopped":
        raise lxc_rules.DiskSafety(
            f"Cannot confirm that {name} is off. Its disk was left alone.", "lxc_state", name=name
        )
    spec = rec["spec"]
    _risky_ok(spec)  # AppArmor turned off since Privileged was chosen: it does not start
    _shares_ok(spec)  # a shared folder swapped for a link since it was chosen is not mounted
    link, fell_back = lxc_rules.link_for(spec["network"], _bridges())
    placed = _placed(rec, link)
    _vlans_ok(spec, placed["links"])
    if _uses_nat(placed["links"]):
        ensure_nat()
    _tidy_acls(rec)
    lxc_guest.write_all(rec["disk"]["rootfs"], spec, lxc_disks.first_id(rec))
    devices = lxc_disks.place_devices(_dir_of(name), rec)
    # Companion has no door (Kiboto itself is root there): its shared folders are mounted by their paths
    held = held_shares(name, spec) if spec["shares"] and not companion() else []
    try:
        placed = {p: (*d[:3], lxc_rules.fstab_path(d[3])) for p, d in devices.items()}
        shares = {s["path"]: place for s, (_fd, place) in zip(spec["shares"], held, strict=False)}
        write_config(rec, link, {"devices": placed, "shares": shares})
        rec["link"], rec["fell_back"] = link, fell_back
        _write_record(rec)
        if companion():
            _start_companion(name)
        else:
            _start_unit(name, stop_wait(rec), held)
    finally:
        for fd, _place in held:
            os.close(fd)
    _rate_limits(spec)
    if fell_back:
        logger.info("[Light machines] %s: %s is not here, so it joined the private network", name, spec["network"])
    return view(rec)


def _uses_nat(links: list[str]) -> bool:
    return lxc_rules.NAT_BRIDGE in links


def stop_here(name: str, force: bool) -> dict[str, Any]:
    rec = _record_of(name)
    if state_of(name) != "stopped":
        how = ["-k"] if force else ["--nokill", "-t", str(stop_wait(rec))]
        _must(["lxc-stop", "-n", name, "-P", lxcpath(), *how], stop_wait(rec) + 30, "lxc-stop")
    return view(rec)


def delete_here(name: str, keep_disk: bool) -> dict[str, Any]:
    rec = _record_of(name)
    if state_of(name) != "stopped":
        raise Refused("Shut the light machine down first.")
    if lxc_options.options_of(rec["spec"])["protection"]:
        raise Refused("This light machine is protected: turn Protection off in its settings first.")
    kept = ""
    if keep_disk and not companion():
        kept = str(rec["disk"]["rootfs"])
    else:
        lxc_disks.drop_all_extra(rec, _run)
        drop_disk(rec["disk"], name)
    shutil.rmtree(_dir_of(name))
    if companion():
        drop_seat(name)
    logger.info("[Light machines] %s deleted%s", name, f" (its disk kept at {kept})" if kept else "")
    return {"deleted": True, "kept": kept}


# Reads happen only as part of the existing Machines refresh. Ask LXC for the live cgroup,
# independent of systemd unit names, nested cgroup paths and settings edited for the next boot.
_cpu_lock = threading.Lock()
_samples: dict[str, tuple[str, float, int, float | None]] = {}


def _cpu_percent(name: str, pid: str, usage: int, cpus: float) -> float | None:
    """Percent of this guest's actual CPU quota across two readings. Never sleep in a request."""
    with _cpu_lock:
        now = time.monotonic()
        previous = _samples.get(name)
        pct = None
        if previous and previous[0] == pid and previous[2] <= usage:
            elapsed = now - previous[1]
            if elapsed < 0.5:
                return previous[3]
            if elapsed <= 60:
                pct = min(100.0, round((usage - previous[2]) / (elapsed * 10000 * cpus), 1))
        _samples[name] = (pid, now, usage, pct)
        return pct


def _stats(name: str) -> dict[str, Any]:
    """No guesses for missing readings. An unavailable controller must not hide a running guest."""

    def read(prop: str) -> str:
        try:
            result = _run(["lxc-cgroup", "-n", name, "-P", lxcpath(), prop], 2)
        except (OSError, RuntimeError):
            return ""
        return result.stdout.strip() if result.returncode == 0 else ""

    stats: dict[str, Any] = {}
    for field, key in (("memory.current", "memory_bytes"), ("memory.max", "limit_bytes")):
        value = read(field)
        if value.isdecimal() and len(value) <= 20:
            stats[key] = int(value)

    quota = read("cpu.max").split()
    if len(quota) == 2 and all(x.isdecimal() and len(x) <= 16 and int(x) > 0 for x in quota):
        cpus = int(quota[0]) / int(quota[1])
        stats["cpus"] = cpus
        cpu = read("cpu.stat")
        for line in cpu.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] == "usage_usec" and parts[1].isdecimal() and len(parts[1]) <= 20:
                try:
                    result = _run(["lxc-info", "-n", name, "-P", lxcpath(), "-p", "-H"], 2)
                except (OSError, RuntimeError):
                    return stats
                pid = result.stdout.strip()
                if result.returncode == 0 and pid.isdecimal():
                    stats["cpu_pct"] = _cpu_percent(name, pid, int(parts[1]), cpus)
                break
    return stats


def view(rec: dict[str, Any], with_state: bool = False) -> dict[str, Any]:
    spec = rec["spec"]
    out = {**spec, "pool": rec.get("pool") or "", "serial": rec.get("serial") or ""}
    out.update(link=rec.get("link") or "", fell_back=bool(rec.get("fell_back")))
    out["disk_backing"] = str((rec.get("disk") or {}).get("backing") or "dir")
    out["rootfs"] = str((rec.get("disk") or {}).get("rootfs") or "")  # where Screen reaches a desktop (lxc_screen)
    if with_state:
        out["state"] = state_of(spec["name"])
        out["ips"] = _ips(spec["name"]) if out["state"] == "running" else []
        if out["state"] in ("running", "frozen"):
            out["stats"] = _stats(spec["name"])
            out["terminal"] = out["state"] == "running" and os.access("/usr/bin/lxc-attach", os.X_OK)
    return out


def list_here() -> list[dict[str, Any]]:
    rows = [view(r, with_state=True) for r in records()]
    active = {r["name"] for r in rows if r["state"] == "running"}
    with _cpu_lock:
        for name in _samples.keys() - active:
            del _samples[name]
    return rows
