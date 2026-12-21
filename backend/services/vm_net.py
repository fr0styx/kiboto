"""Which networks a virtual machine can join: the home bridge, other real bridges, or the private
network (NAT, QEMU's user networking).

Docker makes bridges of its own (docker0, br-<12 hex>) whose members are only the veth ends of
containers. A machine put there sat on a container network instead of the home network, and as the
scan sorted names, "br-..." came before "br0" and was picked first. Those are never offered, and
the host door refuses them too (host_door._vm_tap).

No heavy imports here: the host door, which runs as root, reads the same rule.
"""

from __future__ import annotations

import os
import re
from typing import Any

SRV = "srv."  # the server texts' key prefix in the locale files

NAT = "nat"
NET_DIRS = ("/host/sys/class/net", "/sys/class/net")
OWN_NET_DIR = "/sys/class/net"  # the bridges in Kiboto's own network namespace
TUN = "/dev/net/tun"
_DOCKER_NET = re.compile(r"br-[0-9a-f]{12}")
# the bridge Kiboto makes for one VLAN of a bridge (vm_tap): a machine's adapter is put there by
# its VLAN number, never chosen as a network of its own
VLAN_BRIDGE = re.compile(r"kbb[0-9a-f]{4}v[0-9]{1,4}")
# the links Kiboto makes itself (vm_tap): a VLAN bridge (kbb...), a VLAN link (kbv...) and a
# machine's tap (kbt...). Never a network a machine is put on by name, even when no such link is
# there yet: it would join one Kiboto makes and takes away for other machines.
OWN_LINK = re.compile(r"kb[bv][0-9a-f]{4}v[0-9]{1,4}|kbt[0-9a-f]{8}(n[1-3])?")


def own_link(name: str) -> bool:
    """`name` has the shape of a link Kiboto makes for machines (OWN_LINK)."""
    return bool(OWN_LINK.fullmatch(str(name)))


def _members(net_dir: str, bridge: str) -> list[str]:
    try:
        return sorted(os.listdir(os.path.join(net_dir, bridge, "brif")))
    except OSError:
        return []


def is_container_bridge(name: str, net_dir: str = "/sys/class/net") -> bool:
    """docker0, a Docker network's br-<12 hex>, or a bridge whose members are all veth ends."""
    if name == "docker0" or _DOCKER_NET.fullmatch(name):
        return True
    members = _members(net_dir, name)
    return bool(members) and all(m.startswith("veth") for m in members)


def _is_bridge(net_dir: str, iface: str) -> bool:
    return os.path.isdir(os.path.join(net_dir, iface, "bridge")) or iface.startswith(("br", "virbr"))


def bridges_in(net_dir: str) -> list[str]:
    """The bridges a machine may join in one sysfs net folder."""
    try:
        names = os.listdir(net_dir)
    except OSError:
        return []
    return sorted(
        n
        for n in names
        if _is_bridge(net_dir, n) and not is_container_bridge(n, net_dir) and not VLAN_BRIDGE.fullmatch(n)
    )


def vlan_aware(net_dir: str, bridge: str) -> bool:
    """The bridge filters by VLAN already (its owner set it up so): a machine's port gets its VLAN
    number as the one it sends and receives untagged."""
    try:
        with open(os.path.join(net_dir, bridge, "bridge", "vlan_filtering"), encoding="ascii") as f:
            return f.read().strip() == "1"
    except OSError:
        return False


def vlan_port(net_dir: str, bridge: str) -> str:
    """The bridge's one port to the network (a network card or a bond), which a VLAN link is made
    on; "" when it has none or more than one (then there is no single way out for the tag)."""
    ports = [
        m
        for m in _members(net_dir, bridge)
        if os.path.exists(os.path.join(net_dir, m, "device")) or os.path.isdir(os.path.join(net_dir, m, "bonding"))
    ]
    return ports[0] if len(ports) == 1 else ""


def vlan_ok(net_dir: str, bridge: str) -> bool:
    """A machine's adapter on this bridge can have a VLAN number."""
    return vlan_aware(net_dir, bridge) or bool(vlan_port(net_dir, bridge))


