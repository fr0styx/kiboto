"""A light machine's further choices: the container options that make sense on
Kiboto (swap, CPU limit and weight, process limit, disk size and extra disks, several network interfaces, DNS,
start order, time zone, consoles, and the Advanced features), each checked here and each written as
lines from lxc_rules' fixed list of keys.

A machine made before these existed has none of their keys in its record; a missing key means what
Kiboto did before (DEFAULTS), so its configuration file stays the same, line for line, after an
update. The risky features (privileged, devices, FUSE, keyctl, NFS/SMB mounts, device nodes) are off
for a new machine; Privileged and a device need an administrator's password, which root checks
itself (needs_admin, the host door's lxc.configure_admin).

No heavy imports: the host door, which runs as root, reads the same rules.
"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import re
from typing import Any


class Refused(ValueError):
    """A choice that cannot be used; the message says why in plain words (lxc_rules.Refused)."""


# A missing key means what Kiboto did before. keyctl: LXC itself allows the call (a machine made
# before kept that); a new machine is made with it off (NEW_MACHINE). pids_max is the one exception: every
# light machine has a process limit (PIDS), a machine made before too, from its next start (its configuration
# file is written again at each start), so a runaway fork inside never takes all of this Kiboto's processes.
DEFAULTS: dict[str, Any] = {
    "cpu_limit": 0,
    "cpu_weight": 100,
    "pids_max": 4096,
    "swap_mb": -1,
    "disk_gb": 0,
    "disks": [],
    "nics": [],
    "hostname": "",
    "nameservers": [],
    "search_domain": "",
    "start_order": 0,
    "start_delay": 0,
    "stop_timeout": 60,
    "protection": False,
    "timezone": "",
    "console": True,
    "tty_count": -1,
    "keyctl": True,
    "fuse": False,
    "mknod": False,
    "mounts": [],
    "devices": [],
    "privileged": False,
}
NEW_MACHINE = {"keyctl": False}
OPTION_KEYS = tuple(DEFAULTS)
RISKY = ("privileged", "devices")  # an administrator's password, checked by root
NEEDS_PRIVILEGED = ("mknod", "mounts")

MAX_DISKS = 8
MAX_NICS = 8
MAX_DEVICES = 8
DISK_GB = (1, 65536)
CPU_WEIGHT = (1, 10000)
PIDS = (128, 65536)  # processes and threads at most (cgroup pids.max)
STOP_WAIT = (10, 600)
START_DELAY = (0, 600)
START_ORDER = (0, 1000)
TTYS = (0, 6)
MTU = (576, 9000)
RATE_MBPS = (1, 100000)
VLAN = (1, 4094)
IDS = (0, 65535)
MOUNT_KINDS = ("nfs", "cifs")
DISK_ID = re.compile(r"d[1-8]")
IFNAME = re.compile(r"[a-z][a-z0-9]{0,14}")
MAC = re.compile(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}")
LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
ZONE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){0,2}")
INSIDE = re.compile(r"/[A-Za-z0-9._+-]+(?:/[A-Za-z0-9._+-]+){0,15}")
# The devices a light machine may be given: character devices for hardware a home server shares with a
# program (graphics for video, serial and USB sticks for home automation, sound, cameras, TUN for a VPN).
# Never a disk (a block device bypasses the pools), never memory, ports or the host's consoles.
DEVICE = re.compile(
    r"/dev/(?:dri/(?:card|renderD)\d{1,3}|tty(?:USB|ACM|S|AMA)\d{1,3}|serial/by-id/[A-Za-z0-9._:+-]{1,120}"
    r"|net/tun|snd/[A-Za-z0-9]{1,24}|video\d{1,3}|media\d{1,3}|hidraw\d{1,3}|bus/usb/\d{3}/\d{3}"
    r"|kfd|accel/accel\d{1,2}|apex_\d|i2c-\d{1,3}|gpiochip\d{1,3})"
)
NOT_INSIDE = ("/proc", "/sys", "/dev", "/run")
IP4_MODES = ("dhcp", "static", "off")
IP6_MODES = ("auto", "dhcp", "static", "off")
NIC_KEYS = frozenset(
    {"network", "name", "mac", "vlan", "mtu", "rate_mbps", "up", "ip4", "ip4_address", "gw4"}
    | {"ip6", "ip6_address", "gw6"}
)
DISK_KEYS = frozenset({"id", "path", "size_gb", "read_only", "backup"})
DEVICE_KEYS = frozenset({"path", "uid", "gid", "mode", "read_only"})


def _whole(value: Any, low: int, high: int, what: str, *also: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (low <= value <= high or value in also):
        more = f" (or {', '.join(str(a) for a in also)})" if also else ""
        raise Refused(f"{what} is a whole number from {low} to {high}{more}.")
    return value


def _flag(value: Any, what: str) -> bool:
    if not isinstance(value, bool):
        raise Refused(f"{what} is on or off.")
    return value


def _text(value: Any, what: str, longest: int) -> str:
    if not isinstance(value, str) or len(value) > longest or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise Refused(f"{what} is one line of up to {longest} characters.")
    return value.strip()


# --- the checks, one per option ---------------------------------------------------------------


def check_cpu_limit(value: Any) -> float | int:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise Refused("The CPU limit is a number of processors, or 0 for none.")
    if value == 0:
        return 0
    if not 0.1 <= value <= 256:
        raise Refused("The CPU limit is from 0.1 to 256 processors, or 0 for none.")
    return round(float(value), 2)


def check_hostname(value: Any) -> str:
    name = _text(value, "The host name", 253)
    if name and not all(LABEL.fullmatch(p) for p in name.split(".")):
        raise Refused("A host name is letters, digits and dashes, in parts split by dots.")
    return name


def check_domain(value: Any) -> str:
    return check_hostname(value)


def check_nameservers(value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) > 3:
        raise Refused("Give up to 3 name servers.")
    out = []
    for item in value:
        try:
            out.append(str(ipaddress.ip_address(_text(item, "A name server", 45))))
        except ValueError:
            raise Refused(f"{item} is not an IP address.") from None
    return out


def check_timezone(value: Any) -> str:
    zone = _text(value, "The time zone", 64)
    if zone and zone != "host" and (not ZONE.fullmatch(zone) or ".." in zone):
        raise Refused("Pick a time zone from the list.")
    return zone


def check_inside_path(value: Any, what: str = "A folder inside") -> str:
    """A folder inside the light machine: absolute and plain, never one of its system's own."""
    if not isinstance(value, str) or not INSIDE.fullmatch(value) or os.path.normpath(value) != value:
        raise Refused(f"{what} is a path like /srv/data: letters, digits, dots, dashes and underscores.")
    if any(p in (".", "..") for p in value.split("/")):
        raise Refused(f"{what} can't hold . or ...")
    if any(value == top or value.startswith(top + "/") for top in NOT_INSIDE):
        raise Refused(f"{what} can't be in /proc, /sys, /dev or /run.")
    return value


