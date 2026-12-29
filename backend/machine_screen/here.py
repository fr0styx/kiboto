"""What the machine's own screen finds out without asking Kiboto: the address, the network, the drives
and the picture device, all read from /proc and /sys. No socket is opened and no drive is woken."""

from __future__ import annotations

import fcntl
import glob
import os
import re
import socket
import struct
from typing import Any, NamedTuple

from backend.machine_screen import words

PROC, SYS = "/proc", "/sys"
FB = "/dev/fb0"
FBIOGET_VSCREENINFO, FBIOGET_FSCREENINFO = 0x4600, 0x4602
LEAST = (640, 480)  # a smaller one is a front panel, not a screen for people
SHORT_ON = "/etc/systemd/system/kiboto.service.wants/kiboto-address.service"
APPS = ("docker", "br-", "veth", "virbr", "lxc", "tap", "vnet", "kb-", "tailscale", "wg", "lo")


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _ip(hexed: str) -> int:
    """An address as /proc/net/route writes it (the bytes in the machine's own order)."""
    return struct.unpack("!I", struct.pack("=I", int(hexed, 16)))[0]


def _routes() -> list[tuple[str, int, int, int, int]]:
    """(card, network, mask, metric, gateway) of every route."""
    out = []
    for line in _read(f"{PROC}/net/route").splitlines()[1:]:
        p = line.split()
        if len(p) > 7:
            out.append((p[0], _ip(p[1]), _ip(p[7]), int(p[6]), _ip(p[2])))
    return out


def _own() -> list[int]:
    """The machine's own IPv4 addresses (the kernel's table marks them "host LOCAL")."""
    out: list[int] = []
    last = ""
    for line in _read(f"{PROC}/net/fib_trie").splitlines():
        found = re.search(r"\|-- (\d+\.\d+\.\d+\.\d+)", line)
        if found:
            last = found.group(1)
        elif "/32 host LOCAL" in line and last:
            n = struct.unpack("!I", socket.inet_aton(last))[0]
            if n not in out:
                out.append(n)
    return out


class Net(NamedTuple):
    """The card people at home reach the machine at, its address and network, and its router ("" without)."""

    card: str = ""
    address: str = ""
    network: str = ""
    router: str = ""


def _dotted(n: int) -> str:
    return socket.inet_ntoa(struct.pack("!I", n))


def _by_a_port(card: str, deep: int = 4) -> bool:
    """Whether a card is a port of the machine, or a bond, bridge or VLAN that lies on one. The bridges of
    apps and light machines lie on none, and nobody at home reaches their addresses."""
    base = f"{SYS}/class/net/{card}"
    if os.path.exists(f"{base}/device"):
        return True
    below = [os.path.basename(p)[6:] for p in glob.glob(f"{base}/lower_*")]
    return deep > 0 and any(_by_a_port(name, deep - 1) for name in below)


def net() -> Net:
    """Where the default route goes, else the first network that a port of the machine is on."""
    routes = _routes()
    cards = [r[0] for r in sorted((r for r in routes if not r[2] and r[4]), key=lambda r: r[3])]
    cards += [r[0] for r in routes if not r[0].startswith(APPS) and _by_a_port(r[0])]
    own = _own()
    for card in cards:
        for name, at, mask, _metric, _gateway in routes:
            if name == card and mask:
                for address in own:
                    if address & mask == at:
                        router = next((_dotted(r[4]) for r in routes if r[0] == card and not r[2] and r[4]), "")
                        return Net(card, _dotted(address), f"{_dotted(at)}/{mask.bit_count()}", router)
    return Net()


def network() -> tuple[str, str]:
    """(card, address), ("", "") without a network."""
    found = net()
    return found.card, found.address


def plugged() -> bool | None:
    """Whether a network cable is in and something answers at its other end; None without a socket for one."""
    cards = [os.path.dirname(p) for p in glob.glob(f"{SYS}/class/net/*/device")]
    wired = [c for c in cards if not os.path.isdir(f"{c}/wireless") and not os.path.exists(f"{c}/phy80211")]
    return any(_read(f"{c}/carrier").strip() == "1" for c in wired) if wired else None


def short_address() -> bool:
    """Whether the address alone, without a number, will open Kiboto: the short address is switched on
    (its service is wanted at the start) and nothing listens on its two ports now."""
    if not os.path.lexists(SHORT_ON):
        return False
    rows = [r.split(None, 4) for name in ("tcp", "tcp6") for r in _read(f"{PROC}/net/{name}").splitlines()]
    return not any(len(r) > 3 and r[3] == "0A" and r[1][-5:] in (":0050", ":01BB") for r in rows)


