"""Find the NAS by name (NFEAT-8): a small multicast DNS responder (RFC 6762, DNS-SD RFC 6763).

Runs in its own container on the host's network (the app's own container can't reach the LAN's
multicast), started by nas_name.py with the app's image. Standard library only.

It answers "<name>.local" with the NAS's address, so http://<name>.local:<port> works in a
browser on macOS, iOS, Windows 10+, Android and Linux, and \\\\<name>.local in Windows Explorer.
It advertises the web page (_http._tcp) and, when the host shares files over SMB, the file
server (_smb._tcp, with a server icon in Finder's sidebar), and Kiboto's own Time Machine
shares as backup disks (_adisk._tcp) so a Mac offers them in Time Machine. Older names (after a rename or the
rebrand) answer too, so bookmarks keep working, but only while no other device has them: a second Kiboto that
was given a name of its own must not answer for the first one's kiboto.local (Keeper). It shares port 5353 with a responder the host
may already run (Unraid's avahi).

Arguments: --names (first is the name, the rest still answer), --label (shown in Finder),
--http-port, --ip (else the address of the default route), --timemachine (a Time Machine share;
repeat it for more), --windows (also answer Windows' own search, so PCs list the NAS under
Network: wsd_responder.py, with --workgroup and --device).
"""

import argparse
import importlib
import os
import random
import signal
import socket
import struct
import sys
import threading
import time
from typing import Any

GROUP, PORT = "224.0.0.251", 5353
A, PTR, TXT, AAAA, SRV, NSEC, ANY = 1, 12, 16, 28, 33, 47, 255
IN, CACHE_FLUSH = 1, 0x8000
TTL_HOST, TTL_OTHER = 120, 4500
SERVICES = "_services._dns-sd._udp.local"
MAX_PACKET = 9000


# --- wire format --------------------------------------------------------------------------------
def encode_name(name: str) -> bytes:
    out = b""
    for label in name.rstrip(".").split("."):
        raw = label.encode("utf-8")[:63]
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def read_name(buf: bytes, off: int) -> tuple[str, int]:
    """A name at `off` (following compression pointers); returns it and the offset after it."""
    labels, end, jumps = [], None, 0
    while True:
        if off >= len(buf):
            raise ValueError("name runs past the packet")
        n = buf[off]
        if n & 0xC0 == 0xC0:
            if off + 1 >= len(buf) or jumps > 16:
                raise ValueError("bad pointer")
            if end is None:
                end = off + 2
            off = ((n & 0x3F) << 8) | buf[off + 1]
            jumps += 1
            continue
        if n == 0:
            return ".".join(labels), (end if end is not None else off + 1)
        if n > 63 or off + 1 + n > len(buf):
            raise ValueError("bad label")
        labels.append(buf[off + 1 : off + 1 + n].decode("utf-8", "replace"))
        off += 1 + n


def parse_query(buf: bytes) -> tuple[int, list[tuple[str, int, int]]] | None:
    """(id, [(name, type, class)]) of a query; None for a response or a broken packet."""
    try:
        qid, flags, qd = struct.unpack("!HHH", buf[:6])
        if flags & 0x8000:
            return None
        off, out = 12, []
        for _ in range(min(qd, 64)):
            name, off = read_name(buf, off)
            qtype, qclass = struct.unpack("!HH", buf[off : off + 4])
            off += 4
            out.append((name.lower(), qtype, qclass))
        return qid, out
    except (ValueError, struct.error):
        return None


def _records(buf: bytes, response: bool) -> list[tuple[str, int, bytes]]:
    """The (name, type, rdata) of a response's answers, or of what a probe says it wants (its authority
    section, RFC 6762 8.2). Records being taken back (TTL 0) are left out. [] for the other kind of packet."""
    try:
        _qid, flags, qd, an, ns = struct.unpack("!HHHHH", buf[:10])
        if bool(flags & 0x8000) != response:
            return []
        off = 12
        for _ in range(qd):
            _name, off = read_name(buf, off)
            off += 4
        out = []
        for i in range(min(an, 64) + (0 if response else min(ns, 64))):
            name, off = read_name(buf, off)
            rtype, _cls, ttl, rdlen = struct.unpack("!HHIH", buf[off : off + 10])
            off += 10
            if ttl and (response or i >= an):
                out.append((name.lower(), rtype, buf[off : off + rdlen]))
            off += rdlen
        return out
    except (ValueError, struct.error):
        return []


