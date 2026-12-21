"""Install on a PC over the network (ADR 0032): the root side, run by the host door on Kiboto OS.

Three operations, each with fixed argument shapes the door checks (host_door OPERATIONS) and that
are checked again here:

- `packages.netboot` (no argument): Debian's dnsmasq-base and ipxe, this module's own fixed list.
- `netboot.apply` (interface, network, http, machines, look): writes dnsmasq's settings and the
  list of readied PCs into /run/kiboto-netboot (root's), then starts, reloads or stops the
  transient unit kiboto-netboot. dnsmasq binds its ports as root and runs as Kiboto's own user
  after that; systemd ends it after RuntimeMaxSec (2 hours) whatever happens. The firewall's rule
  block for it (netboot_rules.firewall_lines) exists only while the unit runs.
- `netboot.status` (no argument): whether it runs, the readied PCs, and what the PCs asked for,
  parsed from this unit's own log lines (never the raw journal).

No argument reaches a command line as free text: the port, the network and the box's address are
checked against the machine's own ports, the PCs are network card addresses. The TFTP folder is the
web process's (DATA_DIR/netboot/tftp): dnsmasq serves it as Kiboto's user (tftp-secure: only that
user's own files), so root never reads a file the web process chose."""

from __future__ import annotations

import contextlib
import fcntl
import os
import re
import socket
import struct
import time
from collections.abc import Callable
from typing import Any

from backend.config import DATA_DIR, logger
from backend.services import netboot_rules as rules

SETTLE_SECS = 2.0  # dnsmasq stops within this when it cannot open a file or a port it needs
_settle: Callable[[float], None] = time.sleep

PACKAGES = ("dnsmasq-base", "ipxe")
DNSMASQ = "/usr/sbin/dnsmasq"
IPXE_DIR = "/usr/lib/ipxe"
USER = "kiboto"
APT = ("apt-get", "install", "-y", "-qq", "--no-install-recommends", "-o", "DPkg::Lock::Timeout=600")
SIOCGIFADDR, SIOCGIFNETMASK, SIOCGIFFLAGS, IFF_UP = 0x8915, 0x891B, 0x8913, 0x1
# the unit's protections: dnsmasq needs to bind, then changes to Kiboto's user (NoNewPrivileges keeps
# that from going the other way); it writes nothing outside its own run folder
PROTECT = (
    "NoNewPrivileges=yes",
    "ProtectSystem=strict",
    "ProtectHome=yes",
    "PrivateTmp=yes",
    "ProtectKernelModules=yes",
    "ProtectKernelTunables=yes",
    "ProtectControlGroups=yes",
    "RestrictSUIDSGID=yes",
    "LockPersonality=yes",
)
Run = Callable[..., tuple[int, str]]


def _run(cmd: list[str], timeout: float = 60) -> tuple[int, str]:
    from backend.services import host_set

    return host_set.run(cmd, timeout=timeout)


def tftp_dir(data_dir: str = "") -> str:
    """The web process's TFTP folder: the starters, written there by Kiboto's own user."""
    return os.path.join(data_dir or DATA_DIR, "netboot", "tftp")


def _ioctl_ip(s: socket.socket, op: int, packed: bytes) -> str:
    return socket.inet_ntoa(fcntl.ioctl(s.fileno(), op, packed)[20:24])


def port_address(name: str) -> tuple[str, int] | None:
    """A port's IPv4 address and prefix length while it is up, else None (standard library only)."""
    packed = struct.pack("256s", name.encode()[:15])
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            flags = struct.unpack("H", fcntl.ioctl(s.fileno(), SIOCGIFFLAGS, packed)[16:18])[0]
            if not flags & IFF_UP:
                return None
            ip = _ioctl_ip(s, SIOCGIFADDR, packed)
            mask = _ioctl_ip(s, SIOCGIFNETMASK, packed)
        except OSError:
            return None
    prefix = bin(struct.unpack("!I", socket.inet_aton(mask))[0]).count("1")
    return ip, prefix


def home_ports(names: list[str] | None = None, address_of: Callable[[str], Any] | None = None) -> list[dict[str, Any]]:
    """The box's own ports onto a home network: name, address and network, for each that is up and
    has an IPv4 address in a /16 to /30 network."""
    import ipaddress

    from backend.services.firewall import NOT_LAN

    address_of = address_of or port_address
    names = names if names is not None else [n for _, n in socket.if_nameindex()]
    out = []
    for name in names:
        try:
            rules.interface(name, NOT_LAN)
        except rules.Refused:
            continue
        got = address_of(name)
        if not got:
            continue
        ip, prefix = got
        net = ipaddress.IPv4Network(f"{ip}/{prefix}", strict=False)
        if 16 <= prefix <= 30:
            out.append({"interface": name, "address": ip, "network": str(net)})
    return out


