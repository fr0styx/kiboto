"""Files root writes inside a light machine before it starts, for the settings LXC itself can't
carry: its host name, name servers, time zone, and the network
setup of the interfaces chosen in Settings.

Runs as root on a machine that is off. The machine's own disk belongs to the machine, so every step
goes through folder handles that never follow a link (a link inside could lead out to this Kiboto's
files): a link where a file goes is replaced, never written through. What is written belongs to the
machine's root. Only set settings write anything: a machine whose settings were never set keeps its
files as they are.
"""

from __future__ import annotations

import contextlib
import os
import stat
from collections.abc import Iterator
from typing import Any

from backend.config import logger
from backend.services import lxc_options

MARK = "# Made by Kiboto from the light machine's settings: replaced at its next start."
NETWORKD = ("etc", "systemd", "network")
PREFIX = "05-kiboto-"
ZONEINFO = "/usr/share/zoneinfo"
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


@contextlib.contextmanager
def folder(rootfs: str, parts: tuple[str, ...], make: bool = False, owner: int = 0) -> Iterator[int]:
    """A handle on rootfs/<parts>, every step a real folder (never a link); `make`: missing ones are
    made, the machine root's own."""
    fds = [os.open(rootfs, _DIR)]
    try:
        for part in parts:
            try:
                fds.append(os.open(part, _DIR, dir_fd=fds[-1]))
            except FileNotFoundError:
                if not make:
                    raise
                os.mkdir(part, 0o755, dir_fd=fds[-1])
                os.chown(part, owner, owner, dir_fd=fds[-1], follow_symlinks=False)
                fds.append(os.open(part, _DIR, dir_fd=fds[-1]))
        yield fds[-1]
    finally:
        for fd in reversed(fds):
            os.close(fd)


def put(dfd: int, name: str, text: str | bytes, owner: int, mode: int = 0o644) -> None:
    """`name` in the folder `dfd` holds `text`: written beside it, then moved over it (a link there
    is replaced, never followed)."""
    tmp = f".{name}.kiboto"
    with contextlib.suppress(FileNotFoundError):
        os.unlink(tmp, dir_fd=dfd)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=dfd)
    try:
        os.write(fd, text if isinstance(text, bytes) else text.encode())
        os.fchown(fd, owner, owner)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)
    os.rename(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd)


def _is_dir(dfd: int, name: str) -> bool:
    try:
        return stat.S_ISDIR(os.stat(name, dir_fd=dfd, follow_symlinks=False).st_mode)
    except OSError:
        return False


def resolv_text(o: dict[str, Any]) -> str:
    lines = [MARK]
    if o["search_domain"]:
        lines.append(f"search {o['search_domain']}")
    lines += [f"nameserver {ns}" for ns in o["nameservers"]]
    return "\n".join(lines) + "\n"


def networkd_text(n: dict[str, Any]) -> str:
    """systemd-networkd's file for one interface (Debian, Ubuntu, Arch, Fedora images use it)."""
    dhcp = {(True, True): "yes", (True, False): "ipv4", (False, True): "ipv6", (False, False): "no"}
    lines = [MARK, "[Match]", f"Name={n['name']}", "", "[Network]"]
    lines.append(f"DHCP={dhcp[(n['ip4'] == 'dhcp', n['ip6'] == 'dhcp')]}")
    lines.append(f"IPv6AcceptRA={'yes' if n['ip6'] in ('auto', 'dhcp') else 'no'}")
    if n["ip6"] == "off":
        lines.append("LinkLocalAddressing=no")
    for v in (4, 6):
        if n[f"ip{v}"] == "static":
            lines.append(f"Address={n[f'ip{v}_address']}")
            if n[f"gw{v}"]:
                lines.append(f"Gateway={n[f'gw{v}']}")
    return "\n".join(lines) + "\n"


def ifupdown_text(nics: list[dict[str, Any]]) -> str:
    """/etc/network/interfaces for systems without networkd (Alpine)."""
    out = [MARK, "auto lo", "iface lo inet loopback"]
    for n in nics:
        out += ["", f"auto {n['name']}"]
        if n["ip4"] == "static":
            out += [f"iface {n['name']} inet static", f"\taddress {n['ip4_address']}"]
            out += [f"\tgateway {n['gw4']}"] if n["gw4"] else []
        elif n["ip4"] == "dhcp":
            out.append(f"iface {n['name']} inet dhcp")
        else:
            out.append(f"iface {n['name']} inet manual")
        if n["ip6"] == "static":
            out += [f"iface {n['name']} inet6 static", f"\taddress {n['ip6_address']}"]
            out += [f"\tgateway {n['gw6']}"] if n["gw6"] else []
        elif n["ip6"] in ("auto", "dhcp"):
            out.append(f"iface {n['name']} inet6 {'dhcp' if n['ip6'] == 'dhcp' else 'auto'}")
    return "\n".join(out) + "\n"