def answer_names(buf: bytes) -> list[tuple[str, int, bytes]]:
    """The (name, type, rdata) of a response's answers (for spotting another device with our name)."""
    return _records(buf, response=True)


def record(name: str, rtype: int, ttl: int, rdata: bytes, flush: bool = True) -> bytes:
    cls = IN | (CACHE_FLUSH if flush else 0)
    return encode_name(name) + struct.pack("!HHIH", rtype, cls, ttl, len(rdata)) + rdata


def txt(*items: str) -> bytes:
    return b"".join(bytes([len(i.encode())]) + i.encode() for i in items) or b"\x00"


# --- what we answer -----------------------------------------------------------------------------
class Responder:
    def __init__(
        self,
        names: list[str],
        ip: str,
        http_port: int,
        instance: str,
        smb: bool = False,
        timemachine: list[str] | None = None,
    ):
        self.names = [n.lower().removesuffix(".local") for n in names if n]
        self.host = f"{self.names[0]}.local"
        self.ip = ip
        self.own = {socket.inet_aton(ip)}  # this machine's addresses, on every port: never another device
        self.asking = ""  # the name being probed: not answered for until it is ours
        self.keeper: Keeper | None = None
        self.http_port = http_port
        self.instance = instance
        self.smb = smb
        self.timemachine = [t for t in (timemachine or []) if t][:16]

    def rename(self, name: str) -> None:
        self.names[0] = name
        self.host = f"{name}.local"

    def _a(self, host: str, ttl: int, flush: bool = True) -> bytes:
        return record(host, A, ttl, socket.inet_aton(self.ip), flush)

    def services(self) -> dict[str, tuple[str, int, bytes]]:
        """service type -> (instance name, port, TXT)"""
        out = {"_http._tcp.local": (f"{self.instance}._http._tcp.local", self.http_port, txt("path=/"))}
        if self.smb:
            out["_smb._tcp.local"] = (f"{self.instance}._smb._tcp.local", 445, txt())
            out["_device-info._tcp.local"] = (f"{self.instance}._device-info._tcp.local", 0, txt("model=Xserve"))
            if self.timemachine:  # Apple's backup-disk record: Time Machine lists these shares
                disks = [f"dk{i}=adVN={share[:200]},adVF=0x82" for i, share in enumerate(self.timemachine)]
                text = txt("sys=waMa=0,adVF=0x100", *disks)
                out["_adisk._tcp.local"] = (f"{self.instance}._adisk._tcp.local", 9, text)
        return out

    def _no_ipv6(self, host: str, ttl: int, flush: bool = True) -> bytes:
        """NSEC saying the name has an IPv4 address and nothing else, so a resolver asking for
        IPv6 hears "none" at once instead of waiting (RFC 6762 6.1)."""
        return record(host, NSEC, ttl, encode_name(host) + bytes([0, 1, 0x40]), flush)

    def _service_records(self, stype: str, ttl: int, flush: bool = True) -> tuple[list[bytes], list[bytes]]:
        inst, port, text = self.services()[stype]
        answers = [record(stype, PTR, ttl, encode_name(inst), flush=False)]
        extra = [record(inst, TXT, ttl, text, flush)]
        if port:
            srv = struct.pack("!HHH", 0, 0, port) + encode_name(self.host)
            extra.insert(0, record(inst, SRV, ttl, srv, flush))
            extra.append(self._a(self.host, min(ttl, TTL_HOST), flush))
        return answers, extra

    def answers(
        self, questions: list[tuple[str, int, int]], ttl_cap: int | None = None
    ) -> tuple[list[bytes], list[bytes]]:
        """(answers, additional records) for a query's questions. With `ttl_cap` (a one-shot
        resolver) the TTLs are capped and no record carries the cache-flush bit (RFC 6762 6.7)."""
        flush = ttl_cap is None

        def ttl(t: int) -> int:
            return min(t, ttl_cap) if ttl_cap is not None else t

        answers: list[bytes] = []
        extra: list[bytes] = []
        services = self.services()
        for name, qtype, _qclass in questions:
            host = name.removesuffix(".local")
            if host == self.asking:
                continue
            if name.endswith(".local") and host in self.names and qtype in (A, ANY):
                answers.append(self._a(name, ttl(TTL_HOST), flush))
                extra.append(self._no_ipv6(name, ttl(TTL_HOST), flush))
            elif name.endswith(".local") and host in self.names and qtype == AAAA:
                answers.append(self._no_ipv6(name, ttl(TTL_HOST), flush))
                extra.append(self._a(name, ttl(TTL_HOST), flush))
            elif name == SERVICES and qtype in (PTR, ANY):
                answers += [record(SERVICES, PTR, ttl(TTL_OTHER), encode_name(s), flush=False) for s in services]
            elif name in services and qtype in (PTR, ANY):
                a, x = self._service_records(name, ttl(TTL_OTHER), flush)
                answers += a
                extra += x
            else:
                for inst, port, text in services.values():
                    if name != inst.lower():
                        continue
                    if qtype in (SRV, ANY) and port:
                        srv = struct.pack("!HHH", 0, 0, port) + encode_name(self.host)
                        answers.append(record(inst, SRV, ttl(TTL_OTHER), srv, flush))
                        extra.append(self._a(self.host, ttl(TTL_HOST), flush))
                    if qtype in (TXT, ANY):
                        answers.append(record(inst, TXT, ttl(TTL_OTHER), text, flush))
        return answers, [x for x in dict.fromkeys(extra) if x not in answers]

    def reply(self, packet: bytes, src_port: int) -> bytes | None:
        """The response to a query packet, or None when it asks nothing of ours. A query from a port
        other than 5353 is a one-shot (legacy) resolver, e.g. Windows: it gets its id and question
        back and short TTLs, sent to it directly (RFC 6762 6.7)."""
        q = parse_query(packet)
        if not q:
            return None
        qid, questions = q
        legacy = src_port != PORT
        answers, extra = self.answers(questions, ttl_cap=10 if legacy else None)
        if not answers:
            return None
        head_q = b""
        if legacy:
            head_q = b"".join(encode_name(n) + struct.pack("!HH", t, IN) for n, t, _c in questions)
        qd = len(questions) if legacy else 0
        header = struct.pack("!HHHHHH", qid if legacy else 0, 0x8400, qd, len(answers), 0, len(extra))
        return header + head_q + b"".join(answers) + b"".join(extra)

    def announcement(self, goodbye: bool = False) -> bytes:
        """Everything we own, sent unasked at start (and with TTL 0 when going away)."""
        t_host, t_other = (0, 0) if goodbye else (TTL_HOST, TTL_OTHER)
        recs = [self._a(f"{n}.local", t_host) for n in self.names]
        for stype in self.services():
            a, x = self._service_records(stype, t_other)
            recs += a + [r for r in x if r not in recs]
        return struct.pack("!HHHHHH", 0, 0x8400, 0, len(recs), 0, 0) + b"".join(recs)

    def address_of(self, name: str, ttl: int) -> bytes:
        """One name's address by itself: announced, or taken back with TTL 0. Taking ours back must not
        tell anyone to forget the other device's (the cache-flush bit)."""
        return struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0) + self._a(f"{name}.local", ttl, flush=ttl > 0)

    def taken_by_other(self, packet: bytes, only: str = "") -> bool:
        """Another device answering for our name with another address (RFC 6762 9); `only`: for this one."""
        return bool(self.others_names(packet, [only] if only else self.names))

    def others_names(self, packet: bytes, names: list[str]) -> list[str]:
        """Those of `names` another device answers for in this packet."""
        found = {
            n.removesuffix(".local") for n, rtype, rdata in answer_names(packet) if rtype == A and rdata not in self.own
        }
        return [n for n in names if n in found]

    def loses_tie(self, packet: bytes, name: str) -> bool:
        """Another device asks for the same name in the same moment, and its address is the higher one: it
        gets the name (RFC 6762 8.2)."""
        mine = socket.inet_aton(self.ip)
        return any(
            rtype == A and n == f"{name}.local" and rdata not in self.own and rdata > mine
            for n, rtype, rdata in _records(packet, response=False)
        )

    def wanted_by_other(self, packet: bytes, sender: str) -> list[str]:
        """The older names another device is about to take as its own name (it probes for them)."""
        q = parse_query(packet)
        if not q or not packet or _packed(sender) in self.own:
            return []
        claims = {n for n, _t, rdata in _records(packet, response=False) if rdata not in self.own}
        asked = {n for n, t, c in q[1] if t == ANY and (c & 0x8000 or n in claims)}
        return [n for n in self.names[1:] if f"{n}.local" in asked]


