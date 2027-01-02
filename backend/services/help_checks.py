"""Help and repair (help_program.py): why Kiboto's page does not open, found out without Kiboto. Reads only.

Runs as root on the sixth console, for whoever stands at the machine, so what it finds names no person,
share or app. It imports nothing that needs Kiboto's settings or its key: it has to work when those cannot
be read. A file the web process can write is read as someone else's: small, plain, never through a link."""

from __future__ import annotations

import ctypes
import ipaddress
import json
import mmap
import os
import re
import select
import signal
import socket
import stat
import struct
import subprocess
import time
from collections.abc import Callable
from typing import Any, ClassVar

from backend.hardware.net import automatic
from backend.machine_screen import here, words
from backend.machine_screen.help_pages import Facts
from backend.services import package_work, release_floor

PREFIX = "/opt/kiboto"
COMMAND, CLI = "/usr/local/sbin/kiboto", "packaging/kiboto-cli.sh"
FIRST_WITH_ENCRYPTED = (2, 1, 6)  # records_carry.FIRST_WITH_ENCRYPTED
UNFINISHED = ".not-switched-to"  # native_update.UNFINISHED: a version folder never switched to
DATA = "/var/lib/kiboto"
ENV_FILE = "/etc/kiboto/kiboto.env"
WEB, DOOR = "kiboto.service", "kiboto-door.service"
FULL_BYTES = 300 * 10**6  # less than this free on the system disk: Kiboto cannot work
STARTING_SECS = 240.0  # native_update.HEALTH_TIMEOUT_SECS
STOPS = 3  # systemd started it again this often, the last time a moment ago: it does not stay running
MOMENT_SECS = 60.0  # that moment, for the root service; Kiboto itself may take STARTING_SECS until it stops
SETTLED_SECS = 15.0  # the root service has run for so long after a start: it stays
# The longest each question may take. Together, with the drawing, what the page says: up to 20 seconds
NAMES_SECS, KIBOTO_SECS, DISK_SECS, NET_SECS, FILES_SECS = 2.0, 12.0, 4.0, 12.0, 3.0
ASK_SECS, PAGE_SECS, WALL_SECS = 4.0, 5.0, 3.0
NFT_LIST = ("nft", "-j", "list", "table", "inet", "kiboto")  # the only thing ever asked of the firewall
LET_IN = "/run/kiboto-firewall/let-in"  # firewall.LET_IN_FILE
WIDEST, NARROWEST = 16, 30  # and the networks it takes
CAP_DAC_READ_SEARCH, CAP_NET_ADMIN = 1 << 2, 1 << 12
# How Kiboto's own answer begins, in every version for Kiboto OS: another program's "status" is not enough
_HEALTH = re.compile(
    rb"HTTP/1\.[01] (?:200|503)\b[^\0]*?\r\n\r\n(?:[0-9a-fA-F]+\r\n)?"  # with its length before it, if sent in parts
    rb'\{"status": ?"(?:ok|starting|degraded)", ?"version": ?"[^"]*", ?"build": ?"'
)
HEALTH_BYTES = 8192  # the head and that beginning are far shorter
SIGN_INS_SAID = "today's sign-ins could not be kept"  # how signin_carry.WHY begins
_RELEASE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,99}$")  # native_update._RELEASE_NAME
_VERSION = re.compile(r"^(\d+\.\d+\.\d+)(?:-([0-9a-f]{7}))?(?=-|$)")
_NAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


def run(cmd: list[str], timeout: float = 20) -> tuple[int, str]:
    """A program's (exit code, answer). Its input is never the keyboard. `systemctl is-active` answers with
    an exit code of its own, so an answer counts whatever the code is."""
    try:
        done = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, check=False
        )
        return done.returncode, done.stdout or done.stderr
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
    except (ValueError, RecursionError):  # nested without end: json gives up in its own way
        return {}
    return found if isinstance(found, dict) else {}


