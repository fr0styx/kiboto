"""Host firewall (audit A13; off by default). Kiboto keeps one nftables table, "inet kiboto".

When it is on, the home network reaches everything on this machine, and the outside reaches only
the services the owner ticks. So nothing at home is shut out by a list that is missing a port, and
this page stays reachable from home whatever is ticked (the DLNA media server is for the devices
at home only: mesh VPN peers don't reach it either, and it is never opened to the outside). The
home network is the private address ranges, Tailscale's range, and the IPv6 network the machine
is on; on a machine installed from Kiboto's image, also the IPv4 networks its own ports were on at
its first start (HOME_FILE), so a home network on 100.64.0.0/10 is not shut out. A public network
is never recorded as home (OSIMAGE-9): a box plugged straight into the internet provider's line
would trust the provider's whole subnet. Such a network is noted instead, and the owner is asked at
their first sign-in which network is home (set_home; until then only this page answers from it).
A machine that recorded a public network before keeps it until the owner chooses, with a warning
on the Security page (home_question).
A port Docker publishes for an app is forwarded to its container, not received by the machine, so
the input rules never see it: a second chain drops such a connection when it comes from outside,
unless "apps" is ticked.

An app set to "Only through Kiboto's sign-in" (ADR 0010, kept in APPS_HOME_FILE by app_access.py)
is closed to every network: a connection to its web port is sent to Kiboto's sign-in for it (a
gate at home on a port of its own) before Docker's own forwarding sees it, and any connection that
still reaches its published ports is dropped, so the app is never reachable around the sign-in.
Its container's own addresses are closed the same way: a connection the machine would pass on to
them from any network is dropped (app_access.py keeps them current). Apps in other containers still
reach it (their bridges are left alone), and so does the gate itself (on this machine, not passed on).

At the machine's own screen (Help and repair) an administrator can let this page alone in from the network the
machine is on, until its next restart (LET_IN_FILE): root's mark, in memory, which nothing the web process does
can set.

Kiboto manages the firewall on a machine it runs (Kiboto OS), through the host door, and on a
system that says so with KIBOTO_OWNS_FIREWALL=1. In a container on Unraid or TrueNAS the host's
own firewall applies; the page says so and the switch stays off.

Beside this table, on or off, machine_forwarding keeps a few lines in Docker's DOCKER-USER chain
so machines on Kiboto's bridges are not dropped by Docker's forwarding policy."""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import Any

from backend import door
from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, atomic_write_text, read_json
from backend.services import headscale_state

LXC_BRIDGE = "lxcbr0"  # machine_forwarding.LXC_BRIDGE: light machines' own private network

STATE_FILE = os.path.join(DATA_DIR, "firewall.json")
# Left by Kiboto's install image (packaging/image/late.sh): a machine installed from it starts with
# the firewall on, home open and nothing open to the outside by default.
FROM_IMAGE = "/etc/kiboto/from-install-image"
# The IPv4 networks of the machine's own ports at its first start (record_home_networks), one per
# line; written by root, read by the web process too
HOME_FILE = "/etc/kiboto/home-networks"
# The host ports of apps set to "Home only" (backend/services/app_access.py keeps it): devices in the
# private network (Tailscale, NetBird) may not reach them; every other app's ports they may. Also
# "sign_in_only": [{name, web, gate, ports, addresses}] for the apps only Kiboto's sign-in lets people into
APPS_HOME_FILE = os.path.join(DATA_DIR, "firewall_apps_home.json")
TABLE = "kiboto"
LAN4 = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
MESH_V4 = "100.64.0.0/10"
MESH_V6 = "fd7a:115c:a1e0::/48"  # Tailscale's own IPv6 range
MESH_IFACES = ('"tailscale*"', '"wt*"')
LAN6 = ("fc00::/7", "fe80::/10")
IF_INET6 = "/proc/net/if_inet6"
NFT_PLACES = ("/usr/sbin/nft", "/sbin/nft")  # a service's PATH may leave the sbin folders out
# apps: no ports of its own; headscale: Kiboto's own remote access server, opened only while it is on
SERVICE_IDS = ("web", "ssh", "smb", "nfs", "iscsi", "webdav", "sftp", "tailscale", "apps", "headscale")
CHECK_EVERY_SECS = 900
# ports that are not the machine's own way onto the home network: loopback, containers' bridges and
# their ends, virtual machines' bridges and taps, VPNs
NOT_LAN = ("lo", "docker", "br-", "veth", "virbr", "lxcbr", "vnet", "kbt", "tap", "tun", "tailscale", "zt", "wg", "wt")
WIDEST_HOME = 16  # a wider network than a /16 is not a home's: it is never taken as one
PUBLIC_NOTE = "# public, not taken as home: "  # a HOME_FILE line for a public network seen at the first start
MAX_HOME = 8  # networks the owner may name as home
# "Let it in" at the machine's own screen: the one network this page alone is open to. /run is memory and root's: it
# is gone after a restart, and the web process can read it but not write it
LET_IN_FILE = "/run/kiboto-firewall/let-in"
NARROWEST = 30  # a /31 or /32 has nobody else on it

_loaded = {"text": ""}  # the rules this process last loaded: a change of the home network loads them again


def sftp_port() -> int:
    """SFTP's own port, as set under SFTP (2222 unless changed); only a port it can use counts."""
    from backend.config import DATA_DIR
    from backend.fsutil import read_json

    cfg = read_json(os.path.join(DATA_DIR, "sftp", "config.json"), {}) or {}
    try:
        port = int(cfg.get("port", 2222)) if isinstance(cfg, dict) else 2222
    except (TypeError, ValueError):
        return 2222
    return port if 1024 <= port <= 65535 else 2222


def services() -> dict[str, tuple[tuple[int, ...], tuple[int, ...]]]:
    """id -> (tcp ports, udp ports) of what can be opened to the outside. "web" is this page, on its
    plain port and on its HTTPS port."""
    from backend.config import SETTINGS

    web = tuple(
        sorted({int(getattr(SETTINGS, "port", 8082) or 8082), int(getattr(SETTINGS, "https_port", 8443) or 8443)})
    )
    webdav = int(getattr(SETTINGS, "webdav_port", 8084) or 8084)
    return {
        "web": (web, ()),
        "ssh": ((22,), ()),
        "smb": ((139, 445), ()),
        "nfs": ((111, 2049), (111, 2049)),
        "iscsi": ((3260,), ()),
        "webdav": ((webdav,), ()),
        "sftp": ((sftp_port(),), ()),  # the port it really uses (A8)
        "tailscale": ((), (41641,)),
        # Kiboto's own Headscale: its sign-in server and relay on 443, STUN on 3478
        "headscale": ((443,), (3478,)),
    }