def _disk(item: Any, taken: set[str]) -> dict[str, Any]:
    if not isinstance(item, dict) or set(item) - DISK_KEYS:
        raise Refused("A disk has a place inside, a size, read-only and backup.")
    did = item.get("id") or ""
    if did and (not isinstance(did, str) or not DISK_ID.fullmatch(did) or did in taken):
        raise Refused("That disk is not one of this light machine's.")
    return {
        "id": did,
        "path": check_inside_path(item.get("path"), "A disk's place inside"),
        "size_gb": _whole(item.get("size_gb", 0), *DISK_GB, "A disk's size in GB", 0),
        "read_only": _flag(item.get("read_only", False), "Read-only"),
        "backup": _flag(item.get("backup", True), "Include in backups"),
    }


def check_disks(value: Any) -> list[dict[str, Any]]:
    """Extra disks; a new one ("id" empty) gets the first free d1..d8."""
    if not isinstance(value, list) or len(value) > MAX_DISKS:
        raise Refused(f"Give up to {MAX_DISKS} extra disks.")
    out: list[dict[str, Any]] = []
    taken: set[str] = set()
    for item in value:
        d = _disk(item, taken)
        if d["id"]:
            taken.add(d["id"])
        out.append(d)
    for d in out:
        if not d["id"]:
            d["id"] = next(f"d{i}" for i in range(1, MAX_DISKS + 1) if f"d{i}" not in taken)
            taken.add(d["id"])
    return out


def _address(value: Any, version: int, what: str, with_prefix: bool) -> str:
    text = _text(value, what, 50)
    try:
        got = ipaddress.ip_interface(text) if with_prefix else ipaddress.ip_address(text)
    except ValueError:
        raise Refused(f"{what} is not an IPv{version} address{' with its /prefix' if with_prefix else ''}.") from None
    if got.version != version or (with_prefix and "/" not in text):
        raise Refused(f"{what} is not an IPv{version} address{' with its /prefix' if with_prefix else ''}.")
    return str(got)