def _packed(ip: str) -> bytes:
    try:
        return socket.inet_aton(ip)
    except OSError:
        return b""


# --- the network side ---------------------------------------------------------------------------
def default_ip() -> str:
    """The address of the interface with the default route (no packet is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]


def current_ip() -> str | None:
    """default_ip, or None while the NAS has no route (cable out, or the router is still starting)."""
    try:
        return default_ip()
    except OSError:
        return None


def wait_for_ip(pause: float = 5.0, sleep: Any = time.sleep) -> str:
    """The NAS's address, waited for: after a power cut the NAS is often up before the router."""
    said = False
    while True:
        ip = current_ip()
        if ip:
            return ip
        if not said:
            print("[mdns] no network yet; waiting for an address", flush=True)
            said = True
        sleep(pause)


# interfaces that are not a home network: the machine itself, containers, virtual machines, VPNs, and
# Kiboto's own private networks (light machines' lxcbr0, friends' backups kbfbk0 and tunnels kbfed*).
# One of those coming or going is no reason to start again, and the name never points at them.
NOT_LAN = (
    *("lo", "docker", "br-", "veth", "virbr", "lxcbr", "vnet", "kbt", "kbfbk", "kbfed"),
    *("tap", "tun", "tailscale", "zt", "wg", "wt"),
)
SIOCGIFADDR, SIOCGIFFLAGS, IFF_UP = 0x8915, 0x8913, 0x1


