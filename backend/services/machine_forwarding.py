"""Machines on Kiboto's bridges keep their network on a machine with Docker (part of the firewall).

Docker sets the policy of iptables' FORWARD chain to drop. With br_netfilter loaded
(bridge-nf-call-iptables=1) a frame bridged from one port of a bridge to another passes that
chain too, so without more: two machines on one bridge (a virtual machine and the router machine
on a LAN bridge, a virtual machine and a light machine) don't reach each other, a machine on the
household bridge doesn't reach the home network, and light machines on LXC's private network
(lxcbr0) don't reach the internet. Kiboto's own nftables table (firewall.py) can't let them
through: an accept in one table doesn't undo a drop in another. Docker's own place for rules of
one's own is its DOCKER-USER chain, judged before Docker's rules; Kiboto keeps its lines there,
each marked with COMMENT, in iptables and in ip6tables alike (when Docker keeps that chain for
IPv6 too), and never touches another line:

- for each bridge a machine is on (a machine's tap, a light machine's end) and each VLAN bridge
  Kiboto made (kbb...): frames that come in and go out on that same bridge (-i X -o X). That is
  bridging inside one network, never routing between two: nothing from outside is let in.
- while lxcbr0 is there: what the light machines send out, except to Docker's own networks (Docker
  keeps judging those), and the answers to it (-o lxcbr0, related or established). Nothing starts
  a connection into lxcbr0.

Root does this (the host door on Kiboto OS): when a machine's tap joins or leaves a bridge, when a
light machine starts or stops, when the firewall is loaded, and every minute (watch), so after
Docker starts or restarts, after a reboot or after another tool emptied the chain, the lines are
back within a minute. Where Docker keeps no such chain (no Docker, or its nftables backend) nothing
drops these frames and nothing is done. In Companion the host's firewall is the host's own: left
alone, as firewall.py leaves it.

No heavy imports here: the host door, which runs as root, loads it.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import threading
import time
from collections.abc import Callable, Iterable

from backend.services import vm_net

CHAIN = "DOCKER-USER"
COMMENT = "kiboto-machines"
LXC_BRIDGE = "lxcbr0"  # lxc_rules.NAT_BRIDGE: LXC's own private network
TOOLS = (
    ("iptables", ("/usr/sbin/iptables", "/sbin/iptables")),
    ("ip6tables", ("/usr/sbin/ip6tables", "/sbin/ip6tables")),
)
WATCH_SECS = 60
NET = "/sys/class/net"
_LINK = re.compile(r"[A-Za-z0-9_.-]{1,15}")
_DOCKER = re.compile(r"docker0|br-[0-9a-f]{12}")  # Docker's own networks (vm_net)
_TAP = re.compile(r"kbt[0-9a-f]{8}(n[1-3])?")  # a machine's tap (vm_tap.TAP)
_LOCK = threading.Lock()  # one change of the chain at a time: the door's ops and its watch
_last: dict[str, list[str] | None] = {"wanted": None}  # what the last look wanted ([]: nothing)

Run = Callable[[list[str]], tuple[int, str]]


def _default_run(cmd: list[str]) -> tuple[int, str]:
    from backend.services import host_basics  # the door's own runner (ADR 0006)

    return host_basics.run(cmd, 15)


def _members(net: str, bridge: str) -> list[str]:
    try:
        return sorted(os.listdir(os.path.join(net, bridge, "brif")))
    except OSError:
        return []


def _light_links() -> set[str]:
    """The bridges light machines join at their start (root's own records, lxc_host)."""
    from backend.services import lxc_host

    try:
        return {str(r.get("link") or "") for r in lxc_host.records()}
    except (OSError, ValueError):
        return set()


def bridges(net: str = NET, also: Iterable[str] = (), light: set[str] | None = None) -> tuple[bool, list[str]]:
    """(lxcbr0 is here, the other bridges machines are on): a bridge with a machine's tap, a VLAN
    bridge Kiboto made, a light machine's bridge while a container end (veth) is on it, and `also`
    (a light machine about to join one). Never Docker's own networks."""
    try:
        names = sorted(os.listdir(net))
    except OSError:
        return False, []
    wanted = set(also)
    found = []
    for name in names:
        if not _LINK.fullmatch(name) or _DOCKER.fullmatch(name) or name == LXC_BRIDGE:
            continue
        if not os.path.isdir(os.path.join(net, name, "bridge")):
            continue
        members = _members(net, name)
        if name in wanted or vm_net.VLAN_BRIDGE.fullmatch(name) or any(_TAP.fullmatch(m) for m in members):
            found.append(name)
        elif any(m.startswith("veth") for m in members):
            light = _light_links() if light is None else light
            if name in light:
                found.append(name)
    return os.path.isdir(os.path.join(net, LXC_BRIDGE, "bridge")), found


def wanted(lxc: bool, same: list[str]) -> list[str]:
    """Kiboto's lines in DOCKER-USER, in order, as `iptables -S` prints them (without -A CHAIN)."""
    mark = f"-m comment --comment {COMMENT}"
    out = []
    if lxc:
        out += [
            f"-i {LXC_BRIDGE} -o docker0 {mark} -j RETURN",  # Docker judges its own networks
            f"-i {LXC_BRIDGE} -o br-+ {mark} -j RETURN",
            f"-i {LXC_BRIDGE} {mark} -j ACCEPT",  # light machines out to the internet
            f"-o {LXC_BRIDGE} -m conntrack --ctstate RELATED,ESTABLISHED {mark} -j ACCEPT",  # and the answers
            f"-o {LXC_BRIDGE} {mark} -j DROP",  # nothing else starts a connection to a light machine
        ]
    out += [f"-i {b} -o {b} {mark} -j ACCEPT" for b in same if _LINK.fullmatch(b)]
    return out


def _words(line: str) -> list[str]:
    try:
        return shlex.split(line)
    except ValueError:
        return line.split()


def same_rule(a: str, b: str) -> bool:
    """Two lines of the chain say the same, whatever order iptables prints the options in."""

    def groups(line: str) -> tuple[tuple[str, ...], ...]:
        out: list[tuple[str, ...]] = []
        for w in _words(line):
            if w.startswith("-") or not out:
                out.append((w,))
            else:
                out[-1] = (*out[-1], w)
        return tuple(sorted(out))

    return groups(a) == groups(b)


def _ours(line: str) -> bool:
    return COMMENT in _words(line)


def _tool(name: str, places: tuple[str, ...]) -> str:
    return shutil.which(name) or next((p for p in places if os.path.exists(p)), "")


def apply_family(tool: str, want: list[str], run: Run) -> bool:
    """Kiboto's lines in one tool's DOCKER-USER as `want`; True when they were changed. The new
    lines go in at the top first and the old ones out after, so no frame is dropped in between.
    False with nothing done when the chain is not there (no Docker for this address family)."""
    rc, text = run([tool, "-w", "5", "-S", CHAIN])
    if rc != 0:
        return False
    rules = [line for line in text.splitlines() if line.startswith(f"-A {CHAIN} ")]
    ours = [n for n, line in enumerate(rules, start=1) if _ours(line)]
    now = [rules[n - 1] for n in ours]
    if len(now) == len(want) and all(same_rule(a, f"-A {CHAIN} {b}") for a, b in zip(now, want, strict=True)):
        return False
    added = 0
    for line in reversed(want):
        rc, said = run([tool, "-w", "5", "-I", CHAIN, "1", *_words(line)])
        if rc != 0:
            for _ in range(added):  # back as it was: the lines just added are the first ones
                run([tool, "-w", "5", "-D", CHAIN, "1"])
            raise RuntimeError(f"{tool} could not add a line to {CHAIN}: {said.strip()[-200:]}")
        added += 1
    for n in reversed(ours):
        run([tool, "-w", "5", "-D", CHAIN, str(n + added)])
    return True


def sync(also: Iterable[str] = (), run: Run | None = None, net: str = NET, force: bool = False) -> bool | None:
    """Root: Kiboto's lines in DOCKER-USER follow the bridges machines are on now (bridges).
    None where Kiboto doesn't manage this machine's firewall (Companion); else whether a line
    changed. Without `force` nothing is run when nothing is wanted now or at the last look."""
    from backend import runtime

    if not runtime.managed_host():
        return None
    lxc, same = bridges(net, also)
    want = wanted(lxc, same)
    with _LOCK:
        if not force and not want and _last["wanted"] == []:
            return False
        changed = False
        for name, places in TOOLS:
            tool = _tool(name, places)
            if tool:
                changed = apply_family(tool, want, run or _default_run) or changed
        _last["wanted"] = want
    return changed


def watch(sleep: Callable[[float], None] = time.sleep, rounds: int | None = None) -> None:
    """The door's loop: a look at once (a restart of the door), then every WATCH_SECS."""
    from backend.config import logger

    done = 0
    while rounds is None or done < rounds:
        try:
            if sync(force=done == 0):
                logger.info("[Firewall] The forwarding lines for machines' bridges were put back")
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[Firewall] The forwarding lines for machines' bridges could not be set: %s", e)
        done += 1
        sleep(WATCH_SECS)


def keep(also: Iterable[str] = ()) -> None:
    """sync after a machine joined or left a bridge; a failure is said in the log and the machine
    goes on (the watch tries again within a minute)."""
    from backend.config import logger

    try:
        sync(also)
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Firewall] The forwarding lines for machines' bridges could not be set: %s", e)