def _ip_part(n: dict[str, Any], v: int, modes: tuple[str, ...], default: str) -> dict[str, str]:
    mode = n.get(f"ip{v}", default)
    if mode not in modes:
        raise Refused(f"IPv{v} is one of: {', '.join(modes)}.")
    addr = gw = ""
    if mode == "static":
        addr = _address(n.get(f"ip{v}_address"), v, f"The IPv{v} address", True)
        gw = n.get(f"gw{v}") or ""
        if gw:
            gw = _address(gw, v, f"The IPv{v} gateway", False)
    return {f"ip{v}": mode, f"ip{v}_address": addr, f"gw{v}": gw}


def check_nic(n: Any, check_network: Any) -> dict[str, Any]:
    if not isinstance(n, dict) or set(n) - NIC_KEYS:
        raise Refused("A network interface has a network, a name and its addresses.")
    name = n.get("name") or ""
    if not isinstance(name, str) or not IFNAME.fullmatch(name) or name == "lo":
        raise Refused("An interface's name is small letters and digits, like eth1 (up to 15).")
    mac = n.get("mac") or ""
    if mac and (not isinstance(mac, str) or not MAC.fullmatch(mac.lower()) or int(mac[:2], 16) & 1):
        raise Refused("A MAC address is six pairs like 02:16:3e:12:34:56 (not a group address).")
    out = {
        "network": check_network(n.get("network", "nat")),
        "name": name,
        "mac": mac.lower(),
        "vlan": _whole(n.get("vlan", 0), *VLAN, "A VLAN tag", 0),
        "mtu": _whole(n.get("mtu", 0), *MTU, "The MTU", 0),
        "rate_mbps": _whole(n.get("rate_mbps", 0), *RATE_MBPS, "A rate limit in Mbit/s", 0),
        "up": _flag(n.get("up", True), "Connected"),
    }
    out.update(_ip_part(n, 4, IP4_MODES, "dhcp"))
    out.update(_ip_part(n, 6, IP6_MODES, "auto"))
    if out["vlan"] and out["network"] == "nat":
        raise Refused("The private network has no VLANs: pick a bridge for a VLAN tag.")
    return out


