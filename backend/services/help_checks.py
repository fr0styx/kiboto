"""Help and repair (help_program.py): why Kiboto's page does not open, found out without Kiboto. Reads only.

Runs as root on the sixth console, for whoever stands at the machine, so what it finds names no person,
share or app. It imports nothing that needs Kiboto's settings or its key: it has to work when those cannot
be read. A file the web process can write is read as someone else's: small, plain, never through a link."""

from __future__ import annotations

import ctypes
import http.client
import ipaddress
import json
import os
import re
import socket
import stat
import struct
import subprocess
import time
from collections.abc import Callable
from typing import Any

from backend.machine_screen import here
from backend.machine_screen.help_pages import Facts
from backend.services import package_work

PREFIX = "/opt/kiboto"
DATA = "/var/lib/kiboto"
ENV_FILE = "/etc/kiboto/kiboto.env"
NETWORKS = "/etc/systemd/network"
FALLBACK = "99-kiboto-any-wired.network"  # hardware/net/managed.py: any cable, address from the router
WEB, DOOR = "kiboto.service", "kiboto-door.service"
FULL_BYTES = 300 * 10**6  # less than this free on the system disk: Kiboto cannot work
STARTING_SECS = 240.0  # native_update.HEALTH_TIMEOUT_SECS
STOPS = 3  # systemd started it again this often: it does not stay running
NFT_LIST = ("nft", "-j", "list", "table", "inet", "kiboto")  # the only thing ever asked of the firewall
CAP_DAC_READ_SEARCH, CAP_NET_ADMIN = 1 << 2, 1 << 12
_NAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


def run(cmd: list[str], timeout: float = 20) -> tuple[int, str]:
    """A program's (exit code, answer). Its input is never the keyboard."""
    try:
        done = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, check=False
        )
        return done.returncode, done.stdout if done.returncode == 0 else done.stderr
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)


def small(path: str, limit: int = 1 << 20) -> str:
    """A small plain file's text, "" when it is not one (fsutil.read_small_file, which needs the settings)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return ""
    try:
        raw = b""
        while stat.S_ISREG(os.fstat(fd).st_mode) and len(raw) <= limit:  # /proc gives a long list in parts
            part = os.read(fd, limit + 1 - len(raw))
            if not part:
                break
            raw += part
        return raw.decode("utf-8", "replace") if len(raw) <= limit else ""
    except OSError:
        return ""
    finally:
        os.close(fd)


def noted(path: str) -> dict[str, Any]:
    try:
        found = json.loads(small(path) or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


# --- rights --------------------------------------------------------------------------------------
def only(capabilities: int) -> None:
    """Gives up every other right of root's for good (the unit sets NoNewPrivileges)."""
    libc = ctypes.CDLL(None, use_errno=True)
    head = struct.pack("=Ii", 0x20080522, 0)  # _LINUX_CAPABILITY_VERSION_3, this process
    if libc.capset(head, struct.pack("=6I", capabilities, capabilities, 0, 0, 0, 0)):
        raise OSError(ctypes.get_errno(), "the rights could not be given up")


class Wall:
    """Asks the kernel for Kiboto's firewall table. Reading it takes the right to change the network, so a
    process of its own has that right, away from the keyboard, and can do nothing but this one question."""

    def __init__(self, ask: Callable[[], tuple[int, str]] | None = None, limit: Callable[[int], None] = only) -> None:
        ask = ask or (lambda: run(list(NFT_LIST), 10))
        mine, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        self.pid = os.fork()
        if self.pid:
            theirs.close()
            self.line = mine
            limit(CAP_DAC_READ_SEARCH)
            return
        code = 1
        try:
            mine.close()
            away = os.open(os.devnull, os.O_RDWR)
            os.dup2(away, 0)
            os.dup2(away, 1)
            limit(CAP_NET_ADMIN)
            while theirs.recv(1):
                said = json.dumps(ask()).encode()
                theirs.sendall(struct.pack("!I", len(said)) + said)
            code = 0
        finally:  # a child must end here, whatever happened
            os._exit(code)

    def read(self) -> tuple[int, str]:
        try:
            self.line.settimeout(15)
            self.line.sendall(b"?")
            with self.line.makefile("rb") as f:
                size = struct.unpack("!I", f.read(4))[0]
                code, said = json.loads(f.read(size))
            return int(code), str(said)
        except (OSError, ValueError, struct.error):
            return 127, ""