def cleaned(st: dict[str, Any]) -> dict[str, Any]:
    """Only what the page offers, from whatever was sent: on or off, what the outside reaches, and
    the home network the owner chose (home_set: they chose; home: the networks beyond the private
    ranges, each one checked again)."""
    raw = st.get("outside")
    outside: dict[str, Any] = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {
        "enabled": st.get("enabled") is True,
        "outside": {k: outside.get(k) is True for k in SERVICE_IDS},
    }
    if st.get("home_set") is True:
        chosen = st.get("home")
        out["home_set"] = True
        out["home"] = list(home_networks(chosen if isinstance(chosen, list) else [])[0])
    return out


def home_networks(names: list[Any]) -> tuple[tuple[str, ...], list[str]]:
    """The networks the owner named as home, each as a network (an address gives its /24 at most:
    192.0.2.7 -> 192.0.2.0/24 is not guessed, it must be named); and the names that are not one:
    too wide, loopback, link-local or not IPv4. The private ranges are home anyway and are left out."""
    good: list[str] = []
    bad: list[str] = []
    lan = [ipaddress.IPv4Network(n) for n in LAN4]
    for name in names[: MAX_HOME * 2]:
        try:
            net = ipaddress.IPv4Network(str(name).strip(), strict=False)
        except ValueError:
            bad.append(str(name)[:64])
            continue
        if any(net.subnet_of(n) for n in lan):
            continue
        if not _homelike(net):
            bad.append(str(name)[:64])
        elif str(net) not in good:
            good.append(str(net))
    return tuple(good[:MAX_HOME]), bad


def state() -> dict[str, Any]:
    data = read_json(STATE_FILE, None)
    if data is None and os.path.exists(FROM_IMAGE):
        data = {"enabled": True}  # never set on this machine yet: on, as the install image starts it
    data = data if isinstance(data, dict) else {}
    if "outside" not in data and "services" in data:
        # Kept by a version before: the ticked services were open to the home network only, or to
        # every address. Only the second opened anything to the outside, and this page with it.
        everywhere = data.get("allow_from") == "anywhere"
        kept = data.get("services")
        old: dict[str, Any] = kept if isinstance(kept, dict) else {}
        # (apps' published ports were never closed by that version, so "every address" keeps them)
        data = {
            "enabled": data.get("enabled"),
            "outside": {k: everywhere and (k in ("web", "apps") or old.get(k) is True) for k in SERVICE_IDS},
        }
    return cleaned(data)


def onlink6() -> tuple[str, ...]:
    """The public IPv6 networks this machine has an address on. Devices at home use such addresses
    too, so they are part of the home network; a private or link-local one is in LAN6 already."""
    try:
        with open(IF_INET6, encoding="ascii") as f:
            lines = f.read().splitlines()
    except OSError:
        return ()
    found = set()
    for line in lines:
        parts = line.split()
        try:
            addr, length, scope = ipaddress.IPv6Address(int(parts[0], 16)), int(parts[2], 16), int(parts[3], 16)
        except (IndexError, ValueError):
            continue
        if scope == 0 and 48 <= length <= 64 and addr.is_global:
            found.add(str(ipaddress.IPv6Network((int(addr), length), strict=False)))
    return tuple(sorted(found))


def _public(net: ipaddress.IPv4Network) -> bool:
    """A network on the internet itself: outside the private ranges and the shared address range
    (100.64.0.0/10, behind a provider's shared address), so never taken as home by itself."""
    lan = [ipaddress.IPv4Network(n) for n in (*LAN4, MESH_V4)]
    return not any(net.subnet_of(n) for n in lan)


def _homelike(net: ipaddress.IPv4Network) -> bool:
    """A network that may be taken as home: not too wide, not loopback or link-local, and not in the
    private ranges already (those are home anyway)."""
    lan = [ipaddress.IPv4Network(n) for n in LAN4]
    return (
        net.prefixlen >= WIDEST_HOME
        and not (net.is_loopback or net.is_link_local or net.is_multicast or net.is_unspecified)
        and not any(net.subnet_of(n) for n in lan)
    )


def own_networks(run=subprocess.run) -> tuple[str, ...] | None:
    """The IPv4 networks this machine's own ports have an address on (`ip -j -4 addr`), not those of
    loopback, containers, virtual machines or VPNs. None when it cannot be read or there is none."""
    try:
        res = run(["ip", "-j", "-4", "addr", "show"], capture_output=True, text=True, timeout=10)
        links = json.loads(res.stdout or "[]") if res.returncode == 0 else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    found = set()
    for link in links if isinstance(links, list) else []:
        name = str(link.get("ifname") or "") if isinstance(link, dict) else ""
        if not name or name.startswith(NOT_LAN):
            continue
        for a in link.get("addr_info") or []:
            if not isinstance(a, dict) or a.get("family") != "inet" or a.get("scope") != "global":
                continue
            try:
                found.add(ipaddress.IPv4Network(f"{a['local']}/{int(a['prefixlen'])}", strict=False))
            except (KeyError, TypeError, ValueError):
                continue
    return tuple(str(n) for n in sorted(found)) or None


def _home_lines() -> list[str]:
    try:
        with open(HOME_FILE, encoding="utf-8") as f:
            return f.read().splitlines()
    except OSError:
        return []


def seen_public() -> tuple[str, ...]:
    """The public networks this machine's own ports were on at its first start (not taken as home)."""
    nets = []
    for line in _home_lines():
        if not line.startswith(PUBLIC_NOTE):
            continue
        try:
            net = ipaddress.IPv4Network(line[len(PUBLIC_NOTE) :].strip(), strict=True)
        except ValueError:
            continue
        if _homelike(net) and _public(net) and str(net) not in nets:
            nets.append(str(net))
    return tuple(nets)