def network_row(card: str) -> list[str]:
    if not card:
        return ["net", "Network", "Not connected"]
    base = f"{SYS}/class/net/{card}"
    if os.path.isdir(f"{base}/wireless") or os.path.exists(f"{base}/phy80211"):
        return ["wifi", "Network", "By Wi-Fi"]
    speed = _read(f"{base}/speed").strip()
    if not speed.isdigit() or speed == "0":
        return ["net", "Network", "By cable"]
    n = int(speed)
    return ["net", "Network", f"By cable, {n / 1000:g} Gb/s" if n >= 1000 else f"By cable, {n} Mb/s"]


def _below(name: str) -> set[str]:
    """The drives a block device lies on (a partition, an encrypted disk, a mirror)."""
    under = os.listdir(f"{SYS}/class/block/{name}/slaves") if os.path.isdir(f"{SYS}/class/block/{name}/slaves") else []
    if under:
        return {d for u in under for d in _below(u)}
    path = os.path.realpath(f"{SYS}/class/block/{name}")
    return {os.path.basename(os.path.dirname(path) if os.path.exists(f"{path}/partition") else path)}


def system_device() -> str:
    """What / is mounted from, as /proc names it (/dev/sda3, /dev/mapper/...)."""
    for line in _read(f"{PROC}/self/mountinfo").splitlines():
        left, _, right = line.partition(" - ")
        parts, more = left.split(), right.split()
        if len(parts) > 4 and parts[4] == "/" and len(more) > 1:
            return more[1]
    return ""


def system_drives() -> set[str]:
    device = system_device()
    return _below(os.path.basename(os.path.realpath(device))) if device else set()


def _place(name: str) -> list[Any]:
    """Where the drive is connected: the names (sda, sdb) can change places at a start."""
    path = os.path.realpath(f"{SYS}/block/{name}")
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", path)]


def drives() -> list[list[str]]:
    """The drives in the machine and their sizes, Kiboto's own last; without a name or a number."""
    own = system_drives()
    out, last = [], []
    for name in sorted(os.listdir(f"{SYS}/block") if os.path.isdir(f"{SYS}/block") else [], key=_place):
        if not re.fullmatch(r"sd[a-z]+|vd[a-z]+|nvme\d+n\d+|mmcblk\d+", name):
            continue
        if name in own:
            last = [["Kiboto", "sys"]]
            continue
        sectors = _read(f"{SYS}/block/{name}/size").strip()
        usb = "/usb" in os.path.realpath(f"{SYS}/block/{name}")
        if usb or _read(f"{SYS}/block/{name}/removable").strip() == "1" or not sectors.isdigit() or sectors == "0":
            continue
        out.append([words.size(int(sectors) * 512), "drive"])
    return shown(out + last)


def shown(bays: list[list[str]], most: int = 12) -> list[list[str]]:
    """As many as the picture has room for: empty bays go first, Kiboto's own drive stays."""
    own = [b for b in bays if b[1] == "sys"][:1]
    rest = [b for b in bays if b[1] != "sys"]
    while len(rest) + len(own) > most and any(b[1] == "free" for b in rest):
        rest.remove(next(b for b in rest if b[1] == "free"))
    return rest[: most - len(own)] + own


def uptime() -> float:
    try:
        return float(_read(f"{PROC}/uptime").split()[0])
    except (IndexError, ValueError):
        return 0.0


def look_of(fd: int) -> tuple[int, int, tuple[int, int, bool]]:
    """(width, height, (bytes per row, bits per pixel, red first)) of what the screen shows."""
    var = fcntl.ioctl(fd, FBIOGET_VSCREENINFO, bytes(160))
    fix = fcntl.ioctl(fd, FBIOGET_FSCREENINFO, bytes(128))
    w, h, _xv, _yv, _xo, _yo, bpp, _gray, red = struct.unpack_from("@9I", var)
    stride = struct.unpack_from("@16sLIIIIHHHI", fix)[-1]
    if bpp not in (16, 24, 32) or w * (bpp // 8) > stride:
        raise ValueError(f"a screen of {w}x{h} with {bpp} bits cannot be drawn on")
    return w, h, (stride, bpp, red == 0 and bpp != 16)


def screen_there() -> bool:
    """A picture device for people, and no graphics card saying that nothing is plugged in. A card that
    does not know (a remote console, an old one) counts as a screen."""
    if not os.path.exists(FB):
        return False
    found = re.findall(r"\d+", _read(f"{SYS}/class/graphics/fb0/virtual_size"))
    if len(found) != 2 or max(map(int, found)) < LEAST[0] or min(map(int, found)) < LEAST[1]:
        return False
    plugs = [_read(p).strip() for p in glob.glob(f"{SYS}/class/drm/card*-*/status")]
    return not plugs or any(p != "disconnected" for p in plugs)