def _if_ip(name: str) -> str | None:
    """The IPv4 address of an interface that is up, or None (standard library only)."""
    import fcntl

    packed = struct.pack("256s", name.encode()[:15])
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            flags = struct.unpack("H", fcntl.ioctl(s.fileno(), SIOCGIFFLAGS, packed)[16:18])[0]
            if not flags & IFF_UP:
                return None
            return socket.inet_ntoa(fcntl.ioctl(s.fileno(), SIOCGIFADDR, packed)[20:24])
        except OSError:
            return None


def lan_ips(names: list[str] | None = None, ip_of: Any = None) -> list[str]:
    """The addresses of the NAS on its home networks: each port that is up and has one."""
    ip_of = ip_of or _if_ip
    names = names if names is not None else [n for _, n in socket.if_nameindex()]
    found = []
    for name in names:
        if name.startswith(NOT_LAN):
            continue
        ip = ip_of(name)
        if ip and not ip.startswith("127.") and ip not in found:
            found.append(ip)
    return found


def other_ports(main_ip: str, args: Any, names: list[str], label: str, port: int) -> list[str]:
    """Answers on each other port of the NAS with that port's own address, each on a thread of its
    own (a NAS on two networks is found by name on both). Returns the addresses it answers on."""

    started = []
    for ip in lan_ips():
        if ip == main_ip:
            continue
        try:
            sock = open_socket(ip)
        except OSError as e:
            print(f"[mdns] not answering on {ip}: {e}", flush=True)
            continue
        r = Responder(names, ip, port, label, smb=smb_open(ip), timemachine=args.timemachine)
        r.own |= own_addresses()
        threading.Thread(target=_answer_on, args=(sock, r, ip, False), daemon=True, name=f"mdns-{ip}").start()
        started.append(ip)
    return started


def own_addresses() -> set[bytes]:
    return {socket.inet_aton(ip) for ip in lan_ips()}