def recorded() -> tuple[str, ...]:
    """The networks record_home_networks kept, each read again as a home-like IPv4 network (a public
    one only on a machine that recorded it before OSIMAGE-9)."""
    lines = _home_lines()
    nets = []
    for line in lines:
        try:
            net = ipaddress.IPv4Network(line.split("#", 1)[0].strip(), strict=True)
        except ValueError:
            continue
        if _homelike(net) and str(net) not in nets:
            nets.append(str(net))
    return tuple(nets)


def record_home_networks(run=subprocess.run) -> tuple[str, ...] | None:
    """Root, at the root service's start, once, on a machine installed from Kiboto's image whose
    firewall was never set: the networks its own ports are on become home too (outside the private
    ranges: a home network on 100.64.0.0/10 or a public range). Returns what was kept; None when it
    was not this machine's first start, or there was no network to read yet (tried at the next)."""
    if not os.path.exists(FROM_IMAGE) or os.path.lexists(HOME_FILE) or os.path.exists(STATE_FILE):
        return None
    nets = own_networks(run)
    if nets is None:
        return None
    homelike = [n for n in nets if _homelike(ipaddress.IPv4Network(n))]
    # a public network is never home by itself: the owner is asked at their first sign-in (OSIMAGE-9)
    kept = tuple(n for n in homelike if not _public(ipaddress.IPv4Network(n)))
    public = [n for n in homelike if n not in kept]
    text = "# The networks this machine's own ports were on at its first start: home to the firewall\n"
    os.makedirs(os.path.dirname(HOME_FILE), mode=0o755, exist_ok=True)
    part = f"{HOME_FILE}.part"
    with open(part, "w", encoding="utf-8") as f:
        f.write(text + "".join(f"{n}\n" for n in kept) + "".join(f"{PUBLIC_NOTE}{n}\n" for n in public))
    os.chmod(part, 0o644)
    os.replace(part, HOME_FILE)
    return kept