def check_nics(value: Any, check_network: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or len(value) > MAX_NICS:
        raise Refused(f"Give up to {MAX_NICS} network interfaces.")
    out = [check_nic(n, check_network) for n in value]
    for key, what in (("name", "name"), ("mac", "MAC address")):
        seen = [n[key] for n in out if n[key]]
        if len(seen) != len(set(seen)):
            raise Refused(f"Two network interfaces can't have the same {what}.")
    return out


def check_device(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict) or set(item) - DEVICE_KEYS:
        raise Refused("A device has a path, an owner, a group, a mode and read-only.")
    path = item.get("path")
    if not isinstance(path, str) or not DEVICE.fullmatch(path) or ".." in path:
        raise Refused("Pick a device from the list: graphics, serial, USB, sound, cameras or TUN.")
    return {
        "path": path,
        "uid": _whole(item.get("uid", 0), *IDS, "A device's owner number"),
        "gid": _whole(item.get("gid", 0), *IDS, "A device's group number"),
        "mode": _whole(item.get("mode", 0o660), 0, 0o777, "A device's mode"),
        "read_only": _flag(item.get("read_only", False), "Read-only"),
    }


def check_devices(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or len(value) > MAX_DEVICES:
        raise Refused(f"Give up to {MAX_DEVICES} devices.")
    out = [check_device(d) for d in value]
    if len({d["path"] for d in out}) != len(out):
        raise Refused("That device is given twice.")
    return out


def check_mounts(value: Any) -> list[str]:
    if not isinstance(value, list) or any(v not in MOUNT_KINDS for v in value):
        raise Refused("Mounts inside are NFS, SMB (cifs) or both.")
    return [k for k in MOUNT_KINDS if k in value]


def check_option(key: str, value: Any, check_network: Any) -> Any:
    whole = {
        "cpu_weight": (*CPU_WEIGHT, "The CPU weight"),
        "pids_max": (*PIDS, "The process limit"),
        "start_order": (*START_ORDER, "The start order"),
        "start_delay": (*START_DELAY, "The wait after its start in seconds"),
        "stop_timeout": (*STOP_WAIT, "The time it gets to shut down in seconds"),
    }
    if key in whole:
        return _whole(value, *whole[key])
    if key == "swap_mb":
        return _whole(value, 0, 1 << 20, "Swap in MB", -1)
    if key == "disk_gb":
        return _whole(value, *DISK_GB, "The disk's size in GB", 0)
    if key == "tty_count":
        return _whole(value, *TTYS, "The number of text consoles", -1)
    if key in ("protection", "console", "keyctl", "fuse", "mknod", "privileged"):
        return _flag(value, key)
    checks = {
        "cpu_limit": check_cpu_limit,
        "disks": check_disks,
        "hostname": check_hostname,
        "nameservers": check_nameservers,
        "search_domain": check_domain,
        "timezone": check_timezone,
        "mounts": check_mounts,
        "devices": check_devices,
    }
    if key == "nics":
        return check_nics(value, check_network)
    if key not in checks:
        raise Refused(f"{key} is not a light machine setting.")
    return checks[key](value)


def options_of(spec: dict[str, Any]) -> dict[str, Any]:
    """Every option of a checked spec, a missing one as before."""
    return {k: spec.get(k, DEFAULTS[k]) for k in OPTION_KEYS}


def cross_checked(spec: dict[str, Any]) -> dict[str, Any]:
    """What only holds for the choices together."""
    o = options_of(spec)
    if not o["privileged"] and (o["mknod"] or o["mounts"]):
        raise Refused("Making device nodes and NFS/SMB mounts inside need Privileged.")
    if o["nics"] and o["nics"][0]["network"] != spec["network"]:
        spec["network"] = o["nics"][0]["network"]
    places = [d["path"] for d in o["disks"]] + [f"/mnt/{s['target']}" for s in spec.get("shares", [])]
    for i, a in enumerate(places):
        for b in places[i + 1 :]:
            if a == b or a.startswith(b + "/") or b.startswith(a + "/"):
                raise Refused(f"{a} and {b} can't be inside each other.")
    return spec


def grown(old: dict[str, Any], new: dict[str, Any]) -> None:
    """A disk's size limit only grows (a disk is never made smaller); 0 is no limit."""

    def smaller(was: int, now: int) -> bool:
        return bool(was) and bool(now) and now < was

    if smaller(old.get("disk_gb", 0), new.get("disk_gb", 0)):
        raise Refused(f"The disk can only grow: it has {old['disk_gb']} GB now.")
    sizes = {d["id"]: d["size_gb"] for d in old.get("disks", [])}
    for d in new.get("disks", []):
        if smaller(sizes.get(d["id"], 0), d["size_gb"]):
            raise Refused(f"A disk can only grow: {d['path']} has {sizes[d['id']]} GB now.")


def needs_admin(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """The risky changes this asks for: turning Privileged on, or a device given or changed."""
    out = []
    if new.get("privileged") and not old.get("privileged"):
        out.append("privileged")
    had = old.get("devices", [])
    if any(d not in had for d in new.get("devices", [])):
        out.append("devices")
    return out


# --- what LXC is told ---------------------------------------------------------------------------


def nic_list(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """The interfaces: those chosen, else the one interface a machine always had."""
    nics = options_of(spec)["nics"]
    return nics or [
        {"network": spec["network"], "name": "", "mac": "", "vlan": 0, "mtu": 0, "rate_mbps": 0, "up": True}
    ]


def pair_name(name: str, index: int) -> str:
    """The host side of interface `index`: fixed, so its rate limit can be set (up to 15 characters)."""

    return f"vkb{hashlib.sha256(name.encode()).hexdigest()[:8]}{index}"


def nic_lines(spec: dict[str, Any], links: list[str], hwaddr: Any) -> list[tuple[str, str]]:
    """The network interfaces. A machine with no interfaces chosen keeps its four lines as before."""
    out: list[tuple[str, str]] = []
    nics = options_of(spec)["nics"]
    for i, n in enumerate(nic_list(spec)):
        p = f"lxc.net.{i}."
        out += [(p + "type", "veth"), (p + "link", links[i] if i < len(links) else links[0])]
        if n["up"]:
            out.append((p + "flags", "up"))
        mac = n["mac"] or hwaddr(spec["name"], i)
        out.append((p + "hwaddr", mac))
        if not nics:
            break
        out.append((p + "name", n["name"]))
        if n["mtu"]:
            out.append((p + "mtu", str(n["mtu"])))
        if n["vlan"]:
            out.append((p + "veth.vlan.id", str(n["vlan"])))
        if n["rate_mbps"]:
            out.append((p + "veth.pair", pair_name(spec["name"], i)))
        for v in (4, 6):
            if n[f"ip{v}"] == "static":
                out.append((p + f"ipv{v}.address", n[f"ip{v}_address"]))
                if n[f"gw{v}"]:
                    out.append((p + f"ipv{v}.gateway", n[f"gw{v}"]))
    return out


def cpu_quota(spec: dict[str, Any]) -> str:
    limit = options_of(spec)["cpu_limit"]
    cores = min(float(spec["cpus"]), float(limit)) if limit else spec["cpus"]
    return f"{round(cores * 100000)} 100000"


def size_lines(spec: dict[str, Any]) -> list[tuple[str, str]]:
    o = options_of(spec)
    out = [("lxc.cgroup2.memory.max", str(spec["memory_mb"] * 1024 * 1024))]
    if o["swap_mb"] >= 0:
        out.append(("lxc.cgroup2.memory.swap.max", str(o["swap_mb"] * 1024 * 1024)))
    out.append(("lxc.cgroup2.cpu.max", cpu_quota(spec)))
    if o["cpu_weight"] != DEFAULTS["cpu_weight"]:
        out.append(("lxc.cgroup2.cpu.weight", str(o["cpu_weight"])))
    out.append(("lxc.cgroup2.pids.max", str(o["pids_max"])))
    return out


def start_lines(spec: dict[str, Any]) -> list[tuple[str, str]]:
    o = options_of(spec)
    out = [("lxc.start.auto", "1" if spec["autostart"] else "0")]
    if o["start_order"]:
        out.append(("lxc.start.order", str(o["start_order"])))
    if o["start_delay"]:
        out.append(("lxc.start.delay", str(o["start_delay"])))
    if o["tty_count"] >= 0:
        out.append(("lxc.tty.max", str(o["tty_count"])))
    if not o["console"]:
        out.append(("lxc.console.path", "none"))
    return out


FUSE_DEVICE = "c 10:229 rwm"
# LXC's common.conf list (null, zero, full, tty, console, ptmx, random, urandom, pts). userns.conf
# empties it for containers with their own account numbers, which leaves every device open to the
# cgroup (the user namespace keeps them from making nodes). One allow line turns the cgroup into an
# allow-list of only that line, so /dev/null would be refused and systemd inside fails: these come first.
BASE_DEVICES = tuple(f"c {d} rwm" for d in ("1:3", "1:5", "1:7", "5:0", "5:1", "5:2", "1:8", "1:9", "136:*"))


def device_lines(spec: dict[str, Any], placed: dict[str, Any]) -> list[tuple[str, str]]:
    """Extra disks, FUSE and the devices given: mount lines from root's own copies (placed)."""
    o = options_of(spec)
    out: list[tuple[str, str]] = []
    for d in o["disks"]:
        src = placed.get("disks", {}).get(d["id"])
        if src:
            opts = "bind,create=dir,nosuid,nodev" + (",ro" if d["read_only"] else "")
            out.append(("lxc.mount.entry", f"{src} {d['path'][1:]} none {opts} 0 0"))
    if o["fuse"]:
        out.append(("lxc.cgroup2.devices.allow", FUSE_DEVICE))
        out.append(("lxc.mount.entry", "/dev/fuse dev/fuse none bind,create=file,optional 0 0"))
    for dev in o["devices"]:
        node = placed.get("devices", {}).get(dev["path"])
        if node:
            kind, major, minor, src = node
            out.append(("lxc.cgroup2.devices.allow", f"{kind} {major}:{minor} {'r' if dev['read_only'] else 'rw'}"))
            out.append(("lxc.mount.entry", f"{src} {dev['path'][1:]} none bind,create=file 0 0"))
    allows = [i for i, (k, _v) in enumerate(out) if k == "lxc.cgroup2.devices.allow"]
    if allows and not o["privileged"]:  # privileged keeps common.conf's list (debian.common.conf)
        out[allows[0] : allows[0]] = [("lxc.cgroup2.devices.allow", d) for d in BASE_DEVICES]
    if placed.get("seccomp"):
        out.append(("lxc.seccomp.profile", placed["seccomp"]))
    if o["privileged"] and not o["mknod"]:
        out.append(("lxc.cap.drop", "mknod"))
    return out


FUSE_MOUNTS = "mount fstype=fuse*,"
NFS_MOUNTS = "mount fstype=nfs*,"
CIFS_MOUNTS = "mount fstype=cifs,"


def apparmor_extra(spec: dict[str, Any]) -> list[str]:
    o = options_of(spec)
    out = [FUSE_MOUNTS] if o["fuse"] else []
    if o["privileged"]:
        out += [NFS_MOUNTS] * ("nfs" in o["mounts"]) + [CIFS_MOUNTS] * ("cifs" in o["mounts"])
    return out


def keyctl_blocked(common: str) -> str:
    """LXC's own seccomp list with keyctl answered "not there" (as container hosts
    commonly do), so systemd falls back instead of failing."""
    text = common if common.endswith("\n") else common + "\n"
    if "[all]" not in text:
        text += "[all]\n"
    return text + "keyctl errno 38\n"