def _default_route_iface(proc_root: str = "/proc") -> str:
    try:
        with open(os.path.join(proc_root, "net", "route"), encoding="ascii", errors="replace") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if len(parts) > 2 and parts[1] == "00000000":
                    return parts[0]
    except OSError:
        return ""
    return ""


def _has_port(net_dir: str, bridge: str) -> bool:
    """A real network port is a member: the bridge reaches the home network."""
    return any(os.path.exists(os.path.join(net_dir, m, "device")) for m in _members(net_dir, bridge))


def bridge_kind(net_dir: str, bridge: str, route_iface: str) -> str:
    """ "home" for the bridge the NAS reaches its network through, else "other"."""
    return "home" if bridge == route_iface or _has_port(net_dir, bridge) else "other"


def _net_dir() -> str:
    return next((d for d in NET_DIRS if os.path.isdir(d)), NET_DIRS[-1])


def tun_usable(tun: str = TUN) -> bool:
    """A machine can be given a network card on a bridge (QEMU needs /dev/net/tun, read-write)."""
    return os.path.exists(tun) and os.access(tun, os.R_OK | os.W_OK)


def unusable_why(bridge: str, tun_ok: bool, own_dir: str = OWN_NET_DIR) -> str:
    """Why a machine set to this bridge would start on the private network instead: "no_tun"
    (Kiboto runs without /dev/net/tun, as in a container without it), "not_here" (the bridge is the
    host's, outside Kiboto's own network namespace, as in a container on Docker's network), or ""."""
    if not tun_ok:
        return "no_tun"
    return "" if os.path.isdir(os.path.join(own_dir, bridge)) else "not_here"


def networks(
    net_dir: str | None = None, route_iface: str | None = None, own_dir: str = OWN_NET_DIR, tun_ok: bool | None = None
) -> list[dict[str, Any]]:
    """[{"id": "nat", "kind": "nat"}, {"id": "br0", "kind": "home"}, ...]: the home bridge first.
    A bridge a machine could not really join here also says `usable: False` and `why`."""
    nd = net_dir or _net_dir()
    route = _default_route_iface() if route_iface is None else route_iface
    tun = tun_usable() if tun_ok is None else tun_ok
    found: list[dict[str, Any]] = []
    for b in bridges_in(nd):
        net: dict[str, Any] = {"id": b, "kind": bridge_kind(nd, b, route), "vlan": vlan_ok(nd, b)}
        why = unusable_why(b, tun, own_dir)
        if why:
            net.update(usable=False, why=why)
        found.append(net)
    found.sort(key=lambda n: (n["kind"] != "home", n["id"]))
    return [{"id": NAT, "kind": "nat"}, *found]


def home_network(nets: list[dict[str, Any]] | None = None) -> str:
    """The home bridge when there is one, else the private network."""
    nets = networks() if nets is None else nets
    return next((n["id"] for n in nets if n.get("kind") == "home"), NAT)


def default_network(nets: list[dict[str, Any]] | None = None, wants_home: bool = False) -> str:
    """For a new machine: the private network (it reaches the internet, nothing at home reaches it).
    A machine whose catalog entry or preset needs the home network (Home Assistant OS finds lights
    and speakers only there) gets the home bridge when there is one. Machines made before keep the
    network they have."""
    return home_network(nets) if wants_home else NAT


def view(vm: dict[str, Any], running: bool) -> dict[str, Any]:
    """The network a machine is on: while it runs, the one it really got; else the one chosen.
    fell_back is true when a bridge was chosen and the machine got the private network instead."""
    chosen = str(vm.get("bridge") or NAT)
    if running and vm.get("network_mode"):
        mode = "bridge" if vm.get("network_mode") == "bridge" else NAT
    else:
        mode = NAT if chosen == NAT else "bridge"
    fell_back = bool(running and chosen != NAT and mode == NAT)
    note_key = None
    if fell_back:
        note_key = SRV + "vmx_net_fell_back"
    elif mode == NAT:
        note_key = SRV + "vmx_net_private"
    return {
        "mode": mode,
        "bridge": chosen if mode == "bridge" else None,
        "chosen": chosen,
        "fell_back": fell_back,
        "note_key": note_key,
        "note_params": {"bridge": chosen} if fell_back else {},
    }