# --- Kiboto itself -------------------------------------------------------------------------------
def settings(path: str = "") -> dict[str, str]:
    """The three settings the page's address needs, and nothing else of that file."""
    out = {}
    for line in small(path or ENV_FILE).splitlines():
        key, _, value = line.strip().partition("=")
        if key in ("PORT", "KIBOTO_BUILTIN_HTTPS", "KIBOTO_NAS_NAME"):
            out[key] = value.strip().strip("\"'")
    return out


def page_opens(port: int, timeout: float = 5) -> bool:
    """Whether Kiboto's page answers on this machine. 503: it runs, and one of its parts does not."""
    ask = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        ask.request("GET", "/api/health")
        return ask.getresponse().status in (200, 503)
    except (OSError, http.client.HTTPException):
        return False
    finally:
        ask.close()


def services(ask: Callable[..., tuple[int, str]] = run) -> dict[str, dict[str, str]]:
    """What systemd says of the web service and the root service."""
    what = "Id,ActiveState,NRestarts,ActiveEnterTimestamp,InactiveEnterTimestamp"
    _code, said = ask(["systemctl", "show", "--timestamp=unix", "-p", what, WEB, DOOR])
    out = {}
    for part in said.split("\n\n"):
        found = dict(line.split("=", 1) for line in part.splitlines() if "=" in line)
        out[found.get("Id", "")] = found
    return {name: out.get(name, {}) for name in (WEB, DOOR)}


def _at(found: dict[str, str], key: str) -> float:
    said = found.get(key, "").lstrip("@")
    return float(said) if said.isdigit() else 0.0


def busy(ask: Callable[..., tuple[int, str]] = run) -> str:
    """ "update" or "packages" while software is being changed: nothing may be restarted then."""
    if package_work.update_at_work(PREFIX):
        return "update"
    return "packages" if package_work.debian_at_work(ask) else ""


def look_at_kiboto(f: Facts, ask: Callable[..., tuple[int, str]] = run) -> None:
    f.busy = busy(ask)
    said = services(ask)
    web, door = said[WEB], said[DOOR]
    f.door = door.get("ActiveState") in ("active", "activating", "reloading")
    f.stops = int(web.get("NRestarts", "0") or 0) if web.get("NRestarts", "0").isdigit() else 0
    f.stopped_at = _at(web, "InactiveEnterTimestamp")
    if page_opens(f.port):
        f.kiboto = "answers"
    elif os.path.exists(os.path.join(PREFIX, package_work.SWITCHING)):
        f.kiboto = "unfinished"
    elif f.stops >= STOPS:
        f.kiboto = "stops"
    elif web.get("ActiveState") in ("active", "activating", "reloading"):
        since = _at(web, "ActiveEnterTimestamp")
        f.kiboto = "starting" if time.time() - since < STARTING_SECS else "silent"
    else:
        f.kiboto = "stopped"


# --- the system disk -----------------------------------------------------------------------------
def look_at_disk(f: Facts, places: tuple[str, ...] = ("/", DATA)) -> None:
    try:
        os.listdir(DATA)
        f.free = min(s.f_bavail * s.f_frsize for s in map(os.statvfs, places))
    except OSError:
        f.disk = "unreadable"
        return
    f.copies = bool(noted(os.path.join(DATA, "boot-environments.json")).get("copies"))
    f.disk = "readonly" if _read_only() else "full" if f.free < FULL_BYTES else "ok"