def _answer_on(sock: Any, r: "Responder", ip: str, follow: bool) -> int:
    """Another port of the machine: another network, where other devices may have our names."""
    r.keeper = Keeper(sock, r)
    r.keeper.claim_name()
    r.keeper.announce()
    return serve(sock, r, ip, follow)


ADDRESS_CHECK_SECS = 60.0
ADDRESS_CHANGED = 3  # the exit code: the container starts again and announces the new address


def serve(sock: Any, r: "Responder", ip: str, follow: bool, clock: Any = time.time, ports: Any = None) -> int:
    """Answers questions for the name. When the router gives the NAS another address, it stops
    (ADDRESS_CHANGED), so the name does not keep pointing at the old one. An address given by
    hand (--ip) is not followed."""
    next_check = clock() + ADDRESS_CHECK_SECS
    keeper = getattr(r, "keeper", None)
    while True:
        sock.settimeout(keeper.wait(ADDRESS_CHECK_SECS) if keeper else ADDRESS_CHECK_SECS)
        try:
            data, (addr, src_port) = sock.recvfrom(MAX_PACKET)
        except OSError:
            data = None
        if keeper:
            if data:
                keeper.heard(data, addr)
            keeper.work()
        if data:
            out = r.reply(data, src_port)
            if out:
                sock.sendto(out, (addr, src_port) if src_port != PORT else (GROUP, PORT))
        if follow and clock() >= next_check:
            next_check = clock() + ADDRESS_CHECK_SECS
            now_ip = current_ip()
            if now_ip and now_ip != ip:
                print(f"[mdns] the address changed from {ip} to {now_ip}; starting again", flush=True)
                return ADDRESS_CHANGED
            if ports is not None and sorted(lan_ips()) != ports:
                print("[mdns] the NAS's ports changed; starting again", flush=True)
                return ADDRESS_CHANGED


def smb_open(ip: str) -> bool:
    try:
        with socket.create_connection((ip, 445), timeout=1.0):
            return True
    except OSError:
        return False