class Aside:
    """A question asked in a process of its own. What hangs there, as a disk that does not answer, is left
    behind when its time is over, and the page and its keys go on."""

    left: ClassVar[list[int]] = []  # told to end and not gone yet: a process that waits for a disk cannot end

    def __init__(self, work: Callable[[], Any], limit: float, always: bool = False) -> None:
        self.end, self.pid = time.monotonic() + limit, 0
        Aside.left[:] = [pid for pid in Aside.left if not _gone(pid)]
        if len(Aside.left) >= 6 and not always:
            return  # nothing answers here: no more of them
        self.pipe, theirs = os.pipe()
        self.pid = os.fork()
        if self.pid:
            os.close(theirs)
            return
        try:
            os.setsid()  # with what it starts it is ended as one group
            said = json.dumps(work()).encode()
            while said:
                said = said[os.write(theirs, said) :]
        finally:  # a child must end here, whatever happened
            os._exit(0)

    def answer(self, stop: Callable[[], bool] = lambda: False) -> Any:
        """What it found; None without an answer in time, and as soon as `stop` says so."""
        if not self.pid:
            return None
        said, over = b"", False
        while not over and not stop():
            wait = self.end - time.monotonic()
            if select.select([self.pipe], [], [], max(0.0, min(wait, 0.1)))[0]:
                part = os.read(self.pipe, 1 << 16)
                said, over = said + part, not part
            elif wait <= 0:
                break
        self.close()
        try:
            return json.loads(said) if over else None
        except ValueError:
            return None

    def close(self) -> None:
        if self.pid:
            os.close(self.pipe)
            for end in (os.killpg, os.kill):  # it may not be a group of its own yet
                try:
                    end(self.pid, signal.SIGKILL)
                except OSError:
                    continue
            if not _gone(self.pid):
                Aside.left.append(self.pid)
            self.pid = 0


def _gone(pid: int) -> bool:
    try:
        return os.waitpid(pid, os.WNOHANG)[0] == pid
    except ChildProcessError:
        return True


def within(limit: float, work: Callable[[], Any], otherwise: Any = None, always: bool = False) -> Any:
    """What `work` returns, asked aside; `otherwise` when it does not answer in time. `always`: also when
    much was left behind, for what a person asked to be done."""
    said = Aside(work, limit, always).answer()
    return otherwise if said is None else said


def aside(f: Facts, check: Callable[[Facts], object], limit: float) -> Aside:
    """Runs a check on the facts in a process of its own; its answer is what it found, for vars(f).update()."""

    def work() -> dict[str, Any]:
        before = dict(vars(f))
        check(f)
        return {k: v for k, v in vars(f).items() if v != before[k]}

    return Aside(work, limit)


# --- rights --------------------------------------------------------------------------------------
def only(capabilities: int) -> None:
    """Gives up every other right of root's for good (the unit sets NoNewPrivileges)."""
    libc = ctypes.CDLL(None, use_errno=True)
    head = struct.pack("=Ii", 0x20080522, 0)  # _LINUX_CAPABILITY_VERSION_3, this process
    if libc.capset(head, struct.pack("=6I", capabilities, capabilities, 0, 0, 0, 0)):
        raise OSError(ctypes.get_errno(), "the rights could not be given up")


# --- Kiboto itself -------------------------------------------------------------------------------
def settings(path: str = "") -> dict[str, str]:
    """The three settings the page's address needs, and nothing else of that file."""
    out = {}
    for line in small(path or ENV_FILE).splitlines():
        key, _, value = line.strip().partition("=")
        if key in ("PORT", "KIBOTO_BUILTIN_HTTPS", "KIBOTO_NAS_NAME"):
            out[key] = value.strip().strip("\"'")
    return out


