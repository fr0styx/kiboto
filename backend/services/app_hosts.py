"""Apps by their names, on a machine Kiboto runs on without a container.

Inside a container Kiboto shares a Docker network with the apps it talks to (its model servers, the
office suite, Frigate), and Docker answers for their names. As a service of the machine there is
nobody to answer: "kiboto-ai" means nothing to the machine. The machine can reach every container
by its address, though, so on a managed host Kiboto keeps the names and addresses of the running
containers in a marked block of /etc/hosts and brings it up to date as containers come and go.
A container on the host's own network is the machine itself (127.0.0.1)."""

import ipaddress
import os
import re
import socket
import time
from typing import Any

from backend import runtime
from backend.config import logger
from backend.fsutil import atomic_write_text
from backend.services import docker_client

HOSTS = "/etc/hosts"
BEGIN = "# BEGIN KIBOTO APPS (written by Kiboto; changed by hand it is written again)"
END = "# END KIBOTO APPS"
EVERY_SECS = 15.0
# a plain host label: never a dotted name (OS9-APPSVM-6). The hosts file wins over DNS, and a
# container called 0.debian.pool.ntp.org or deb.debian.org would take that name over for the machine
_NAME = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9_-]{0,61}[a-zA-Z0-9])?$")
_NEVER = frozenset({"localhost", "localhost6", "ip6-localhost", "ip6-loopback", "ip6-allnodes", "ip6-allrouters"})


def taken(text: str) -> set[str]:
    """Names the machine knows already, which no container may take over: the machine's own name and
    every name in the hosts file outside Kiboto's block."""
    lines = text.splitlines()
    if BEGIN in lines and END in lines and lines.index(BEGIN) < lines.index(END):
        lines = lines[: lines.index(BEGIN)] + lines[lines.index(END) + 1 :]
    own = socket.gethostname().lower()
    found = {own, own.split(".")[0], *_NEVER}
    for line in lines:
        found.update(w.lower() for w in line.split("#", 1)[0].split()[1:])
    return found


def _address(raw: object) -> str:
    """A container's address as the hosts file may hold it: one plain IPv4 or IPv6 address, never
    anything else Docker's answer might carry (a second word or line would be a second entry)."""
    try:
        ip = ipaddress.ip_address(str(raw))
    except ValueError:
        return ""
    return "" if getattr(ip, "scope_id", None) else str(ip)  # fe80::1%<anything>: a zone may hold spaces


def addresses(containers: list[dict[str, Any]], known: set[str] | frozenset[str] = _NEVER) -> dict[str, str]:
    """{name: address} for running containers, from Docker's own list; never a name in `known`,
    never a dotted name and never a value that is not an address."""
    found: dict[str, str] = {}
    for c in containers:
        if str(c.get("State") or "").lower() != "running":
            continue
        nets = ((c.get("NetworkSettings") or {}).get("Networks") or {}) if isinstance(c, dict) else {}
        ip = "127.0.0.1" if "host" in nets else ""
        for _net, cfg in sorted(nets.items()):
            if not ip and isinstance(cfg, dict) and cfg.get("IPAddress"):
                ip = _address(cfg["IPAddress"])
        for raw in c.get("Names") or []:
            name = str(raw).lstrip("/")
            if ip and _NAME.fullmatch(name) and name.lower() not in known:
                found[name] = ip
    return found


def names(hosts: str = "") -> set[str]:
    """The container names in Kiboto's block of the hosts file (the running containers)."""
    try:
        with open(hosts or HOSTS, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return set()
    if BEGIN not in lines or END not in lines:
        return set()
    found: set[str] = set()
    for line in lines[lines.index(BEGIN) + 1 : lines.index(END)]:
        found.update(line.split()[1:])
    return found


def with_block(text: str, names: dict[str, str]) -> str:
    """The hosts file with Kiboto's block replaced (or added at the end); every other line as it was."""
    lines = text.splitlines()
    if BEGIN in lines and END in lines and lines.index(BEGIN) < lines.index(END):
        lines = lines[: lines.index(BEGIN)] + lines[lines.index(END) + 1 :]
    while lines and not lines[-1].strip():
        lines.pop()
    if names:
        lines += ["", BEGIN, *[f"{ip}\t{name}" for name, ip in sorted(names.items())], END]
    return "\n".join(lines) + "\n"


def sync(hosts: str = HOSTS) -> bool:
    """Brings the block up to date. True when the file was written. Only on a managed host: the
    hosts file of any other machine is not Kiboto's to write. The host door writes it where it runs
    (ADR 0006), reading the containers from Docker itself."""
    if not runtime.managed_host():
        return False
    if hosts == HOSTS:
        from backend import door

        try:
            return bool(door.via("hosts.apps", _sync_here))
        except (RuntimeError, ValueError) as e:
            logger.warning("[Apps] The door did not write the apps' names: %s", e)
            return False
    return _sync_here(hosts)


def _sync_here(hosts: str = HOSTS) -> bool:
    try:
        status, containers = docker_client.request("GET", "/containers/json", timeout=5.0)
    except docker_client.DockerUnavailable:
        return False  # Docker is down: the names that were known stay
    if status != 200 or not isinstance(containers, list):
        return False
    try:
        with open(hosts, encoding="utf-8") as f:
            have = f.read()
    except OSError:
        have = ""
    want = with_block(have, addresses(containers, taken(have)))
    if want == have:
        return False
    try:
        atomic_write_text(hosts, want, mode=0o644)
        os.chmod(hosts, 0o644)
    except OSError as e:
        logger.warning("[Apps] The apps' names could not be written to %s: %s", hosts, e)
        return False
    return True


def keep_in_step(rounds: int | None = None) -> None:
    """Background loop on a managed host: the names follow the containers. `rounds` ends it (tests)."""
    while rounds is None or rounds > 0:
        try:
            sync()
        except (OSError, ValueError, RuntimeError):
            logger.warning("[Apps] The apps' names were not brought up to date", exc_info=True)
        time.sleep(EVERY_SECS)
        rounds = None if rounds is None else rounds - 1