def _read_only() -> bool:
    """The file system's own word: to this program every disk is read-only."""
    for line in small(f"{here.PROC}/self/mountinfo").splitlines():
        left, _, right = line.partition(" - ")
        if left.split()[4:5] == ["/"]:
            return "ro" in (right.split() or [""])[-1].split(",")
    return False


# --- the network ---------------------------------------------------------------------------------
def ping(address: str, wait: float = 2.0) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP) as s:
            s.settimeout(wait)
            s.sendto(struct.pack("!BBHHH", 8, 0, 0xF7FE, 0, 1), (address, 0))
            return bool(s.recv(100))
    except OSError:
        return False


def _in_table(address: str) -> bool:
    """Whether the kernel knows the card behind that address (a router may not answer a ping)."""
    for line in small(f"{here.PROC}/net/arp").splitlines()[1:]:
        p = line.split()
        if p[:1] == [address] and len(p) > 3:
            return bool(int(p[2], 16) & 2) and p[3] != "00:00:00:00:00:00"
    return False


def router_answers(address: str, sleep: Callable[[float], None] = time.sleep) -> bool:
    if ping(address):
        return True
    for _ in range(9):  # so long the kernel keeps a router that has just gone in its table
        if not _in_table(address):
            return False
        sleep(1)
    return True


def fixed_file(card: str) -> str:
    """The network file of a fixed address where nothing else is set up (no bond, bridge, VLAN or second
    port) and any cable gets its address from the router without it; else ""."""
    try:
        names = os.listdir(NETWORKS)
    except OSError:
        return ""
    ours = [n for n in names if n.startswith("05-kiboto-") and n.endswith((".network", ".netdev"))]
    path = os.path.join(NETWORKS, ours[0]) if len(ours) == 1 else ""
    lines = [line.strip() for line in small(path).splitlines()] if path else []
    alone = ours == [f"05-kiboto-{card}.network"] and FALLBACK in names
    others = [x for x in lines if x.startswith(("Bond=", "Bridge=", "VLAN=", "DHCP="))]
    plain = not [x for x in others if x not in ("DHCP=no", "DHCP=false")]
    return path if alone and plain and any(x.startswith("Address=") for x in lines) else ""


def look_at_network(f: Facts) -> None:
    f.card, f.address, f.network, f.router = here.net()
    if not f.address:
        f.net = "no_cable" if here.plugged() is False else "no_address"
    elif not f.router:
        f.net = "no_router"
    elif not router_answers(f.router):
        f.net = "no_cable" if here.plugged() is False else "silent"
    f.fixed_file = fixed_file(f.card) if f.net == "silent" else ""


# --- the firewall --------------------------------------------------------------------------------
def _holds(match: dict[str, Any], packet: dict[str, Any]) -> bool | None:
    """Whether a new connection fits one condition of a rule; None for a condition not known here."""
    left: dict[str, Any] = match.get("left") or {}
    right: Any = match.get("right")
    kind, what = next(iter(left.items()), ("", {}))
    names = ("protocol", "field") if kind == "payload" else ("key",)
    key = ".".join([kind, *(str(what.get(n, "")) for n in names)]) if isinstance(what, dict) else ""
    if key not in packet:
        return None
    items = right.get("set", [right]) if isinstance(right, dict) else right if isinstance(right, list) else [right]
    fits = any(_same(item, packet[key]) for item in items)
    return not fits if match.get("op") == "!=" else fits


def _same(item: Any, value: Any) -> bool:
    if value is None:
        return False
    if isinstance(item, dict) and "prefix" in item:
        net = ipaddress.ip_network(f"{item['prefix']['addr']}/{item['prefix']['len']}", strict=False)
        return ipaddress.ip_address(value) in net
    if isinstance(item, dict) and "range" in item:
        low, high = item["range"]
        if isinstance(value, int):
            return int(low) <= value <= int(high)
        first, last, at = (int(ipaddress.ip_address(x)) for x in (low, high, value))
        return first <= at <= last
    if isinstance(item, str) and item.endswith("*"):
        return str(value).startswith(item[:-1])
    return item == value