def _shared(addr: tuple[str, int]) -> socket.socket:
    """A UDP socket on port 5353 next to the host's own responder (Unraid's avahi)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError:  # the host's responder may not allow it; SO_REUSEADDR is enough here
            print("[mdns] sharing port 5353 without SO_REUSEPORT", flush=True)
    s.bind(addr)
    return s


class Link:
    """The responder's two sockets, not one on every interface: it listens on the mDNS group's
    address only, and sends from the NAS's own address, both on port 5353 (a one-shot resolver such
    as Windows takes answers only from that port)."""

    def __init__(self, ip: str):
        self.rx = _shared((GROUP, PORT))
        self.rx.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(GROUP) + socket.inet_aton(ip))
        try:  # only this port's questions, also when another port of the NAS has joined the group too
            self.rx.setsockopt(socket.IPPROTO_IP, getattr(socket, "IP_MULTICAST_ALL", 49), 0)
        except OSError:
            print("[mdns] hearing every port's questions on each socket", flush=True)
        self.tx = _shared((ip, PORT))
        self.tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
        self.tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)

    def recvfrom(self, size: int) -> tuple[bytes, Any]:
        return self.rx.recvfrom(size)

    def sendto(self, data: bytes, addr: tuple[str, int]) -> int:
        return self.tx.sendto(data, addr)

    def settimeout(self, value: float | None) -> None:
        self.rx.settimeout(value)


def open_socket(ip: str) -> Link:
    return Link(ip)


PROBES, PROBE_SECS = 3, 0.25
TIE_SECS = 1.0
TIES = 5  # so often it waits for another device that asks for the same name in the same moment


def probe(sock: Any, r: Responder, name: str = "", older: bool = False) -> bool:
    """Asks three times whether anyone else answers for our name; True when it is free. Meanwhile the
    names that are ours already are answered for.

    An older name (`older`) is asked for as any device would: that is no claim, so whoever has it as its
    own name, or just keeps it, answers and keeps it."""
    name = name or r.names[0]
    r.asking = name
    try:
        for _ in range(TIES):
            found = _probe_once(sock, r, name, older)
            if found is not None:
                return found
            time.sleep(TIE_SECS)  # the other one got it: by now it answers, unless it went away again
        return False
    finally:
        r.asking = ""


def _probe_once(sock: Any, r: Responder, name: str, older: bool) -> bool | None:
    """True free, False taken, None when another device asks for it too and goes first."""
    _catch_up(sock, r)
    for n in range(PROBES):
        sock.sendto(_question(r, name, older, first=n == 0), (GROUP, PORT))
        deadline = time.time() + PROBE_SECS
        while (left := deadline - time.time()) > 0:
            sock.settimeout(left)
            try:
                data, (addr, port) = sock.recvfrom(MAX_PACKET)
            except TimeoutError:
                break
            if r.taken_by_other(data, name):
                return False
            if not older and r.loses_tie(data, name):
                return None
            out = r.reply(data, port)
            if out:
                sock.sendto(out, (addr, port) if port != PORT else (GROUP, PORT))
    return True


def _catch_up(sock: Any, r: Responder) -> None:
    """What waited in the socket is from before our question, so it says nothing about who has the name now:
    a box may have answered somebody just before it gave the name up. Questions still get their answer."""
    sock.settimeout(0)
    for _ in range(500):
        try:
            data, (addr, port) = sock.recvfrom(MAX_PACKET)
        except OSError:
            return
        out = r.reply(data, port)
        if out:
            sock.sendto(out, (addr, port) if port != PORT else (GROUP, PORT))


def _question(r: Responder, name: str, older: bool, first: bool) -> bytes:
    host = f"{name}.local"
    if older:
        return struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0) + encode_name(host) + struct.pack("!HH", A, IN)
    # what we would answer goes with it, for a tie. Only the first asks for an answer sent straight to us:
    # one of those reaches the port, which a responder of the host may be reading
    kind = struct.pack("!HH", ANY, IN | (0x8000 if first else 0))
    want = record(host, A, TTL_HOST, socket.inet_aton(r.ip), flush=False)
    return struct.pack("!HHHHHH", 0, 0, 1, 0, 1, 0) + encode_name(host) + kind + want


OLDER_AFTER = 1.5  # a name of one's own goes first: a box that starts in the same moment claims it by then
GIVEN_WAY = 5.0  # a device that asked for one of our older names has it by then, or never took it
LOOK_AGAIN = 600.0  # a name another device has: free again one day, when that device is gone
LOOK_MOST = 3 * 3600.0  # ... for a name it took back and lost again, twice as long each time up to this
CONFLICT_WAIT = 1.0  # one to three of these, so two boxes do not ask in the same moment for ever
CONFLICT_PAUSE = 10.0
SUFFIXES = 9


class Keeper:
    """Which of its names this box really answers to (RFC 6762 8 and 9). The name itself is claimed first,
    and becomes name-2 when another device has it. The older ones are taken only when nobody answers for
    them, and given up as soon as another device wants or uses them.

    A box that had to become name-2 asks for its own name again from time to time, and has it back once
    nobody else answers for it. name-2 then goes on as an older name: somebody may have kept that address."""

    def __init__(self, sock: Any, r: Responder, tell: Any = None, clock: Any = time.monotonic):
        self.sock, self.r, self.tell, self.clock = sock, r, tell, clock
        self.name = r.names[0]
        self.older = r.names[1:]
        self.taken: list[str] = []
        self.due = {n: 0.0 for n in self.older}
        self.again: dict[str, float] = {}  # a second announcement, a second after the first
        self.calm_at = 0.0
        self.claim_at: float | None = None  # when to ask for the name itself once more
        self.back_at: float | None = None  # while it is name-2: when to look whether its own name is free
        self.look = LOOK_AGAIN
        self.got_back = False
        r.names = r.names[:1]

    def claim_name(self) -> None:
        """Before anything is announced."""
        time.sleep(random.uniform(0, PROBE_SECS))  # noqa: S311  (boxes that got power back together)
        self._claim()
        now = self.clock()
        self.due = {n: now + OLDER_AFTER for n in self.older if n != self.r.names[0]}
        self._look_later()
        self._say()

    def _look_later(self) -> None:
        self.back_at = None if self.r.names[0] == self.name else self.clock() + self.look

    def _claim(self) -> None:
        for n in range(1, SUFFIXES + 1):
            tail = f"-{n}" if n > 1 else ""
            name = self.name[: 63 - len(tail)] + tail
            self.r.rename(name)
            if probe(self.sock, self.r, name):
                return
            # a box that only has it as an older name may have answered someone just before it heard us
            time.sleep(TIE_SECS)
            if probe(self.sock, self.r, name):
                return
            print(f"[mdns] {name}.local is taken by another device", flush=True)

    def wait(self, longest: float) -> float:
        own = [at for at in (self.claim_at, self.back_at) if at is not None]
        soonest = min([*self.due.values(), *self.again.values(), *own], default=None)
        return longest if soonest is None else min(longest, max(0.01, soonest - self.clock()))

    def heard(self, packet: bytes, sender: str) -> None:
        """Another device's packet, before it is answered: older names it wants or uses are its own now."""
        r, now = self.r, self.clock()
        for name in r.wanted_by_other(packet, sender):
            self._leave(name, now + GIVEN_WAY)
        for name in r.others_names(packet, list(r.names)):
            if name != r.names[0]:
                self._leave(name, now + CONFLICT_WAIT * random.uniform(1, 3))  # noqa: S311
            elif now >= self.calm_at:
                # said again at once, so a box that has it only as an older name gives it up; then asked for
                self.calm_at = now + CONFLICT_PAUSE
                self.sock.sendto(r.address_of(name, TTL_HOST), (GROUP, PORT))
                self.claim_at = now + CONFLICT_WAIT

    def _claim_again(self) -> None:
        r, before = self.r, self.r.names[0]
        self._claim()
        r.names = list(dict.fromkeys(r.names))  # name-2 may have been one of the older ones
        self.due.pop(r.names[0], None)
        self.taken = [n for n in self.taken if n != r.names[0]]
        if before != r.names[0]:
            self.sock.sendto(r.address_of(before, 0), (GROUP, PORT))
            if before in self.older:
                self.taken.append(before)
                self.due[before] = self.clock() + LOOK_AGAIN
            if before == self.name and self.got_back:
                self.look = min(self.look * 2, LOOK_MOST)  # a device that comes and goes: less and less often
        self._look_later()
        self.announce()
        self._say()

    def _take_back(self) -> None:
        """Its own name, if it is free by now. It asks as for a new claim: whoever has it as its own name
        answers and keeps it, and a box that only had it before gives it up."""
        r, had = self.r, self.r.names[0]
        if not probe(self.sock, r, self.name):
            self._look_later()
            return
        print(f"[mdns] {self.name}.local is free again", flush=True)
        self.got_back, self.back_at = True, None
        if had not in self.older:
            self.older.append(had)
        r.names = [self.name, *[n for n in self.older if n in r.names]]
        r.rename(self.name)
        self.announce()
        self._say()

    def announce(self) -> None:
        """All of it, now and once more a second later; questions are answered in between."""
        self.sock.sendto(self.r.announcement(), (GROUP, PORT))
        self.again[""] = self.clock() + 1.0

    def _leave(self, name: str, look_at: float) -> None:
        if name in self.r.names[1:]:
            self.r.names.remove(name)
            self.again.pop(name, None)
            self.due[name] = look_at
            self._say()

    def work(self) -> None:
        now = self.clock()
        if self.claim_at is not None and self.claim_at <= now:
            self.claim_at = None
            self._claim_again()
        elif self.back_at is not None and self.back_at <= now:
            self._take_back()
        for name in [n for n, at in self.again.items() if at <= now]:
            del self.again[name]
            if not name:
                self.sock.sendto(self.r.announcement(), (GROUP, PORT))
            elif name in self.r.names:
                self.sock.sendto(self.r.address_of(name, TTL_HOST), (GROUP, PORT))
        for name in [n for n, at in self.due.items() if at <= now]:
            del self.due[name]
            free = probe(self.sock, self.r, name, older=True)
            self.taken = [n for n in self.taken if n != name] + ([] if free else [name])
            if free:
                held = {*self.r.names[1:], name}
                self.r.names[1:] = [n for n in self.older if n in held]
                self.again[name] = self.clock() + 1.0
            else:
                self.due[name] = self.clock() + LOOK_AGAIN
            # announced, or our own address for it taken back where it was given out before
            self.sock.sendto(self.r.address_of(name, TTL_HOST if free else 0), (GROUP, PORT))
            self._say()

    def _say(self) -> None:
        if self.tell:
            asking = [n for n in self.older if n not in self.r.names and n not in self.taken]
            self.tell(self.r.names, self.taken, asking)