def home(
    onlink: tuple[str, ...] | None = None, st: dict[str, Any] | None = None
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The home network: (IPv4 ranges, IPv6 ranges). Beyond the private ranges: the networks the
    owner chose (`st`, the settings; read when not given), else those recorded at the first start."""
    st = state() if st is None else st
    extra = tuple(st.get("home") or ()) if st.get("home_set") else recorded()
    return (*LAN4, *extra), (*LAN6, *(onlink6() if onlink is None else onlink))


def _pending(st: dict[str, Any]) -> tuple[str, ...]:
    """The public networks seen at the first start while the owner has not said which network is
    home: this page answers from them, nothing else, so the owner can sign in and say."""
    return () if st.get("home_set") else seen_public()


def _marked() -> str:
    """The network in the mark; "" without one."""
    try:
        with open(LET_IN_FILE, encoding="ascii") as f:
            net = ipaddress.IPv4Network(f.read(64).strip(), strict=True)
    except (OSError, ValueError):
        return ""
    return str(net) if _homelike(net) and net.prefixlen <= NARROWEST else ""


def let_in() -> tuple[str, ...]:
    """The network this page alone was opened to at the machine's own screen, until the next restart, while the
    machine is on it."""
    net = _marked()
    return (net,) if net and net in (own_networks() or ()) else ()


def _moved(run: Any) -> bool:
    """The machine is on other networks now than the one in the mark (not: on none, or none that can be read)."""
    net = _marked()
    return bool(net) and net not in (own_networks(run) or (net,))


def let_page_in(network: str, run=subprocess.run) -> None:
    """Root, from Help and repair (help_guard.let_in): this page alone is let in from the network the machine is on,
    until its next restart. `network` is the one that screen named; it has to be one of this machine's own."""
    net = ipaddress.IPv4Network(network, strict=True)
    if not _homelike(net) or net.prefixlen > NARROWEST or str(net) not in (own_networks(run) or ()):
        raise ValueError("This machine is not on that network.")
    _mark_and_load(str(net), run)


def close_page_again(run=subprocess.run) -> None:
    """Root, from the same screen: as it was before let_page_in."""
    _mark_and_load("", run)


def _mark_and_load(network: str, run: Any) -> None:
    """The mark, and the rules with it; without the rules the mark goes back too."""
    st = state()
    if not st["enabled"]:  # off, or on as a trial that nobody kept yet
        raise ValueError("The firewall is not on.")
    before = _marked()
    _mark(network)
    loaded = False
    try:
        _load(st, run)
        loaded = True
    finally:  # ended from outside too (main): what the screen calls not done must not happen later
        if not loaded:
            _mark(before)


def _mark(network: str) -> None:
    if not network:
        with contextlib.suppress(FileNotFoundError):
            os.remove(LET_IN_FILE)
        return
    os.makedirs(os.path.dirname(LET_IN_FILE), mode=0o755, exist_ok=True)
    atomic_write_text(LET_IN_FILE, network + "\n", mode=0o644)  # no secret: Kiboto's page says it too


def home_question(st: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the page asks or warns about the home network: `ask` at the first sign-in when a public
    network was seen and not taken as home; `public_home`, the public networks a machine recorded as
    home before (the Security page warns until the owner chooses)."""
    st = state() if st is None else st
    chosen = bool(st.get("home_set"))
    public_home = [] if chosen else [n for n in recorded() if _public(ipaddress.IPv4Network(n))]
    seen = list(seen_public())
    now = home(st=st)[0]
    opened = [n for n in let_in() if n not in now]  # at the machine's own screen: asked, whatever was chosen before
    return {
        "ask": bool(opened) or (not chosen and bool(seen)),
        "seen": [*seen, *(n for n in opened if n not in seen)],
        "let_in": opened,
        "public_home": public_home,
        "chosen": chosen,
        "home": list(home(st=st)[0][len(LAN4) :]),
    }


def set_home(names: list[Any], run=subprocess.run, asked_from: str = "") -> dict[str, Any]:
    """The owner says which networks beyond the private ranges are home (an empty list: none). Kept
    with the firewall's settings and loaded when it is on; refused when it would shut the asker out."""
    from backend.errors import SaidError

    good, bad = home_networks(list(names or []))
    if bad:
        raise SaidError(
            f"Not a home network: {', '.join(bad[:3])}. Type a network like 198.51.100.0/24.",
            "fw_home_bad",
            nets=", ".join(bad[:3]),
        )
    st = cleaned({**state(), "home_set": True, "home": list(good)})
    if st["enabled"] and asked_from and not st["outside"]["web"] and not is_home(asked_from, st=st):
        raise SaidError(
            "You are connected from a network that would no longer be home. Add it, or tick "
            '"Kiboto (this page)" first, or you would shut yourself out.',
            "fw_home_self",
        )
    if st["enabled"] and capability()[0]:
        apply({**st, "answered": True}, run=run)
    atomic_write_json(STATE_FILE, st)
    return st


def is_home(address: str, onlink: tuple[str, ...] | None = None, st: dict[str, Any] | None = None) -> bool:
    """Whether a connection from this address is let in whatever is ticked, as the rules judge it.
    An address that cannot be read counts as home: it is used to warn, never to open anything."""
    try:
        ip = ipaddress.ip_address(str(address).split("%")[0])
    except ValueError:
        return True
    mapped = getattr(ip, "ipv4_mapped", None)
    ip = mapped or ip
    if ip.is_loopback:
        return True
    v4, v6 = home(onlink, st)
    if any(ip in ipaddress.ip_network(net) for net in (v4 if ip.version == 4 else v6)):
        return True
    # the rules let 100.64.0.0/10 in only through a mesh VPN's port, not on any port
    return ip.version == 4 and ip in ipaddress.ip_network(MESH_V4) and _via_mesh(str(ip))


def _route_dev(address: str, run=subprocess.run) -> str:
    """The port this machine reaches the address through ("" when that can't be read)."""
    try:
        res = run(["ip", "-j", "route", "get", address], capture_output=True, text=True, timeout=5)
        rows = json.loads(res.stdout or "[]") if res.returncode == 0 else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    return str(rows[0].get("dev") or "") if isinstance(rows, list) and rows and isinstance(rows[0], dict) else ""


def _via_mesh(address: str, run=subprocess.run) -> bool:
    """Whether this machine reaches the address through a mesh VPN's port (Tailscale, NetBird)."""
    return _route_dev(address, run).startswith(tuple(m.strip('"*') for m in MESH_IFACES))


def came_by_mesh(address: str, run=subprocess.run) -> bool:
    """Whether a request from this address, in a mesh VPN's range, came in through the mesh VPN.
    Read from the way back: Tailscale (tailscale*) and NetBird (wt*) route each of their devices
    through their own port, so the answer goes out where the request came in, as the rules let mesh
    peers in. The same ranges reached any other way (a provider's shared addresses, a container
    network) are outside. In a container (Kiboto Companion) requests arrive through Docker's bridge
    and the way back says nothing, so there the host itself must be on Tailscale (host_tailnets),
    and an address in 100.64.0.0/10, which carriers share between their customers too, must be one
    of the mesh VPN's own devices (mesh_peer_ips; A11-SEC-10): refused when that list can't be read."""
    if _via_mesh(address, run):
        return True
    from backend import runtime

    if not runtime.in_container():
        return False
    try:
        ip = ipaddress.ip_address(str(address).split("%")[0])
    except ValueError:
        return False
    if not any(ip in net for net in host_tailnets()):
        return False
    return ip.version == 6 or str(ip) in (mesh_peer_ips() or ())


PEERS_KEEP = 30.0  # seconds the mesh VPN's list of devices is kept
_PEERS: dict[str, Any] = {}  # "at": when the list was read (monotonic), "ips": what it said
_PEERS_LOCK = threading.Lock()


def mesh_peer_ips(now: float | None = None) -> frozenset[str] | None:
    """The addresses Tailscale (`tailscale status --json`: its peers and itself) and NetBird (when its
    container runs) list as their devices, kept PEERS_KEEP seconds; None when neither could be read."""
    at = time.monotonic() if now is None else now
    with _PEERS_LOCK:
        if "at" in _PEERS and at - _PEERS["at"] < PEERS_KEEP:
            return _PEERS["ips"]
    ts, nb = _tailscale_peer_ips(), _netbird_peer_ips()
    ips = None if ts is None and nb is None else frozenset((ts or set()) | (nb or set()))
    with _PEERS_LOCK:
        _PEERS.update(at=at, ips=ips)
    return ips


def _tailscale_peer_ips() -> set[str] | None:
    from backend.hardware.net import tailscale

    try:
        code, out = tailscale._run_tailscale_cmd(["status", "--json"], timeout=4.0)
        doc = json.loads(out.strip()) if code == 0 and out.strip().startswith("{") else None
    except (OSError, ValueError, RuntimeError):
        doc = None
    if not isinstance(doc, dict):
        return None
    peers = doc.get("Peer")
    nodes = [doc.get("Self"), *(peers.values() if isinstance(peers, dict) else ())]
    return {str(a) for n in nodes if isinstance(n, dict) for a in n.get("TailscaleIPs") or []}


def _netbird_peer_ips() -> set[str] | None:
    from backend.services import netbird

    try:
        if not netbird.container().get("running"):
            return None
        code, out = netbird._exec(["status", "--json"])
        doc = json.loads(out[out.index("{") :]) if code == 0 and "{" in out else None
    except (OSError, ValueError, RuntimeError, netbird.NetbirdError):
        doc = None
    if not isinstance(doc, dict):
        return None
    details = (doc.get("peers") or {}).get("details") or [] if isinstance(doc.get("peers"), dict) else []
    found = {str(p.get("netbirdIp") or "").split("/")[0] for p in details if isinstance(p, dict)}
    found.add(str(doc.get("netbirdIp") or "").split("/")[0])
    return found - {""}


def _host_tailscale_ports(sys_dir: str) -> list[str]:
    """The host's own Tailscale ports that are up (IFF_UP in their flags)."""
    try:
        names = sorted(n for n in os.listdir(sys_dir) if n.startswith(MESH_IFACES[0].strip('"*')))
    except OSError:
        return []
    up = []
    for name in names:
        try:
            with open(os.path.join(sys_dir, name, "flags"), encoding="utf-8") as fh:
                flags = int(fh.read().strip() or "0", 16)
        except (OSError, ValueError):
            continue
        if flags & 0x1:
            up.append(name)
    return up


def _host_v6_on(proc_net: str, ports: list[str]) -> list[ipaddress.IPv6Address]:
    try:
        with open(os.path.join(proc_net, "if_inet6"), encoding="utf-8", errors="replace") as fh:
            rows = [line.split() for line in fh]
    except OSError:
        return []
    out = []
    for parts in rows:
        if len(parts) == 6 and parts[5] in ports and len(parts[0]) == 32:
            with contextlib.suppress(ValueError):
                out.append(ipaddress.IPv6Address(bytes.fromhex(parts[0])))
    return out


def _host_local_v4(proc_net: str) -> list[ipaddress.IPv4Address]:
    """The host's own IPv4 addresses (fib_trie's "/32 host LOCAL" entries)."""
    try:
        with open(os.path.join(proc_net, "fib_trie"), encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return []
    out = []
    for before, line in zip(lines, lines[1:], strict=False):
        if "/32 host LOCAL" in line:
            with contextlib.suppress(ValueError):
                out.append(ipaddress.IPv4Address(before.strip().removeprefix("|--").strip()))
    return out


def host_tailnets(proc: str | None = None, sys_dir: str | None = None) -> list[Any]:
    """The Tailscale ranges the host itself is on, read from the host's /proc and /sys as mounted for
    Kiboto Companion (read only; process 1's network is the host's): none without an up tailscale*
    port. fd7a:115c:a1e0::/48 when that port holds an address in it; 100.64.0.0/10 when the host
    holds an IPv4 address there (the kernel does not say which port holds an IPv4 address)."""
    from backend import config

    proc_net = os.path.join(proc or config.HOST_PROC, "1", "net")
    ports = _host_tailscale_ports(sys_dir or os.path.join(config.HOST_SYS, "class", "net"))
    if not ports or not os.path.isdir(proc_net):
        return []
    v4, v6 = ipaddress.ip_network(MESH_V4), ipaddress.ip_network(MESH_V6)
    nets: list[Any] = []
    if any(a in v6 for a in _host_v6_on(proc_net, ports)):
        nets.append(v6)
    if any(a in v4 for a in _host_local_v4(proc_net)):
        nets.append(v4)
    return nets


def _owns() -> bool:
    from backend import runtime
    from backend.config import SETTINGS

    return runtime.managed_host() or bool(getattr(SETTINGS, "owns_firewall", False))


def _nft() -> str:
    return shutil.which("nft") or next((p for p in NFT_PLACES if os.path.exists(p)), "")


def capability() -> tuple[bool, str]:
    """(possible, why not) for managing the host's firewall from here."""
    if not _owns():
        return False, "host"
    if not _nft():
        return False, "no_nft"
    if door.available():  # the host door loads the rules: this process needs no permission of its own
        return True, ""
    try:
        with open("/proc/self/status", encoding="utf-8") as f:
            cap = next((int(line.split()[1], 16) for line in f if line.startswith("CapEff:")), 0)
    except (OSError, ValueError):
        cap = 0
    if not cap & (1 << 12):  # CAP_NET_ADMIN
        return False, "no_cap"
    return True, ""


def _set(items: tuple[Any, ...]) -> str:
    return "{ " + ", ".join(str(i) for i in items) + " }"


def home_only_app_ports() -> tuple[int, ...]:
    """The ports in APPS_HOME_FILE that are real ports (read at call time)."""
    data = read_json(APPS_HOME_FILE, {})
    ports = data.get("ports") if isinstance(data, dict) else None
    return tuple(sorted({p for p in ports or [] if isinstance(p, int) and 0 < p < 65536}))


def _port(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 < value < 65536 else None


def sign_in_only_apps() -> list[dict[str, Any]]:
    """The apps in APPS_HOME_FILE that only Kiboto's sign-in lets in, checked (read at call time)."""
    data = read_json(APPS_HOME_FILE, {})
    rows = data.get("sign_in_only") if isinstance(data, dict) else None
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        web, gate = _port(r.get("web")), _port(r.get("gate"))
        ports = tuple(sorted({p for p in (r.get("ports") or []) if _port(p)}))
        if web and gate and ports:
            addresses = _container_addresses(r.get("addresses"))
            out.append({"web": web, "gate": gate, "ports": ports, **({"addresses": addresses} if addresses else {})})
    return out


def _container_addresses(raw: Any) -> tuple[str, ...]:
    """The container addresses of a row: plain unicast IPv4 and IPv6 addresses only (the file is the
    web process's; nothing else ever reaches the rules)."""
    found = set()
    for value in raw if isinstance(raw, list) else []:
        try:
            ip = ipaddress.ip_address(str(value))
        except ValueError:
            continue
        if not (ip.is_loopback or ip.is_multicast or ip.is_unspecified or ip.is_link_local or ip.is_reserved):
            found.add(ip)
    return tuple(str(ip) for ip in sorted(found, key=lambda ip: (ip.version, ip)))


def _sign_in_only_nat() -> list[str]:
    """A connection to such an app's web port, from anywhere but another app, goes to its gate."""
    apps = sign_in_only_apps()
    if not apps:
        return []
    lines = ["  chain prerouting {", "    type nat hook prerouting priority -101; policy accept;"]
    for a in apps:
        lines.append(
            f'    iifname != {{ "docker0", "br-*" }} fib daddr type local tcp dport {a["web"]} '
            f"redirect to :{a['gate']}  # only through Kiboto's sign-in"
        )
    lines.append("  }")
    return lines


def _sign_in_only_drop() -> list[str]:
    ports = sorted({p for a in sign_in_only_apps() for p in a["ports"]})
    if not ports:
        return []
    return [
        f'    ct status dnat iifname != {{ "docker0", "br-*" }} meta l4proto {{ tcp, udp }} '
        f"ct original proto-dst {_set(tuple(ports))} drop  # only through Kiboto's sign-in"
    ]


def _sign_in_only_containers() -> list[str]:
    """The containers of such apps, at their own addresses: a connection the machine would pass on to
    them from anything but a container bridge is dropped (the gate reaches the app from this machine
    itself, which is no forwarded connection; apps on their Docker networks still reach it)."""
    found = {a for row in sign_in_only_apps() for a in row.get("addresses", ())}
    v4 = tuple(a for a in sorted(found) if ":" not in a)
    v6 = tuple(a for a in sorted(found) if ":" in a)
    keep = '"docker0", "br-*"'
    lines = [f"    iifname != {{ {keep} }} ip daddr {_set(v4)} drop  # only through Kiboto's sign-in"] if v4 else []
    if v6:
        lines.append(f"    iifname != {{ {keep} }} ip6 daddr {_set(v6)} drop  # only through Kiboto's sign-in")
    return lines


def _sign_in_only_input() -> list[str]:
    """Docker's own proxy also publishes an app's ports on the host's IPv6 address ([::]): those
    connections end here, in the input hook, not in forward, so the closed ports are dropped here
    too, for both address families (container bridges are judged above)."""
    ports = sorted({p for a in sign_in_only_apps() for p in a["ports"]})
    if not ports:
        return []
    return [f"    meta l4proto {{ tcp, udp }} th dport {_set(tuple(ports))} drop  # only through Kiboto's sign-in"]


def _home_network_only() -> list[str]:
    """Services for the devices at home only (the DLNA media server: TVs browse it without signing
    in): mesh VPN peers don't reach their ports, and they are never among the services the outside
    may be let in to (SERVICE_IDS)."""
    from backend.services.dlna_ssdp import HTTP_PORT, PORT

    return [
        f"    iifname {_set(MESH_IFACES)} tcp dport {HTTP_PORT} drop  # DLNA: devices at home only, not mesh peers",
        f"    iifname {_set(MESH_IFACES)} udp dport {PORT} drop  # DLNA: devices at home only, not mesh peers",
    ]


def tailnet_only() -> dict[str, tuple[tuple[int, ...], bool]]:
    """Services only the tailnet may reach, by id -> (tcp ports, on): Friends' Kiboto's listener
    (ADR 0028). While on, Tailscale peers in its ranges reach the port; the home network and the
    outside never do. While off, the rules do not name the port (nothing listens on it)."""
    from backend.services import peer_link

    return {"federation": ((peer_link.PORT,), peer_link.friends_enabled())}


def _tailnet_only_rules() -> list[str]:
    lines: list[str] = []
    for sid, (tcp, on) in tailnet_only().items():
        if on and tcp:
            ports = _set(tcp)
            lines += [
                f'    iifname "tailscale*" ip saddr {MESH_V4} tcp dport {ports} accept  # {sid}: the tailnet only',
                f'    iifname "tailscale*" ip6 saddr {MESH_V6} tcp dport {ports} accept  # {sid}: the tailnet only',
                f"    tcp dport {ports} drop  # {sid}: not from the home network or the outside",
            ]
    return lines


def fed_tunnel_rules() -> list[str]:
    """Friends' Kiboto's tunnels (ADR 0028 F3, fed_tunnel): each on its own bridge kbfed<8 hex>, which
    reaches the federation listener and nothing else here. Only while the switch is on."""
    from backend.services import peer_link

    if not peer_link.friends_enabled():
        return []
    ports = _set((peer_link.PORT,))
    return [
        f'    iifname "kbfed*" tcp dport {ports} accept  # federation: friends\' tunnels reach the listener',
        '    iifname "kbfed*" drop  # federation: friends\' tunnels reach nothing else here',
    ]


def _network_install() -> list[str]:
    """Install on a PC (ADR 0032): its block only while the network starter runs, on the port root
    marked for it; while off the rules are the same text as without the feature."""
    from backend.services import netboot_rules

    iface = netboot_rules.interface_on()
    return netboot_rules.firewall_lines(iface) if iface else []


def ruleset(st: dict[str, Any], onlink: tuple[str, ...] | None = None) -> str:
    """The nftables script for these settings. Replaces Kiboto's own table only."""
    v4, v6 = home(onlink, st)
    outside = st.get("outside") or {}
    web = services()["web"][0]
    pending = tuple(dict.fromkeys((*_pending(st), *(() if st.get("answered") else let_in()))))
    lines = [
        f"table inet {TABLE}",
        f"delete table inet {TABLE}",
        f"table inet {TABLE} {{",
        "  chain input {",
        "    type filter hook input priority 0; policy drop;",
        "    ct state established,related accept",
        "    ct state invalid drop",
        '    iif "lo" accept',
        "    ip protocol icmp accept",
        "    meta l4proto ipv6-icmp accept",
        # apps in containers reach Kiboto's own page (AI for apps, a tunnel app), no other service here
        f'    iifname {{ "docker0", "br-*" }} tcp dport {_set(web)} accept  # apps reach Kiboto',
        '    iifname { "docker0", "br-*" } drop  # container bridges cannot reach host services',
        *fed_tunnel_rules(),
        *_sign_in_only_input(),
        *_tailnet_only_rules(),
        *_network_install(),
        f"    ip saddr {_set(v4)} accept  # the home network",
        *(
            [
                f"    ip saddr {_set(pending)} tcp dport {_set(web)} accept  # this page only, until the owner says which network is home, or a restart"
            ]
            if pending
            else []
        ),
        *_home_network_only(),
        *([] if outside.get("apps") is True else _home_only_input()),
        f"    iifname {_set(MESH_IFACES)} ip saddr {MESH_V4} accept  # mesh VPN peers",
        f"    ip6 saddr {_set(v6)} accept  # the home network",
    ]
    for sid, (tcp, udp) in services().items():
        if outside.get(sid) is not True or (sid == "headscale" and not headscale_state.is_on()):
            continue
        for proto, ports in (("tcp", tcp), ("udp", udp)):
            if ports:
                lines.append(f"    {proto} dport {_set(ports)} accept  # {sid}, from outside")
    gates = tuple(sorted({a["gate"] for a in sign_in_only_apps()}))
    if outside.get("apps") is True and gates:
        lines.append(f"    tcp dport {_set(gates)} accept  # apps, from outside: through Kiboto's sign-in")
    lines.append("  }")
    lines += _forward(outside, v4, v6)
    lines += _sign_in_only_nat()
    lines.append("}")
    return "\n".join(lines) + "\n"


def _forward(outside: dict[str, Any], v4: tuple[str, ...], v6: tuple[str, ...]) -> list[str]:
    """What Docker publishes for an app reaches its container through the forward hook, after its
    address was rewritten (dnat): those connections end here when they come from outside (unless
    "apps" is ticked), and from anywhere for an app only Kiboto's sign-in lets in."""
    closed = _sign_in_only_drop() + _sign_in_only_containers()
    lines = [
        "  chain forward {",
        "    type filter hook forward priority -1; policy accept;",
        "    ct state established,related accept",
        # light machines sit on LXC's own private network: they reach out, nothing starts a connection
        # to them (IPv6 too, and from app containers; machine_forwarding covers IPv4 with the firewall off)
        f'    iifname != "{LXC_BRIDGE}" oifname "{LXC_BRIDGE}" ct state new drop  # light machines: no way in',
        *closed,
    ]
    if outside.get("apps") is not True:
        lines += [
            "    # mesh VPN peers to apps, except those set to home only",
            *_home_only_rule(),
            f"    ct status dnat iifname {_set(MESH_IFACES)} ip saddr {MESH_V4} accept",
            f"    ct status dnat ip saddr != {_set(v4)} drop  # an app's published port, from outside",
            f"    ct status dnat ip6 saddr != {_set(v6)} drop  # an app's published port, from outside",
        ]
    return [*lines, "  }"]


def _home_only_input() -> list[str]:
    """Published app ports on the host's IPv6 address ([::]) reach docker-proxy in input, not forward:
    block mesh VPN peers (IPv4 and IPv6) from reaching home-only apps here too."""
    ports = home_only_app_ports()
    if not ports:
        return []
    return [
        f"    iifname {_set(MESH_IFACES)} meta l4proto {{ tcp, udp }} th dport {_set(ports)} drop  # apps set to home only"
    ]


def _home_only_rule() -> list[str]:
    """Block DNATed traffic from mesh VPN interfaces (both IPv4 and IPv6) to home-only app ports."""
    ports = home_only_app_ports()
    if not ports:
        return []
    return [
        f"    ct status dnat iifname {_set(MESH_IFACES)} meta l4proto {{ tcp, udp }} "
        f"ct original proto-dst {_set(ports)} drop  # apps set to home only"
    ]


def apply(st: dict[str, Any], run=subprocess.run) -> None:
    """Loads the table (on) or removes it (off), through the host door where it runs (ADR 0006).
    Only called where capability() allows."""
    if run is subprocess.run:
        door.via("firewall.apply", _load, st=st)
    else:
        _load(st, run)
    _loaded["text"] = ruleset(st) if st["enabled"] else ""


def _load(st: dict[str, Any], run=subprocess.run) -> None:
    """`answered` in `st`: the owner has just said which networks are home (set_home). Then, with the firewall off, or
    on another network, the mark of let_page_in has done its work: it goes, and opens nothing later."""
    over = not st["enabled"] or st.get("answered") is True or _moved(run)
    script = ruleset(st) if st["enabled"] else f"table inet {TABLE}\ndelete table inet {TABLE}\n"
    res = run([_nft() or "nft", "-f", "-"], input=script, text=True, capture_output=True, timeout=15)
    if res.returncode != 0:
        raise RuntimeError("The firewall rules could not be loaded: " + (res.stderr or "").strip()[:300])
    if over:
        _mark("")


def save(
    enabled: bool, outside: dict[str, bool], run=subprocess.run, asked_from: str = "", trial: bool = False
) -> dict[str, Any]:
    """Keeps the settings and loads them. `asked_from` is the address the request came from: turning
    the firewall on from outside the home network without this page ticked would shut the asker out.
    With `trial` (the page) turning it on is tried first: the settings are kept only once the person
    keeps them (keep), and the machine turns it off again by itself when nobody does in time."""
    from backend.errors import SaidError

    possible, _why = capability()
    if enabled and not possible:
        raise ValueError("Kiboto can't manage this NAS's firewall from here.")
    wanted = {k: v for k, v in (outside or {}).items() if k in SERVICE_IDS}
    now = state()  # the home network the owner chose stays as it is
    st = cleaned({**now, "enabled": enabled, "outside": {**now["outside"], **wanted}})
    if st["enabled"] and asked_from and not st["outside"]["web"] and not is_home(asked_from):
        raise SaidError(
            'You are connected from outside your home network. Tick "Kiboto (this page)" first, '
            "or you would shut yourself out.",
            "fw_outside_self",
        )
    if possible and trial and st["enabled"] and not state()["enabled"]:
        _through("firewall.try_on", try_on, run, st=st)
        return state()  # still off: what is tried is root's until it is kept
    if possible:
        apply(st, run=run)
    atomic_write_json(STATE_FILE, st)
    return st


def reapply_at_start(run=subprocess.run) -> None:
    """After a restart the table is gone; load it again when the firewall is on."""
    st = state()
    if st["enabled"] and capability()[0]:
        apply(st, run=run)


def keep_current(run=subprocess.run) -> bool:
    """Loads the rules again when they would differ from the loaded ones: an internet provider
    changes a home's IPv6 network now and then, and the old one must not stay "home". The machine's own screen loads
    rules this process knows nothing of (let_page_in): they go when the machine has left that network."""
    st = state()
    if not st["enabled"] or not capability()[0] or (ruleset(st) == _loaded["text"] and not _moved(run)):
        return False
    apply(st, run=run)
    return True


def watch(sleep=time.sleep, rounds: int | None = None) -> None:
    """The loop behind keep_current, for a thread of its own."""
    from backend.config import logger

    done = 0
    while rounds is None or done < rounds:
        sleep(CHECK_EVERY_SECS)
        done += 1
        try:
            if keep_current():
                logger.info("[Firewall] The home network changed: the rules were loaded again")
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[Firewall] The rules could not be loaded again: %s", e)


# --- turning it on is a trial, as a change of the network is (hardware/net/managed.py) -------------
# Rules that shut the person out of this page would otherwise stay. The machine's own timer, not
# Kiboto, turns them off again when nobody keeps them from the page in time. What is tried is kept
# by root (TRIAL_FILE in root's folder on a machine Kiboto runs); firewall.json says "on" only once
# it is kept, so a restart in the middle of a trial starts with the firewall as it was before.
TRIAL_SECS = 60  # as long as a change of the network is tried (managed.DEFAULT_TRIAL)
TRIAL_FILE = os.path.join(DATA_DIR, "firewall_trial.json")
ROOT_TRIAL = "/var/lib/kiboto-door/firewall_trial.json"
TRIAL_UNIT = "kiboto-firewall-back"
TRIAL_GRACE = 20  # the timer may run a little late
TRIAL_BUSY = "Turning the firewall on is still being tried. Keep it on or turn it off again first."
_trial_lock = threading.Lock()


def _through(op: str, here: Any, run: Any, **args: Any) -> Any:
    """`op` through the host door where it runs (ADR 0006); `here` with the given runner in tests."""
    return door.via(op, here, **args) if run is subprocess.run else here(run=run, **args)


def _trial_file() -> str:
    from backend import runtime

    return ROOT_TRIAL if os.geteuid() == 0 and runtime.managed_host() else TRIAL_FILE


def _trial() -> dict[str, Any] | None:
    data = read_json(_trial_file(), None)
    if not isinstance(data, dict) or not isinstance(data.get("st"), dict):
        return None
    if not isinstance(data.get("started"), (int, float)) or type(data.get("timeout")) is not int:
        return None
    return data


def _forget_trial() -> None:
    with contextlib.suppress(FileNotFoundError):
        os.remove(_trial_file())


def _after(seconds: float, what: Any) -> None:
    timer = threading.Timer(seconds, what)
    timer.daemon = True
    timer.start()


def _arm(timeout: int, run: Any, later: Any) -> bool:
    """The machine's timer that turns the rules off again; this process's own where there is no
    systemd (a container that owns its firewall)."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    cmd = [
        "systemd-run",
        "--quiet",
        "--collect",
        "--unit",
        TRIAL_UNIT,
        f"--on-active={timeout}",
        "--description",
        "Kiboto: the firewall off again after a trial nobody kept",
        "-p",
        f"WorkingDirectory={root}",
        "--setenv",
        f"DATA_DIR={DATA_DIR}",
        sys.executable,
        "-m",
        "backend.services.firewall",
        "back",
    ]
    try:
        res = run(cmd, input=None, capture_output=True, text=True, timeout=20)
    except FileNotFoundError:
        (later or _after)(timeout, lambda: back_from_trial(stop_timer=False))
        return True
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0


def _timer(action: str, run: Any) -> str:
    """systemctl `action` on the trial's timer; what it said, "" when there is no systemctl."""
    try:
        res = run(["systemctl", action, f"{TRIAL_UNIT}.timer"], input=None, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    return str(getattr(res, "stdout", "") or "").strip()


def try_on(st: dict[str, Any], run=subprocess.run, later: Any = None, timeout: int = TRIAL_SECS) -> dict[str, Any]:
    """Root: the rules of `st` loaded as a trial, off again unless kept within `timeout` seconds."""
    st = cleaned({**st, "enabled": True})
    settle_trial(run)
    with _trial_lock:
        if _trial():
            raise ValueError(TRIAL_BUSY)
        path = _trial_file()
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        atomic_write_json(path, {"started": time.time(), "timeout": int(timeout), "st": st})
        os.chmod(path, 0o600)
        if not _arm(int(timeout), run, later):
            _forget_trial()
            raise RuntimeError("The way back could not be set up, so the firewall was not turned on.")
        try:
            _load(st, run)
        except RuntimeError:
            _timer("stop", run)
            _forget_trial()
            raise
    return trial_status() or {}


def trial_status() -> dict[str, Any] | None:
    """{seconds_left, timeout_sec} while turning the firewall on is tried, else None."""
    t = _trial()
    if not t:
        return None
    left = int(t["started"] + t["timeout"] - time.time())
    return {"seconds_left": max(0, left), "timeout_sec": t["timeout"]}


def keep_trial(run=subprocess.run) -> dict[str, Any]:
    """Root: the rules tried stay; returns them, for the page to keep as its settings."""
    with _trial_lock:
        t = _trial()
        if not t:
            return {"kept": False}
        _timer("stop", run)
        _forget_trial()
    return {"kept": True, "st": cleaned(t["st"])}


def back_from_trial(run=subprocess.run, stop_timer: bool = True) -> dict[str, Any]:
    """Root: the firewall off again, as it was before the trial."""
    with _trial_lock:
        if not _trial():
            return {"back": False}
        _load({"enabled": False}, run)
        if stop_timer:
            _timer("stop", run)
        _forget_trial()
    _loaded["text"] = ""
    return {"back": True}


def settle_trial(run=subprocess.run) -> bool:
    """A trial nobody kept in its time goes back: the machine's timer does that, but a restart in the
    middle of a trial loses the timer. At the door's start and before the next trial."""
    t = _trial()
    if not t:
        return False
    overdue = time.time() > t["started"] + t["timeout"] + TRIAL_GRACE
    said = _timer("is-active", run)
    if not overdue and said in ("active", ""):  # "" no systemctl: this process's timer holds
        return False
    back_from_trial(run)
    return True


def keep(run=subprocess.run) -> dict[str, Any]:
    """The page keeps the firewall on: root stops the way back, and the settings tried are kept."""
    got = _through("firewall.keep", keep_trial, run) or {}
    if got.get("kept") and isinstance(got.get("st"), dict):
        st = cleaned({**got["st"], "enabled": True})
        atomic_write_json(STATE_FILE, st)
        _loaded["text"] = ruleset(st)
    return state()


def back(run=subprocess.run) -> dict[str, Any]:
    """The page turns it off again before the timer does."""
    _through("firewall.back", back_from_trial, run)
    _loaded["text"] = ""
    return state()


def trial(run=subprocess.run) -> dict[str, Any] | None:
    """What the page shows of a trial running now (root keeps its record)."""
    if not capability()[0]:
        return None
    return door.via("firewall.trial", trial_status) if run is subprocess.run else trial_status()


def load_at_boot(run=subprocess.run) -> bool:
    """kiboto-firewall.service, before the network comes up: the rules kept as on are loaded before
    any port is reachable, whether or not the host door starts. Only the page's own settings."""
    st = state()
    if not st["enabled"] or not _nft():
        return False
    _load(st, run)
    return True


def main(argv: list[str]) -> int:
    """Root, outside the root service (at the machine's start, from the trial's timer, from the machine's own screen):
    the web process' files are read as carefully as there, so none of them can hold this up."""
    os.environ[door.IN_DOOR] = "1"
    from backend.config import logger

    try:
        if argv[1:2] in (["let-in"], ["close"]):  # it has an end (help_guard): then all is as before
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
        if argv[1:] == ["back"]:  # the trial's timer: nobody kept it
            back_from_trial(stop_timer=False)  # the timer is this very run
            return 0
        if argv[1:] == ["load"]:
            load_at_boot()
            return 0
        if argv[1:2] == ["let-in"] and len(argv) == 3:
            let_page_in(argv[2])
            return 0
        if argv[1:] == ["close"]:
            close_page_again()
            return 0
    except (OSError, RuntimeError, ValueError) as e:
        logger.error("[Firewall] %s did not finish: %s", " ".join(argv[1:]), e)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