def checked(
    interface: str, network: str, http: str, machines: list[Any], ports: list[dict[str, Any]] | None = None
) -> tuple[str, Any, tuple[str, int], list[tuple[str, bool]]]:
    """The arguments checked again here: the port is one of the box's own home ports, the network is
    that port's, the box's address is that port's own address."""
    from backend.services.firewall import NOT_LAN

    name = rules.interface(interface, NOT_LAN)
    net = rules.network(network)
    where = rules.http_address(http, net)
    port = next((p for p in (ports if ports is not None else home_ports()) if p["interface"] == name), None)
    if port is None or port["network"] != str(net) or port["address"] != where[0]:
        raise rules.Refused("That is not this box's own port and address on the home network.")
    return name, net, where, rules.machines(machines)


def _write(path: str, text: str) -> None:
    tmp = f"{path}.new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def running(do: Run | None = None) -> bool:
    return (do or _run)(["systemctl", "is-active", "--quiet", rules.UNIT])[0] == 0


def unit_command(conf: str) -> list[str]:
    """The transient unit: dnsmasq in the foreground, logging to the unit's own journal, as
    Kiboto's user after it bound its ports, ended by systemd after RuntimeMaxSec."""
    return [
        *["systemd-run", "--unit", rules.UNIT, "--collect", "--quiet"],
        f"--property=RuntimeMaxSec={rules.RUNTIME_MAX_SECS}",
        *[f"--property={p}" for p in PROTECT],
        f"--property=ReadWritePaths={rules.RUN_DIR}",
        *[DNSMASQ, "--keep-in-foreground", f"--conf-file={conf}", "--log-facility=-"],
        *[f"--user={USER}", f"--group={USER}", f"--pid-file={rules.RUN_DIR}/dnsmasq.pid"],
    ]


def stop_here(do: Run | None = None, run_dir: str = rules.RUN_DIR) -> dict[str, Any]:
    do = do or _run
    do(["systemctl", "stop", rules.UNIT], timeout=30)
    for name in (rules.CONF, rules.ARMED, rules.MARK, "dnsmasq.pid"):
        with contextlib.suppress(FileNotFoundError):  # already gone
            os.unlink(os.path.join(run_dir, name))
    _firewall()
    return {"running": False}