def lets_in(rules: str, card: str, network: str, port: int) -> str:
    """Whether Kiboto's rules let a device of this machine's own network open the page: "open", "closed" or
    "unknown". Walks the input chain as the kernel does for a new connection."""
    try:
        found = json.loads(rules)["nftables"]
        source = str(next(ipaddress.ip_network(network).hosts()))
        packet = {"payload.ip.saddr": source, "payload.tcp.dport": port, "payload.udp.dport": None, "ct.state": "new"}
        packet |= {"meta.iifname": card, "meta.iif": card, "payload.ip.protocol": "tcp", "meta.l4proto": "tcp"}
        packet |= {"payload.ip6.saddr": None, "meta.nfproto": "ipv4"}
        policy = next(x["chain"]["policy"] for x in found if x.get("chain", {}).get("name") == "input")
        verdict, sure = "", True
        for rule in (x["rule"] for x in found if x.get("rule", {}).get("chain") == "input"):
            said = [_holds(e["match"], packet) for e in rule["expr"] if "match" in e]
            does = next((v for e in rule["expr"] for v in ("accept", "drop", "reject") if v in e), "")
            if False in said or not does:
                continue
            if None in said:
                sure = False
                continue
            verdict = does
            break
    except (ValueError, KeyError, TypeError, AttributeError, StopIteration):
        return "unknown"
    return "open" if (verdict or policy) == "accept" else "closed" if sure else "unknown"


def look_at_wall(f: Facts, wall: Wall) -> None:
    code, said = wall.read()
    if code:
        f.wall = "off" if "No such file" in said else "unknown"  # no table of Kiboto's: it holds nobody up
    elif f.network:
        f.wall = lets_in(said, f.card, f.network, f.port)
    else:
        f.wall = "unknown"


# --- names, version, the way back ----------------------------------------------------------------
def look_at_names(f: Facts) -> None:
    said = settings()
    f.port = int(said["PORT"]) if said.get("PORT", "").isdigit() else 8082
    f.scheme = "http" if said.get("KIBOTO_BUILTIN_HTTPS", "").lower() in ("0", "false", "no", "off") else "https"
    note = noted(os.path.join(DATA, "nas_name.json"))
    name = str(note.get("name") or said.get("KIBOTO_NAS_NAME") or "kiboto").lower()
    silent = note.get("enabled") is False or note.get("held") or note.get("numbered")
    f.name = f"{name}.local" if _NAME.match(name) and not silent else ""  # another one may have the name
    found = re.match(r"\d+\.\d+\.\d+", os.path.basename(os.path.realpath(f"{PREFIX}/current")))
    f.version = found.group(0) if found else ""


def look_at_way_back(f: Facts) -> None:
    """Whether `kiboto revert` has a version to go back to, and what it does with people and passwords:
    the version before runs it (packaging/kiboto-cli.sh), and an older one puts that day's back."""
    root, current = f"{PREFIX}/releases", os.path.realpath(f"{PREFIX}/current")
    before = f"{DATA}/backups/pre-update"
    try:
        notes = [noted(os.path.join(before, n, "manifest.json")) for n in sorted(os.listdir(before))[-20:]]
    except OSError:
        notes = []
    names = [str(n.get("from_release") or "") for n in notes if n.get("kind") == "update"]
    names = [n for n in names if re.match(r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,99}$", n)]
    if not any(os.path.isdir(f"{root}/{n}") and f"{root}/{n}" != current for n in names):
        return
    code = os.path.realpath(small(f"{PREFIX}/previous", 4096).strip() or current)
    knows = '"back-latest"' in small(f"{code}/backend/services/native_update.py")
    if (
        os.path.dirname(code) != os.path.realpath(root)
        or not knows
        or not os.access(f"{code}/venv/bin/python", os.X_OK)
    ):
        code = current
    f.back = "keeps" if "signin_carry" in small(f"{code}/backend/services/data_snapshot.py") else "all"
