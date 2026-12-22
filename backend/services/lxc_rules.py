"""The rules for light machines (LXC system containers): their names, what a person may choose for
them, and the one way their LXC configuration file is written.

Root writes the configuration (the host door on Kiboto OS, Kiboto itself in Companion), and LXC
reads every line of it as an order: a newline or a second key slipped into a value would give a
container the host's devices or its root. So nothing a person types is ever copied into the file
as it came. Each line is made by `line()` from a key on a fixed list and a value checked for that
key; the names, folders and choices are checked first by `checked_spec()`. A container is always
unprivileged: its root is a number in a range of its own (`idmap`), never the host's root.

No heavy imports here: the host door, which runs as root, reads the same rules.
"""

from __future__ import annotations

import hashlib
import os
import re
from typing import Any

NAME = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?")  # 1 to 40, no dash at either end
DISTROS = {
    "debian": "Debian",
    "ubuntu": "Ubuntu",
    "alpine": "Alpine",
    "archlinux": "Arch Linux",
    "fedora": "Fedora",
    "rockylinux": "Rocky Linux",
}
RELEASE = re.compile(r"[a-z0-9][a-z0-9.]{0,19}")
SERIAL = re.compile(r"[0-9]{8}_[0-9]{2}:[0-9]{2}")  # the image server's build stamp
TARGET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")  # a shared folder's name inside: /mnt/<target>
BRIDGE = re.compile(r"[A-Za-z0-9_.-]{1,15}")
NAT = "nat"
NAT_BRIDGE = "lxcbr0"  # LXC's own private network (lxc-net): it reaches the internet, nothing reaches it
CPUS = (1, 256)
MEMORY_MB = (128, 1 << 20)
MAX_SHARES = 16
SLICE = 65536  # the account numbers one container's users get
SLICES = 64  # containers at most: each has its own slice, so two never share a user
ID_FLOOR = 16 * 65536  # a whole slice past 1 million: Kiboto's people are 20000-59999, useradd hands out from 100000
LXC_USER = "kiboto-lxc"  # the account the range is written down for in /etc/subuid and /etc/subgid
CONFIG_DIR = "/usr/share/lxc/config"
SPEC_KEYS = ("name", "distro", "release", "cpus", "memory_mb", "network", "shares", "nesting", "autostart")
CHANGEABLE = ("cpus", "memory_mb", "network", "shares", "nesting", "autostart")
KEYS = frozenset(
    {
        "lxc.include",
        "lxc.arch",
        "lxc.uts.name",
        "lxc.rootfs.path",
        "lxc.idmap",
        "lxc.net.0.type",
        "lxc.net.0.link",
        "lxc.net.0.flags",
        "lxc.net.0.hwaddr",
        "lxc.cgroup2.memory.max",
        "lxc.cgroup2.cpu.max",
        "lxc.start.auto",
        "lxc.mount.entry",
        "lxc.apparmor.profile",
        "lxc.apparmor.allow_nesting",
        "lxc.apparmor.raw",
    }
)
# Keys whose value is one of a fixed few, never anything else: LXC's AppArmor profile made for this
# container ("generated"; its rules for containers with their own account numbers let systemd's
# sandboxed services set up their mounts), the nesting rules Docker inside needs, and one extra rule
# for containers without them: systemd moves its own tmpfs mounts into place (/tmp, /run/lock,
# /dev/mqueue) and the generated profile refuses a move. A move changes only the container's own
# mount table (its own user namespace: the kernel locks the mounts it got from the NAS in place).
MOVE_MOUNTS = "mount options=(rw, move) -> /**,"
FIXED = {
    "lxc.apparmor.profile": ("generated",),
    "lxc.apparmor.allow_nesting": ("1",),
    "lxc.apparmor.raw": (MOVE_MOUNTS,),
}
INCLUDES = frozenset(
    {"common.conf", "userns.conf", "nesting.conf"} | {f"{d}.{k}.conf" for d in DISTROS for k in ("common", "userns")}
)


class Refused(ValueError):
    """A choice that cannot be used; the message says why in plain words."""


class DiskSafety(Refused):
    """A translated refusal, with the original diagnostic available to the administrator."""

    def __init__(self, detail: str, key: str = "lxc_accounts", **params: str):
        super().__init__(detail)
        self.text = {"msg_key": "srv." + key, "params": params}