def apply_here(
    interface: str,
    network: str,
    http: str,
    machines: list[Any],
    look: bool,
    do: Run | None = None,
    run_dir: str = rules.RUN_DIR,
    ports: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The service as the web process asks for it: on for the readied PCs (or for looking only,
    answering none), off when there are none and nobody looks."""
    do = do or _run
    name, net, where, items = checked(interface, network, http, machines, ports)
    if not items and not look:
        return stop_here(do, run_dir)
    if not os.path.exists(DNSMASQ):
        raise ValueError("The network starter's programs are not installed yet: turn the feature on again.")
    tftp = tftp_dir()
    if not os.path.isdir(tftp) or os.path.islink(tftp):
        raise ValueError("The starters' folder is missing: turn the feature on again.")
    os.makedirs(run_dir, mode=0o755, exist_ok=True)
    conf_path = os.path.join(run_dir, rules.CONF)
    conf = rules.dnsmasq_conf(name, net, where, run_dir, tftp)
    same = _read(conf_path) == conf and _read(os.path.join(run_dir, rules.MARK)) == name
    _write(os.path.join(run_dir, rules.ARMED), rules.hosts_file(items))
    up = running(do)
    if up and same:
        do(["systemctl", "kill", "--signal=HUP", rules.UNIT], timeout=30)  # reads the readied PCs again
    else:
        if up:
            do(["systemctl", "stop", rules.UNIT], timeout=30)
        _write(conf_path, conf)
        _write(os.path.join(run_dir, rules.MARK), name)
        do(["systemctl", "reset-failed", rules.UNIT], timeout=30)
        code, said = do(unit_command(conf_path), timeout=30)
        if code != 0:
            logger.warning("[Netboot] The network starter did not start: %s", said[:300])
            stop_here(do, run_dir)
            raise RuntimeError("The network starter did not start (port 67 may be in use by another program).")
        _still_up(do, run_dir)
        _firewall()
    logger.info("[Netboot] Network starter on %s for %d PC(s)%s", name, len(items), ", looking" if look else "")
    return {"running": True, "armed": [m for m, _ in items], "look": bool(look)}


def _still_up(do: Run, run_dir: str) -> None:
    """systemd-run returns once dnsmasq was started; dnsmasq stops on its own a moment later when a
    file or port it needs is refused. Still running after SETTLE_SECS, or a failure, not "armed"."""
    _settle(SETTLE_SECS)
    _c, said = do(["systemctl", "show", "--property=ActiveState", "--value", rules.UNIT], timeout=20)
    if (said or "").strip() == "active":
        return
    _c, log = do(["journalctl", "--unit", rules.UNIT, "--lines=5", "--no-pager", "--output=cat"], timeout=20)
    logger.warning("[Netboot] The network starter stopped right after it started: %s", (log or "")[-600:])
    stop_here(do, run_dir)
    raise RuntimeError("The network starter stopped right after it started: the system log says why.")


def _firewall() -> None:
    """Kiboto's firewall again, with or without the network starter's block (it reads the mark)."""
    from backend.services import firewall

    try:
        firewall.reapply_at_start()
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Netboot] The firewall rules were not loaded again: %s", e)


# dnsmasq's log lines (log-dhcp): a request's lines carry its number; the address and the client's
# kind come on their own lines. Logging to the unit's journal (--log-facility=-), dnsmasq puts its
# own date and label in front of each line too ("Dec 21 04:44:53 dnsmasq-dhcp[232]: ...")
_LINE = re.compile(r"^(\d+(?:\.\d+)?) \S+ dnsmasq(?:-dhcp|-tftp)?\[\d+\]: (.*)$")
_INNER = re.compile(r"^(?:[A-Z][a-z]{2} [ \d]\d \d\d:\d\d:\d\d )?dnsmasq(?:-dhcp|-tftp)?\[\d+\]: (.*)$")
_TX = re.compile(r"^(\d+) (.*)$")
_REQ = re.compile(r"^(?:PXE|DHCP)\w*\((\S+)\) (?:\S+ )?([0-9a-f]{2}(?::[0-9a-f]{2}){5})(?: (.*))?$")
_ARCH = re.compile(r"vendor class: PXEClient:Arch:(\d{5})")
_SENT = re.compile(r"^sent (\S+) to ([0-9.]+)$")
ARCHES = {0: "bios", 6: "uefi32", 7: "uefi", 9: "uefi"}


def parse_log(lines: list[str], armed: set[str]) -> dict[str, Any]:
    """What the PCs asked, from the unit's lines: {"seen": [{mac, firmware, at}], "served":
    [{file, at}]}; a PC is "seen" once, at its last request, readied or not."""
    tx: dict[str, dict[str, Any]] = {}
    seen: dict[str, dict[str, Any]] = {}
    served: list[dict[str, Any]] = []
    for raw in lines[-2000:]:
        m = _LINE.match(raw.strip())
        if not m:
            continue
        at, text = float(m.group(1)), m.group(2)
        inner = _INNER.match(text)
        text = inner.group(1) if inner else text
        sent = _SENT.match(text)
        if sent:
            served.append({"file": os.path.basename(sent.group(1))[:64], "to": sent.group(2), "at": at})
            continue
        t = _TX.match(text)
        if not t or t.group(1) == "0":  # a PC's second ask, on port 4011, is not numbered
            continue
        rec = tx.setdefault(t.group(1), {"at": at})
        body = t.group(2)
        arch = _ARCH.search(body)
        if arch:
            rec["firmware"] = ARCHES.get(int(arch.group(1)), "other")
        req = _REQ.match(body)
        if req:
            rec["mac"], rec["at"] = req.group(2), at
        if rec.get("mac") and rec.get("firmware"):
            seen[rec["mac"]] = {
                "mac": rec["mac"],
                "firmware": rec["firmware"],
                "at": rec["at"],
                "armed": rec["mac"] in armed,
            }
    return {"seen": sorted(seen.values(), key=lambda s: -s["at"])[:50], "served": served[-50:]}


def status_here(do: Run | None = None, run_dir: str = rules.RUN_DIR) -> dict[str, Any]:
    """Whether the service runs, its port, the readied PCs and what PCs asked since it started."""
    do = do or _run
    up = running(do)
    armed = {line.split(",", 1)[0] for line in _read(os.path.join(run_dir, rules.ARMED)).splitlines() if line}
    out: dict[str, Any] = {
        "running": up,
        "interface": rules.interface_on(run_dir) if up else "",
        "armed": sorted(armed),
        "seen": [],
        "served": [],
    }
    if up:
        # this run's lines only: the unit's invocation, a 32-character id systemd gives each start
        _c, inv = do(["systemctl", "show", "--property=InvocationID", "--value", rules.UNIT], timeout=20)
        inv = (inv or "").strip()
        if re.fullmatch(r"[0-9a-f]{32}", inv):
            _c, said = do(
                ["journalctl", f"_SYSTEMD_INVOCATION_ID={inv}", "--output=short-unix", "--no-pager", "--lines=2000"],
                timeout=30,
            )
            out.update(parse_log((said or "").splitlines(), armed))
    return out


def _missing(do: Run, pkg: str) -> bool:
    code, said = do(["dpkg-query", "-W", "-f=${Status}", pkg], timeout=20)
    return code != 0 or "ok installed" not in said


def installed(do: Run | None = None) -> bool:
    return os.path.exists(DNSMASQ) and os.path.isfile(os.path.join(IPXE_DIR, rules.EFI_LOADER))


def packages_here(do: Run | None = None) -> dict[str, Any]:
    """Debian's dnsmasq-base and ipxe, installed when missing; never another package."""
    do = do or _run
    need = [p for p in PACKAGES if _missing(do, p)]
    if not need:
        return {"installed": True, "added": []}
    from backend.services import package_work

    package_work.refuse_while_updating()
    said = package_work.debian_at_work(do)
    if said:
        raise ValueError(said)
    do(["apt-get", "update", "-qq"], timeout=600)
    code, out = do([*APT, *need], timeout=900)
    if code != 0:
        logger.warning("[Netboot] %s could not be installed: %s", " ".join(need), out[-300:])
        raise RuntimeError("Debian's network starter packages could not be installed now: try again later.")
    return {"installed": True, "added": need}