def page_opens(port: int, timeout: float = PAGE_SECS) -> bool:
    """Whether Kiboto's own page answers on this machine, all of the question within `timeout`; another program
    may have the port (a second Kiboto there, as one in Docker, is not told apart). 503: Kiboto runs, and one of its parts does not."""
    end = time.monotonic() + timeout
    said = b""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout) as line:
            line.sendall(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
            while len(said) < HEALTH_BYTES:
                line.settimeout(max(0.01, end - time.monotonic()))
                part = line.recv(HEALTH_BYTES - len(said))
                if not part or time.monotonic() >= end:
                    return False
                said += part
                if _HEALTH.match(said):
                    return True
    except OSError:
        return False
    return False


def answers(port: int, sleep: Callable[[float], None] = time.sleep) -> bool:
    """Asked a second time before its silence counts: a restart is offered for it."""
    if page_opens(port):
        return True
    sleep(0.5)
    return page_opens(port)


def services(ask: Callable[..., tuple[int, str]] = run) -> dict[str, dict[str, str]]:
    """What systemd says of the web service and the root service; {} when it does not answer. Times are read
    from the clock that nobody sets: just after a start the other one may jump."""
    what = "Id,ActiveState,SubState,Job,NRestarts,InactiveEnterTimestamp"
    what += ",ActiveEnterTimestampMonotonic,InactiveExitTimestampMonotonic"
    code, said = ask(["systemctl", "show", "--timestamp=unix", "-p", what, WEB, DOOR], timeout=ASK_SECS)
    out = {}
    for part in said.split("\n\n") if not code else []:
        found = dict(line.split("=", 1) for line in part.splitlines() if "=" in line)
        out[found.get("Id", "")] = found
    return (
        {name: out[name] for name in (WEB, DOOR)} if all(out.get(n, {}).get("ActiveState") for n in (WEB, DOOR)) else {}
    )


def _at(found: dict[str, str], key: str) -> float:
    said = found.get(key, "").lstrip("@")
    return float(said) if said.isdigit() else 0.0


def _ran(found: dict[str, str], key: str = "InactiveExitTimestampMonotonic") -> float:
    """The seconds since its last start began."""
    at = _at(found, key)
    return time.monotonic() - at / 1e6 if at else float("inf")


def _waits(found: dict[str, str]) -> bool:
    """Whether systemd is about to do something with it: at a start it waits for others."""
    return found.get("Job", "0") not in ("", "0")


def _state(found: dict[str, str], moment: float) -> tuple[str, int]:
    """(running, starting, again, stopping, stops or stopped; how often systemd started it again)."""
    state, again = found["ActiveState"], int(_at(found, "NRestarts"))
    if state in ("active", "reloading"):
        return ("stops" if again >= STOPS and _ran(found) < moment else "running"), again
    if state in ("activating", "deactivating") and again >= STOPS:
        return "stops", again
    if state == "activating":
        return ("again" if found.get("SubState", "").startswith("auto-restart") else "starting"), again
    if state == "deactivating":
        return "stopping", again
    return ("starting" if _waits(found) else "stopped"), again


def busy(ask: Callable[..., tuple[int, str]] = run) -> str | None:
    """ "update" or "packages" while software is being changed: nothing may be restarted then. None when
    systemd does not say whether Debian's updates run."""
    if package_work.update_at_work(PREFIX):
        return "update"
    said = ""

    def units(cmd: list[str], timeout: float = 0) -> tuple[int, str]:
        nonlocal said
        code, said = ask(cmd, timeout=ASK_SECS)
        return code, said

    if package_work.debian_at_work(units):
        return "packages"
    states = said.splitlines()  # a word for each unit, or it is no answer
    return "" if len(states) == len(package_work.UNITS) and all(len(s.split()) == 1 for s in states) else None


def ask_systemd(ask: Callable[..., tuple[int, str]] = run) -> dict[str, Any]:
    """Everything about Kiboto but its page."""
    switching = os.path.exists(os.path.join(PREFIX, package_work.SWITCHING))
    return {"services": services(ask), "busy": busy(ask), "switching": switching}


def judge(f: Facts, said: dict[str, Any] | None, opens: bool) -> None:
    """What that and the page's answer mean."""
    found = (said or {}).get("services")
    f.busy = (said or {}).get("busy") or ""
    f.known, f.busy_known = bool(found), (said or {}).get("busy") is not None
    if not found:  # not "stopped": nothing may be restarted for it
        f.kiboto, f.door, f.door_starting, f.door_settled = ("answers" if opens else "unknown"), True, False, False
        return
    web, f.stops = _state(found[WEB], STARTING_SECS)
    opens = opens and found[WEB]["ActiveState"] in ("active", "reloading")  # one that is closing does not count
    door, f.door_stops = _state(found[DOOR], MOMENT_SECS)
    if door == "stopping" and _waits(found[DOOR]):
        door = "starting"  # it is being started again
    f.door, f.door_starting = door in ("running", "starting"), door == "starting"
    f.door_settled = door == "running" and _ran(found[DOOR], "ActiveEnterTimestampMonotonic") >= SETTLED_SECS
    f.stopped_at = _at(found[WEB], "InactiveEnterTimestamp")
    if opens:
        f.kiboto = "answers"
    elif f.door_starting and web in ("starting", "stopped"):
        f.kiboto = "starting"  # Kiboto waits for it, and it finishes an update that was cut off
    elif (said or {}).get("switching"):
        f.kiboto = "unfinished"
    elif web == "running":
        f.kiboto = "starting" if _ran(found[WEB]) < STARTING_SECS else "silent"
    else:
        f.kiboto = "starting" if web == "again" else web


def look_at_kiboto(f: Facts, ask: Callable[..., tuple[int, str]] = run) -> None:
    judge(f, ask_systemd(ask), answers(f.port))


def look_again(f: Facts) -> None:
    """The same with nothing that can hold the page up."""
    page, rest = Aside(lambda: answers(f.port), KIBOTO_SECS), Aside(ask_systemd, KIBOTO_SECS)
    judge(f, rest.answer(), bool(page.answer()))


# --- the system disk -----------------------------------------------------------------------------
def look_at_disk(f: Facts, places: tuple[str, ...] = ("/", DATA)) -> None:
    _from_the_disk(__file__)
    try:
        os.listdir(DATA)
        f.free = min(s.f_bavail * s.f_frsize for s in map(os.statvfs, places))
    except OSError:
        f.disk = "unreadable"
        return
    f.copies = bool(noted(os.path.join(DATA, "boot-environments.json")).get("copies"))
    f.disk = "readonly" if _read_only() else "full" if f.free < FULL_BYTES else "ok"


def _from_the_disk(path: str) -> None:
    """Reads a block past the kernel's memory, where that can be done: a disk that hangs holds this up."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | getattr(os, "O_DIRECT", 0))
    except OSError:
        return
    try:
        with mmap.mmap(-1, mmap.PAGESIZE) as room:
            os.preadv(fd, [room], 0)
    except OSError:
        return  # what can be read is looked at next
    finally:
        os.close(fd)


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


def look_at_network(f: Facts) -> None:
    f.card, f.address, f.network, f.router = here.net()
    if not f.address:
        f.net = "no_cable" if here.plugged() is False else "no_address"
    elif not f.router:
        f.net = "no_router"
    elif not router_answers(f.router):
        f.net = "no_cable" if here.plugged() is False else "silent"
    else:
        f.net = "ok"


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
        source = str(next(iter(ipaddress.ip_network(network).hosts())))  # for a /32 some versions give a list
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


def look_at_wall(f: Facts, wall: Any) -> None:
    """`wall` asks for the rules (help_guard.Line): reading them takes the right to change the network."""
    code, said = wall.read()
    if code:
        f.wall = "off" if "No such file" in said else "unknown"  # no table of Kiboto's: it holds nobody up
    elif f.network:
        f.wall = lets_in(said, f.card, f.network, f.port)
        opened = small(LET_IN, 64).strip()
        f.let_in = f.wall == "open" and opened == f.network
        f.may_let_in = f.wall == "closed" and _may_let_in(f.network)
    else:
        f.wall = "unknown"


def _may_let_in(network: str) -> bool:
    """Whether Kiboto's page can be let in from it (firewall.let_page_in decides)."""
    try:
        net = ipaddress.IPv4Network(network)
    except ValueError:
        return False
    odd = net.is_loopback or net.is_link_local or net.is_multicast or net.is_unspecified
    return WIDEST <= net.prefixlen <= NARROWEST and not odd


# --- names, version, the way back ----------------------------------------------------------------
def look_at_names(f: Facts) -> None:
    said = settings()
    f.port = int(said["PORT"]) if said.get("PORT", "").isdigit() else 8082
    f.short = here.short_address()
    f.scheme = "http" if said.get("KIBOTO_BUILTIN_HTTPS", "").lower() in ("0", "false", "no", "off") else "https"
    note = noted(os.path.join(DATA, "nas_name.json"))
    name = str(note.get("name") or said.get("KIBOTO_NAS_NAME") or "kiboto").lower()
    silent = note.get("enabled") is False or note.get("held") or note.get("numbered")
    f.name = f"{name}.local" if _NAME.match(name) and not silent else ""  # another one may have the name
    found = re.match(r"\d+\.\d+\.\d+", os.path.basename(os.path.realpath(f"{PREFIX}/current")))
    f.version = found.group(0) if found else ""


def look_at_lease(f: Facts) -> bool:
    """After the network went back to automatic: whether a router gave the address, and answers."""
    look_at_network(f)
    return automatic.leased(f.address)


def look_at_files(f: Facts) -> None:
    """What only matters once a fault was found, and lies on the disk."""
    f.network_set = f.net in ("silent", "no_address") and automatic.by_hand()
    look_at_way_back(f)


def look_at_way_back(f: Facts) -> None:
    """The version `kiboto revert` goes back to (native_update._newest_way_back: the newest one kept whole from before
    an update that is not the current one). `back` is what the typed command does with people and passwords: the
    installed command may predate the checks in packaging/kiboto-cli.sh."""
    root, current = f"{PREFIX}/releases", os.path.realpath(f"{PREFIX}/current")
    kept = f"{DATA}/backups/pre-update"
    f.cut = os.path.lexists(f"{PREFIX}/{package_work.SWITCHING}") and not package_work.update_at_work(PREFIX)
    f.current = os.path.basename(current)
    try:
        copies = [os.path.join(kept, n) for n in sorted(os.listdir(kept), reverse=True)[:1000]]
    except OSError:
        copies = []
    for copy in copies:
        note = noted(os.path.join(copy, "manifest.json"))
        name = str(note.get("from_release") or "")
        if note.get("kind") != "update" or not _RELEASE.match(name) or name == os.path.basename(current):
            continue
        whole = os.path.lexists(f"{root}/{name}/venv") and not os.path.lexists(f"{root}/{name}/{UNFINISHED}")
        if whole:  # one cut off while it was unpacked is none (native_update._unfinished)
            break
    else:
        return
    f.before, f.before_day = name, _day(note.get("created_at"))
    f.old = release_floor.below_floor(release_floor.version_from_text(small(f"{root}/{name}/backend/__init__.py")))
    shown, now = _VERSION.match(name), _VERSION.match(os.path.basename(current))
    f.before_version = shown.group(1) if shown else name[:24]
    of = tuple(int(n) for n in shown.group(1).split(".")) if shown else FIRST_WITH_ENCRYPTED
    f.sealed = of < FIRST_WITH_ENCRYPTED and _encrypted()
    if shown and shown.group(2) and now and now.group(1) == shown.group(1):
        f.before_version += f" ({shown.group(2)})"  # two builds of one version
    f.version = f.version or (now.group(1) if now else "")
    f.before_helps, f.typed = has_menu(name), typed_line(f.current)
    code = os.path.realpath(small(f"{PREFIX}/previous", 4096).strip() or current)
    knows = '"back-latest"' in small(f"{code}/backend/services/native_update.py")
    if (
        os.path.dirname(code) != os.path.realpath(root)
        or not knows
        or not os.access(f"{code}/venv/bin/python", os.X_OK)
    ):
        code = current
    # a command that knows records_carry says itself what the version before would lose, before it begins
    asks = "records_carry" in small(COMMAND if f.typed == "kiboto revert" else f"{current}/{CLI}")
    does = small(f"{code}/backend/services/data_snapshot.py")
    f.back = "keeps" if asks or "signin_carry" in does else "all"
    f.machines = not asks and "records_carry" not in does
    f.unlisted = f.machines and _encrypted(copy)


def _encrypted(copy: str = "") -> bool:
    """Whether a shared folder is encrypted, and, with that day's `copy`, whether that has such a list too: only then
    does an older version put one back. Else the list stays today's (records_carry.KEEP)."""
    records = (("encrypted_shares.json", "shares"), ("encrypted_shares_zfs.json", "folders"))
    return any(noted(f"{DATA}/{n}").get(key) and (not copy or os.path.lexists(f"{copy}/{n}")) for n, key in records)


def has_menu(release: str) -> bool:
    return os.path.exists(f"{PREFIX}/releases/{release}/backend/services/help_program.py")


def typed_line(release: str) -> str:
    """What to type to go back from `release`, the current one. The installed command is as old as the machine's first
    version: it may be missing, not know `revert`, or leave it to the version in use alone. "" where none does it."""
    installed = small(COMMAND)
    own = small(f"{PREFIX}/releases/{release}/{CLI}")
    if f"{PREFIX}/previous" in installed and ("records_carry" in installed or "records_carry" not in own):
        return "kiboto revert"
    return f"sh {PREFIX}/current/{CLI} revert" if "revert" in own else ""


def version_of(release: str) -> str:
    """A release's folder's name as a person reads it: 2.1.6 (4d5e6f7)."""
    said = _VERSION.match(release)
    return release[:24] if not said else said.group(1) + (f" ({said.group(2)})" if said.group(2) else "")


def _day(at: Any) -> str:
    """14 December, with its year when that is not this one."""
    try:
        when, year = float(at), time.localtime().tm_year
        said, of = words.day(when), time.localtime(when).tm_year
    except (TypeError, ValueError, OverflowError, OSError):
        return "that day"
    return said if of == year else f"{said} {of}"


def switch() -> dict[str, Any]:
    """How far going back is, by what only root can write: the lock, the switch's own record and the current
    version. The recorded result is the web process's to write: it only ever adds a warning."""
    busy = package_work.update_at_work(PREFIX)  # first: the record goes before the lock
    path = f"{PREFIX}/{package_work.SWITCHING}"
    marked, of = os.path.lexists(path), os.path.realpath(f"{PREFIX}/current")
    current = os.path.basename(of) if os.path.isdir(of) else ""  # the link is gone, or leads nowhere
    said = f"{noted(path).get('sign_ins') or ''} {noted(f'{DATA}/update_result.json').get('reason') or ''}"
    return {"busy": busy, "marked": marked, "current": current, "people": SIGN_INS_SAID in said}
