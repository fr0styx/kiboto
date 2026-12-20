"""A virtual machine's network adapters as tap devices on a bridge, each with an optional VLAN number.

The host door runs this as root for a web process without root (ADR 0006: vm.tap_at and
vm.tap_remove); Companion running as root runs it itself. Adapter 0 keeps the name it always had
(kbt + 8 hex), adapters 1 to 3 add n1 to n3.

A VLAN number on a bridge that already filters by VLAN (its owner set vlan_filtering) is the port's
untagged VLAN there (PVID). Kiboto's own bridge (br0, Network › Ports and wiring) does not filter,
and turning filtering on would change what the NAS itself sends and receives on it. So, as a
plain-bridge setup does elsewhere, the VLAN gets its own link on the bridge's one network port
(kbv…, 802.1Q) and a small bridge of its own (kbb…) that the machine's tap joins. Neither has an
address (IPv6 is off on both), and br0 and the NAS's own network stay as they are. A VLAN number
the NAS itself already uses on that port or bridge is refused: its traffic would move away from it.
The VLAN link and bridge go when their last machine's tap goes.

No heavy imports here: the host door, which runs as root, loads it.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import threading
from collections.abc import Callable
from typing import Any

from backend.services import vm_net

NET = "/sys/class/net"
PROC_VLAN = "/proc/net/vlan"
MAX_ADAPTERS = 4
BASE = re.compile(r"kbt[0-9a-f]{8}")
TAP = re.compile(r"kbt[0-9a-f]{8}(n[1-3])?")
VLAN_LINK = re.compile(r"kbv[0-9a-f]{4}v[0-9]{1,4}")
_LOCK = threading.Lock()  # one change of taps and VLAN bridges at a time: a bridge's last tap going
# while another machine joins it must not take the bridge away under the new one

Run = Callable[[list[str]], Any]


def tap_name(vm_id: str, index: int = 0) -> str:
    """The tap device of a machine's adapter `index` (0 to 3)."""
    base = "kbt" + hashlib.sha256(vm_id.encode()).hexdigest()[:8]
    return base if index == 0 else f"{base}n{index}"


def name_fits(name: str, index: int) -> bool:
    """`name` is a machine's tap name for adapter `index`, nothing else."""
    return bool(BASE.fullmatch(name[:11])) and name[11:] == ("" if index == 0 else f"n{index}")


def vlan_links(bridge: str, vlan: int) -> tuple[str, str]:
    """(VLAN link, VLAN bridge) Kiboto makes for VLAN `vlan` of `bridge`: at most 12 characters."""
    h = hashlib.sha256(bridge.encode()).hexdigest()[:4]
    return f"kbv{h}v{vlan}", f"kbb{h}v{vlan}"


def checked_vlan(vlan: Any) -> int:
    """0 for no VLAN, else 1 to 4094; anything else (a bool, text, 4095) is refused."""
    if type(vlan) is not int or not (vlan == 0 or 1 <= vlan <= 4094):
        raise ValueError("A VLAN number is between 1 and 4094.")
    return vlan


def _read(path: str) -> str:
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def vid_of(link: str, proc: str | None = None) -> int:
    """The VLAN number of a VLAN link (from /proc/net/vlan/<link>), -1 for any other link."""
    m = re.search(r"\bVID:\s*(\d+)", _read(os.path.join(proc or PROC_VLAN, link)))
    return int(m.group(1)) if m else -1


def _uppers(net: str, link: str) -> list[str]:
    try:
        return sorted(n[len("upper_") :] for n in os.listdir(os.path.join(net, link)) if n.startswith("upper_"))
    except OSError:
        return []


def host_uses(net: str, links: tuple[str, ...], vlan: int, ours: str, proc: str | None = None) -> str:
    """A VLAN link of the NAS's own with that number on one of `links` (the port or the bridge),
    or "": a second one would take that VLAN's traffic away from the NAS."""
    for link in links:
        for up in _uppers(net, link):
            if up != ours and vid_of(up, proc) == vlan:
                return up
    return ""


def _members(net: str, bridge: str) -> list[str]:
    try:
        return sorted(os.listdir(os.path.join(net, bridge, "brif")))
    except OSError:
        return []