def check_name(name: Any) -> str:
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise Refused(
            "A name uses small letters, digits and dashes (up to 40), and starts and ends with a letter or digit."
        )
    return name


def _whole(value: Any, low: int, high: int, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise Refused(f"{what} is a whole number from {low} to {high}.")
    return value


def _flag(value: Any, what: str) -> bool:
    if not isinstance(value, bool):
        raise Refused(f"{what} is on or off.")
    return value


def check_network(value: Any) -> str:
    if value == NAT:
        return NAT
    from backend.services import vm_net  # light: the same shapes of Kiboto's own links as machines

    if not isinstance(value, str) or not BRIDGE.fullmatch(value) or value == NAT_BRIDGE or vm_net.own_link(value):
        raise Refused("Pick the private network or a network bridge.")
    return value


def check_folder(path: Any) -> str:
    """A shared folder's path as it may stand in a mount line: absolute and normal, no `..`, and
    none of the characters LXC or a mount table would read as something else."""
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 1024:
        raise Refused("A shared folder is a folder on the NAS.")
    if os.path.normpath(path) != path or path == "/" or any(p == ".." for p in path.split("/")):
        raise Refused("A shared folder is a folder on the NAS.")
    if any(ord(c) < 32 or ord(c) == 127 for c in path) or any(c in path for c in "\\#="):
        raise Refused("A shared folder's name can't hold a line break, a tab, \\, # or =.")
    return path


def check_shares(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or len(value) > MAX_SHARES:
        raise Refused(f"Give up to {MAX_SHARES} shared folders.")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict) or set(item) - {"path", "target", "read_only"}:
            raise Refused("A shared folder has a path, a name inside and read-only on or off.")
        target = item.get("target")
        if not isinstance(target, str) or not TARGET.fullmatch(target) or target in (".", ".."):
            raise Refused("A shared folder's name inside uses letters, digits, dots, dashes and underscores.")
        if target.lower() in seen:
            raise Refused("Two shared folders can't have the same name inside.")
        seen.add(target.lower())
        out.append(
            {
                "path": check_folder(item.get("path")),
                "target": target,
                "read_only": _flag(item.get("read_only", True), "Read-only"),
            }
        )
    return out


def _checked(key: str, value: Any) -> Any:
    if key == "name":
        return check_name(value)
    if key == "distro":
        if value not in DISTROS:
            raise Refused("Pick one of the offered systems.")
        return value
    if key == "release":
        if not isinstance(value, str) or not RELEASE.fullmatch(value):
            raise Refused("Pick one of the offered systems.")
        return value
    if key == "cpus":
        return _whole(value, *CPUS, "Processors")
    if key == "memory_mb":
        return _whole(value, *MEMORY_MB, "Memory in MB")
    if key == "network":
        return check_network(value)
    if key == "shares":
        return check_shares(value)
    return _flag(value, "Allow Docker inside" if key == "nesting" else "Start with this Kiboto")


def checked_spec(raw: Any) -> dict[str, Any]:
    """Every choice of a new container, each one checked; unknown or missing ones are refused."""
    if not isinstance(raw, dict) or set(raw) != set(SPEC_KEYS):
        raise Refused("A light machine needs exactly: " + ", ".join(SPEC_KEYS) + ".")
    return {k: _checked(k, raw[k]) for k in SPEC_KEYS}


def changed_spec(spec: dict[str, Any], changes: Any) -> dict[str, Any]:
    """`spec` with `changes` (only the CHANGEABLE ones) put in, each checked."""
    if not isinstance(changes, dict) or set(changes) - set(CHANGEABLE):
        raise Refused("Only processors, memory, network, shared folders, Docker inside and start with the NAS change.")
    out = dict(checked_spec(spec))
    out.update({k: _checked(k, v) for k, v in changes.items()})
    return out


def check_serial(value: Any) -> str:
    if not isinstance(value, str) or not SERIAL.fullmatch(value):
        raise Refused("Pick one of the offered systems.")
    return value


# --- account ranges (unprivileged containers) ---------------------------------------------------


def _ranges(text: str) -> list[tuple[str, int, int]]:
    out = []
    for raw in text.splitlines():
        parts = raw.strip().split(":")
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            out.append((parts[0], int(parts[1]), int(parts[2])))
    return out


def covers(text: str, user: str, start: int, count: int) -> bool:
    """Whether a line of `user` in a subuid/subgid file holds all of start..start+count."""
    return any(who == user and s <= start and start + count <= s + c for who, s, c in _ranges(text))


def own_range(text: str, user: str = LXC_USER) -> tuple[int, int] | None:
    """The range written down for `user` in a subuid/subgid file, when it is big enough."""
    for who, start, count in _ranges(text):
        if who == user and start >= ID_FLOOR and count >= SLICE * SLICES:
            return start, count
    return None


def restore_range(text: str, base: int) -> str:
    """Complete one Companion mapping file without moving a saved machine or taking anyone else's IDs."""
    count = SLICE * SLICES
    idmap(base, 0)
    if base + count >= 1 << 32:
        raise DiskSafety("The saved light machine range is outside Linux's account numbers.")
    for owner, first, size in _ranges(text):
        if owner == LXC_USER and size >= count and first != base:
            raise DiskSafety(
                "The saved light machines have a different subuid or subgid range. Their disks are unchanged."
            )
        if first < base + count and first + size > base:
            if owner not in (LXC_USER, "root") or first > base or first + size < base + count:
                raise DiskSafety(
                    "Another subuid or subgid range overlaps the light machines. Their disks are unchanged."
                )
    for owner in (LXC_USER, "root"):
        if not covers(text, owner, base, count):
            text += ("" if not text or text.endswith("\n") else "\n") + f"{owner}:{base}:{count}\n"
    return text


def free_base(*texts: str, want: int = SLICE * SLICES, floor: int = ID_FLOOR) -> int:
    """The first base from `floor` (in whole slices) whose `want` numbers no line of any of the
    subuid/subgid files uses yet."""
    taken = sorted((s, s + c) for t in texts for _w, s, c in _ranges(t))
    base = -(-floor // SLICE) * SLICE
    for start, end in taken:
        if end <= base:
            continue
        if start >= base + want:
            break
        base = -(-end // SLICE) * SLICE
    if base + want > 1 << 32:
        raise Refused("No free range of account numbers is left for light machines.")
    return base


def idmap(base: int, index: int) -> list[str]:
    """The idmap of the container in slice `index`: its users 0..65535 are host numbers no one else
    has; its root is never the host's root."""
    if isinstance(base, bool) or not isinstance(base, int) or base < ID_FLOOR or base % SLICE:
        raise Refused("The light machines' account range is not one Kiboto gave.")
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < SLICES:
        raise Refused("No light machine place is free.")
    first = base + index * SLICE
    return [f"u 0 {first} {SLICE}", f"g 0 {first} {SLICE}"]


# --- the configuration file ---------------------------------------------------------------------


def _value_ok(value: str) -> bool:
    return bool(value) and value == value.strip() and not any(ord(c) < 32 or ord(c) == 127 for c in value)


def line(key: str, value: str) -> str:
    """One `key = value` line: the key from KEYS, the value one line with no control characters."""
    if key not in KEYS:
        raise Refused(f"{key} is not a setting Kiboto writes.")
    if not isinstance(value, str) or not _value_ok(value):
        raise Refused(f"{key} got a value that is not one line.")
    if key in FIXED and value not in FIXED[key]:
        raise Refused(f"{key} is only ever {' or '.join(FIXED[key])}.")
    return f"{key} = {value}"


def hwaddr(name: str) -> str:
    """A fixed network card address for the container (LXC's own 00:16:3e range), the same at
    every start, so the home router keeps giving it the same address."""
    h = hashlib.sha256(check_name(name).encode()).digest()
    return "00:16:3e:" + ":".join(f"{b:02x}" for b in (h[0] & 0x7F, h[1], h[2]))


def fstab_path(path: str) -> str:
    """A path in a mount line: its spaces as \\040 (the other unsafe characters were refused)."""
    return check_folder(path).replace(" ", "\\040")


def mount_entry(share: dict[str, Any]) -> str:
    """A shared folder bind-mounted at /mnt/<target> inside. idmap=container makes it an idmapped
    mount: a file of the NAS's person 1000 is person 1000's inside too (without it everything
    reads as nobody). nosuid and nodev always: no set-user program or device works from it."""
    opts = "bind,create=dir,idmap=container,nosuid,nodev" + (",ro" if share["read_only"] else "")
    return f"{fstab_path(share['path'])} mnt/{share['target']} none {opts} 0 0"


def _include(name: str, config_dir: str, exists: Any) -> str | None:
    if name not in INCLUDES:
        raise Refused(f"{name} is not a configuration Kiboto includes.")
    path = os.path.join(config_dir, name)
    return path if exists(path) else None


def includes(distro: str, nesting: bool, config_dir: str = CONFIG_DIR, exists: Any = os.path.isfile) -> list[str]:
    """LXC's own common and user-namespace settings, the system's own version where LXC has one,
    and nesting.conf when Docker may run inside."""
    if distro not in DISTROS:
        raise Refused("Pick one of the offered systems.")
    out = []
    for kind in ("common", "userns"):
        found = _include(f"{distro}.{kind}.conf", config_dir, exists) or _include(f"{kind}.conf", config_dir, exists)
        if found:
            out.append(found)
    if nesting:
        found = _include("nesting.conf", config_dir, exists)
        if not found:
            raise Refused("This LXC has no nesting settings, so Docker can't run inside.")
        out.append(found)
    return out


def build_config(
    spec: dict[str, Any],
    rootfs: str,
    id_base: int,
    id_index: int,
    link: str,
    config_dir: str = CONFIG_DIR,
    exists: Any = os.path.isfile,
    apparmor: bool = False,
) -> str:
    """The whole configuration file of a container, from checked choices only. `apparmor`: LXC's
    generated profile (last, so it wins over the one nesting.conf names), with its nesting rules
    only when Docker may run inside, and otherwise the one rule that lets systemd move its mounts."""
    spec = checked_spec(spec)
    if not isinstance(rootfs, str) or not rootfs.startswith("/") or os.path.normpath(rootfs) != rootfs:
        raise Refused("The light machine's disk is not where Kiboto put it.")
    check_folder(rootfs)
    if link != NAT_BRIDGE:
        check_network(link)
    lines = ["# Made by Kiboto: changes here are replaced at the next start."]
    lines += [line("lxc.include", inc) for inc in includes(spec["distro"], spec["nesting"], config_dir, exists)]
    lines += [
        line("lxc.arch", "linux64"),
        line("lxc.uts.name", spec["name"]),
        line("lxc.rootfs.path", "dir:" + rootfs),
    ]
    lines += [line("lxc.idmap", m) for m in idmap(id_base, id_index)]
    lines += [
        line("lxc.net.0.type", "veth"),
        line("lxc.net.0.link", link),
        line("lxc.net.0.flags", "up"),
        line("lxc.net.0.hwaddr", hwaddr(spec["name"])),
        line("lxc.cgroup2.memory.max", str(spec["memory_mb"] * 1024 * 1024)),
        line("lxc.cgroup2.cpu.max", f"{spec['cpus'] * 100000} 100000"),
        line("lxc.start.auto", "1" if spec["autostart"] else "0"),
    ]
    lines += [line("lxc.mount.entry", mount_entry(s)) for s in spec["shares"]]
    if apparmor:
        lines.append(line("lxc.apparmor.profile", "generated"))
        if spec["nesting"]:
            lines.append(line("lxc.apparmor.allow_nesting", "1"))
        else:
            lines.append(line("lxc.apparmor.raw", MOVE_MOUNTS))
    return "\n".join(lines) + "\n"


def parse_config(text: str) -> list[tuple[str, str]]:
    """The (key, value) lines of a configuration file, comments and blank lines left out."""
    out = []
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        key, _, value = s.partition("=")
        out.append((key.strip(), value.strip()))
    return out


def link_for(network: str, bridges_here: list[str]) -> tuple[str, bool]:
    """The bridge a container joins at its start, and whether it fell back: a chosen bridge that is
    not there now (no br0 on this machine) gives the private network, as with machines."""
    if network == NAT:
        return NAT_BRIDGE, False
    if network in bridges_here:
        return network, False
    return NAT_BRIDGE, True