def tell_kiboto(names: list[str], taken: list[str], asking: list[str]) -> None:
    """What it answers to, for Kiboto to show (nas_name.answers): in the service's status line, and in
    the log, which is where a container's is read."""
    line = f"answers={','.join(names)} taken={','.join(taken)} asking={','.join(asking)}"
    print(f"[mdns] {line}", flush=True)
    where = os.environ.get("NOTIFY_SOCKET", "")
    if not where:
        return
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(f"STATUS={line}".encode(), "\0" + where[1:] if where.startswith("@") else where)
    except OSError as e:
        print(f"[mdns] the service's status was not set: {e}", flush=True)


def windows_answerer() -> Any:
    """The answerer for Windows' search, from beside this file: in its container this script runs
    on its own, without the package around it."""
    try:
        return importlib.import_module("wsd_responder")
    except ImportError:
        return importlib.import_module("backend.services.wsd_responder")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Answers <name>.local on the home network.")
    ap.add_argument("--names", default="kiboto", help="the name, then older names that still answer")
    ap.add_argument("--label", default="Kiboto", help="how Finder lists the NAS")
    ap.add_argument("--http-port", type=int, default=80)
    ap.add_argument("--ip", default="")
    ap.add_argument(
        "--every-port", action="store_true", help="answer on every home network port, each with its own address"
    )
    ap.add_argument("--timemachine", action="append", default=[], help="a Time Machine share (repeat for more)")
    ap.add_argument("--windows", action="store_true", help="also answer Windows' search (WS-Discovery)")
    ap.add_argument("--workgroup", default="WORKGROUP")
    ap.add_argument("--device", default="", help="what the Windows device address is made from")
    args = ap.parse_args(argv)
    names = [n.strip() for n in args.names.split(",") if n.strip()]
    ip = args.ip or wait_for_ip()
    port = args.http_port
    r = Responder(names, ip, port, args.label, smb=smb_open(ip), timemachine=args.timemachine)
    r.own |= own_addresses()
    sock = open_socket(ip)
    r.keeper = Keeper(sock, r, tell_kiboto)
    r.keeper.claim_name()
    r.keeper.announce()
    print(f"[mdns] {', '.join(n + '.local' for n in r.names)} -> {ip}, web on port {port}, smb={r.smb}", flush=True)
    ports = None
    if args.every_port and not args.ip:
        for other in other_ports(ip, args, names, args.label, port):
            print(f"[mdns] and -> {other} on that port", flush=True)
        ports = sorted(lan_ips())
    # Windows lists a computer, so only where files are served over SMB; a host that has its own
    # answerer keeps it (the port is taken, and this one says so and stays out)
    windows: list[Any] = []

    def list_for_windows() -> None:
        found = windows_answerer().start(r.names[0], ip, args.workgroup, args.device, port)
        if found is not None:
            windows.append(found)

    # beside the answering, never before it: its start looks this machine up in DNS, which takes ten
    # seconds and more while the router is still starting, and a silent owner loses its name meanwhile
    if args.windows and r.smb:
        threading.Thread(target=list_for_windows, name="windows-listing", daemon=True).start()

    def bye(*_a: object) -> None:
        try:
            sock.sendto(r.announcement(goodbye=True), (GROUP, PORT))
            for w in windows:
                w.stop()
        finally:
            sys.exit(0)

    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)
    return serve(sock, r, ip, follow=not args.ip, ports=ports)


if __name__ == "__main__":
    sys.exit(main())