def _master(net: str, link: str) -> str:
    path = os.path.join(net, link, "master")
    return os.path.basename(os.path.realpath(path)) if os.path.exists(path) else ""


def _no_ipv6(link: str) -> None:
    """No address of the NAS's own on a VLAN it only carries for machines (not even link-local)."""
    with contextlib.suppress(OSError), open(f"/proc/sys/net/ipv6/conf/{link}/disable_ipv6", "w") as f:
        f.write("1")


def _ip(run: Run, *args: str) -> None:
    r = run(["ip", *args])
    if getattr(r, "returncode", 0) != 0:
        raise RuntimeError(f"ip {' '.join(args[:2])}: {(getattr(r, 'stderr', '') or '').strip()[-200:]}")


def _bridge_cmd(run: Run, *args: str) -> None:
    r = run(["bridge", *args])
    if getattr(r, "returncode", 0) != 0:
        raise RuntimeError(f"bridge {' '.join(args[:2])}: {(getattr(r, 'stderr', '') or '').strip()[-200:]}")


def _default_run(cmd: list[str]) -> Any:
    from backend.proc import run_bounded

    return run_bounded(cmd, timeout=15, capture_output=True, text=True)


def _vlan_bridge(bridge: str, vlan: int, run: Run, net: str) -> str:
    """The VLAN bridge for `vlan` on a plain bridge, made when it is not there yet."""
    port = vm_net.vlan_port(net, bridge)
    if not port:
        raise ValueError(f"{bridge} has no single network port to carry VLAN {vlan}.")
    link, vbr = vlan_links(bridge, vlan)
    used = host_uses(net, (port, bridge), vlan, link)
    if used:
        raise ValueError(f"This NAS uses VLAN {vlan} itself ({used}), so a machine cannot be put on it.")
    if not os.path.exists(os.path.join(net, link)):
        _ip(run, "link", "add", "link", port, "name", link, "type", "vlan", "id", str(vlan))
        _no_ipv6(link)
    if not os.path.exists(os.path.join(net, vbr)):
        _ip(run, "link", "add", "name", vbr, "type", "bridge")
        _no_ipv6(vbr)
    _ip(run, "link", "set", "dev", link, "master", vbr)
    _ip(run, "link", "set", "dev", link, "up")
    _ip(run, "link", "set", "dev", vbr, "up")
    return vbr


def make(name: str, bridge: str, vlan: int, owner: str, run: Run | None = None, net: str = NET) -> str:
    """Puts the tap `name` (made again if it is there) on `bridge`, or on that bridge's VLAN `vlan`
    (0: none), owned by `owner`. Returns the bridge the tap joined."""
    run = run or _default_run
    with _LOCK:
        _remove(name, run, net)
        master, pvid = bridge, []
        if vlan and vm_net.vlan_aware(net, bridge):
            default = _read(os.path.join(net, bridge, "bridge", "default_pvid")).strip() or "1"
            pvid = [["vlan", "add", "dev", name, "vid", str(vlan), "pvid", "untagged"]]
            if default not in ("0", str(vlan)):
                pvid.append(["vlan", "del", "dev", name, "vid", default])
        elif vlan:
            master = _vlan_bridge(bridge, vlan, run, net)
        _ip(run, "tuntap", "add", "dev", name, "mode", "tap", "user", owner)
        _ip(run, "link", "set", "dev", name, "master", master)
        for step in pvid:
            _bridge_cmd(run, *step)
        _ip(run, "link", "set", "dev", name, "up")
        return master


def _remove(name: str, run: Run, net: str) -> None:
    if not os.path.exists(os.path.join(net, name)):
        return
    master = _master(net, name)
    run(["ip", "link", "del", "dev", name])
    if not vm_net.VLAN_BRIDGE.fullmatch(master):
        return
    left = _members(net, master)
    if any(TAP.fullmatch(m) for m in left):  # another machine is still on that VLAN
        return
    run(["ip", "link", "del", "dev", master])
    for m in left:
        if VLAN_LINK.fullmatch(m):
            run(["ip", "link", "del", "dev", m])


def remove(name: str, run: Run | None = None, net: str = NET) -> None:
    """Takes the tap away, and the VLAN bridge and link it was on once no machine's tap is left there."""
    with _LOCK:
        _remove(name, run or _default_run, net)