def _networkd(rootfs: str, nics: list[dict[str, Any]], owner: int) -> None:
    with folder(rootfs, NETWORKD, make=bool(nics), owner=owner) as dfd:
        want = {f"{PREFIX}{n['name']}.network": networkd_text(n) for n in nics}
        for old in os.listdir(dfd):
            if old.startswith(PREFIX) and old not in want:
                os.unlink(old, dir_fd=dfd)
        for name, text in want.items():
            put(dfd, name, text, owner)


def _ifupdown(rootfs: str, nics: list[dict[str, Any]], owner: int) -> None:
    with folder(rootfs, ("etc", "network")) as dfd:
        try:  # the machine's own file: never waited on (a FIFO there), only a plain file's first line read
            fd = os.open("interfaces", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
            with os.fdopen(fd, encoding="utf-8", errors="replace") as f:
                ours = stat.S_ISREG(os.fstat(fd).st_mode) and f.readline(256).rstrip("\n") == MARK
        except OSError:
            ours = False
        if nics:
            put(dfd, "interfaces", ifupdown_text(nics), owner)
        elif ours:  # back to the system's own way: one interface by DHCP, as the image had it
            default = {"name": "eth0", "ip4": "dhcp", "ip6": "auto", "gw4": "", "gw6": ""}
            put(dfd, "interfaces", ifupdown_text([default]).replace(MARK + "\n", ""), owner)


def network(rootfs: str, nics: list[dict[str, Any]], owner: int) -> None:
    """The interfaces' setup inside: systemd-networkd files when the system has networkd, else
    /etc/network/interfaces; nothing chosen removes Kiboto's files again."""
    with folder(rootfs, ("etc",)) as etc:
        has_networkd = _is_dir(etc, "systemd")
        has_ifupdown = _is_dir(etc, "network")
    if has_networkd:
        with contextlib.suppress(FileNotFoundError):  # no networkd folder and nothing to write
            _networkd(rootfs, nics, owner)
    elif has_ifupdown:
        _ifupdown(rootfs, nics, owner)


def timezone(rootfs: str, zone: str, owner: int) -> None:
    """/etc/localtime and /etc/timezone: a link into the machine's own zone files when it has the
    zone, else a copy of this Kiboto's."""
    if zone == "host":
        from backend.services.host_basics import time_zone

        zone = time_zone()
        if not zone:
            return
    here = os.path.join(ZONEINFO, zone)
    if not lxc_options.ZONE.fullmatch(zone) or os.path.realpath(here) != here or not os.path.isfile(here):
        logger.warning("[Light machines] The time zone %s is not known here", zone)
        return
    has_zone = _zone_inside(rootfs, zone)
    with folder(rootfs, ("etc",)) as etc:
        with contextlib.suppress(FileNotFoundError):
            os.unlink("localtime", dir_fd=etc)
        if has_zone:
            os.symlink(here, "localtime", dir_fd=etc)
            os.chown("localtime", owner, owner, dir_fd=etc, follow_symlinks=False)
        else:
            with open(here, "rb") as f:
                put(etc, "localtime", f.read(), owner)
        put(etc, "timezone", zone + "\n", owner)


def _zone_inside(rootfs: str, zone: str) -> bool:
    """Whether the machine has the zone's file itself (looked at without following a link)."""
    *dirs, leaf = ("usr", "share", "zoneinfo", *zone.split("/"))
    try:
        with folder(rootfs, tuple(dirs)) as zdir:
            return stat.S_ISREG(os.stat(leaf, dir_fd=zdir, follow_symlinks=False).st_mode)
    except OSError:
        return False


def write_all(rootfs: str, spec: dict[str, Any], owner: int) -> None:
    """Everything set in Settings that lives in the machine's own files. A step that fails is said
    in the log and the machine still starts."""
    o = lxc_options.options_of(spec)
    steps: list[tuple[str, Any]] = []
    if o["hostname"]:
        steps.append(("host name", lambda: _put_in(rootfs, ("etc",), "hostname", o["hostname"] + "\n", owner)))
    if o["nameservers"] or o["search_domain"]:
        steps.append(("name servers", lambda: _put_in(rootfs, ("etc",), "resolv.conf", resolv_text(o), owner)))
    if o["timezone"]:
        steps.append(("time zone", lambda: timezone(rootfs, o["timezone"], owner)))
    steps.append(("network", lambda: network(rootfs, o["nics"], owner)))
    for what, step in steps:
        try:
            step()
        except OSError as e:
            logger.warning("[Light machines] %s: its %s was not written: %s", spec["name"], what, e)


def _put_in(rootfs: str, parts: tuple[str, ...], name: str, text: str, owner: int) -> None:
    with folder(rootfs, parts) as dfd:
        put(dfd, name, text, owner)
