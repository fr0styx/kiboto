"""The short address (Kiboto OS only): this machine's name without the number of Kiboto's web port.

kiboto-address.service (packaging/) loads one rule into the machine's own firewall: new connections
to ports 80 and 443 from the home networks and the tailnet go to Kiboto's web port. Nothing listens
on the two ports, so the visitor's own address stays what it is, and an app or program that uses one
of them gets its visitors, always.

Switching it is the host door's (`address.short`, on or off and nothing else): it writes the unit from
its own copy, root's file in the version's folder, or takes it away. The web process only reads: whether
it is on, and whether something else uses one of the ports. It serves nothing at the short address: a
visitor is sent on to the address with the number (web_front.with_number), which always works and is
the only one a browser or another device ever keeps."""

from __future__ import annotations

import os
import time
from typing import Any

from backend import runtime
from backend.config import logger

UNIT = "kiboto-address.service"
UNIT_DIR = "/etc/systemd/system"
SOURCE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))), "packaging", UNIT)
TABLE = "kiboto_address"
PORTS = (80, 443)
PROC_NET = "/proc/net"
ANY = "0.0.0.0"
SEEN_SECS = 2.0
_seen: dict[int, tuple[float, frozenset[str]]] = {}


class NotHere(ValueError):
    """Kiboto Companion: the ports of the machine belong to the system Kiboto runs on."""


def own_port() -> int:
    from backend import settings

    return int(settings.current("port") or 8082)


def _run(cmd: list[str]) -> tuple[int, str]:
    from backend.services.host_basics import run

    return run(cmd)


# --- the switch (root: the host door, or Kiboto itself where it still is root) ----------------------


def _place() -> str:
    return os.path.join(UNIT_DIR, UNIT)


def _wanted() -> str:
    return os.path.join(UNIT_DIR, "kiboto.service.wants", UNIT)


def is_on() -> bool:
    """Whether it is switched on. Two looks at files anyone may read, so it is cheap to ask."""
    return runtime.managed_host() and os.path.exists(_place()) and os.path.lexists(_wanted())


def _text() -> str:
    with open(SOURCE, encoding="utf-8") as f:
        text = f.read()
    if not text.strip():  # an empty unit file is a masked service to systemd
        raise RuntimeError("This version's service file for the short address is empty.")
    return text


def _place_text() -> str:
    try:
        with open(_place(), encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def set_here(on: bool) -> bool:
    """On: the unit from this version's own copy, enabled and started. Off: stopped (which takes the
    rule away), disabled and removed. One that does not start is taken away again."""
    if not runtime.managed_host():
        raise NotHere("The short address is part of Kiboto OS.")
    from backend.services.native_update import put_unit

    if not on:
        _run(["systemctl", "disable", "--now", UNIT])
        _drop()
        return False
    put_unit(_place(), _text())
    for step in (["daemon-reload"], ["enable", UNIT], ["restart", UNIT]):
        code, said = _run(["systemctl", *step])
        if code != 0:
            logger.warning("[ShortAddress] systemctl %s: %s", step[0], said)
            _run(["systemctl", "disable", "--now", UNIT])
            _drop()
            raise RuntimeError("The short address could not be turned on. The address with the number works as before.")
    logger.info("[ShortAddress] on: ports 80 and 443 lead to Kiboto where no app uses them")
    return True


def _drop() -> None:
    _run(["nft", "delete", "table", "ip", TABLE])  # gone already when the unit was stopped
    if os.path.lexists(_place()):
        os.unlink(_place())
    _run(["systemctl", "daemon-reload"])
    _run(["systemctl", "reset-failed", UNIT])


def set_on(on: bool) -> bool:
    """The switch, for the web process: the host door does it (ADR 0006)."""
    from backend import door

    if not runtime.managed_host():
        raise NotHere("The short address is part of Kiboto OS.")
    return bool(door.via("address.short", set_here, on=bool(on)))


def keep_here() -> bool:
    """At the door's start, where the unit is there already: this version's text of it, and the rule
    again when it is gone though it is on (someone's own `nft flush ruleset`). It never turns it on:
    where there is no unit, or it is disabled, nothing starts. True when the rule was loaded."""
    if not runtime.managed_host() or not os.path.exists(_place()):
        return False
    from backend.services.native_update import put_unit

    try:
        want = _text()
        changed = _place_text() != want
        if changed:
            put_unit(_place(), want)
            _run(["systemctl", "daemon-reload"])
        if not is_on() or (not changed and _run(["nft", "list", "table", "ip", TABLE])[0] == 0):
            return False
        code, said = _run(["systemctl", "restart", UNIT])
    except (OSError, RuntimeError) as e:
        logger.warning("[ShortAddress] not checked at start: %s", e)
        return False
    if code != 0:
        logger.warning("[ShortAddress] the rule was not loaded: %s", said)
    return code == 0


# --- what else uses the two ports --------------------------------------------------------------------


def _ipv4(raw: str) -> str:
    """The address of a /proc/net/tcp or tcp6 row as IPv4: ANY for every address (an IPv6 socket on [::]
    takes IPv4 visitors too), "" for one no IPv4 visitor from another machine reaches."""
    if len(raw) == 32:
        if raw == "0" * 32:
            return ANY
        if raw[:24] != "0" * 16 + "FFFF0000":
            return ""
        raw = raw[24:]
    if len(raw) != 8:
        return ""
    ip = ".".join(str(b) for b in reversed(bytes.fromhex(raw)))
    return "" if ip.startswith("127.") else ip


def _listening(port: int) -> frozenset[str]:
    """The IPv4 addresses a program or app listens on with this port."""
    found = set()
    for name in ("tcp", "tcp6"):
        try:
            with open(os.path.join(PROC_NET, name), encoding="ascii", errors="replace") as f:
                next(f, "")
                for line in f:
                    row = line.split(None, 4)
                    if len(row) > 3 and row[3] == "0A" and row[1].endswith(f":{port:04X}"):
                        found.add(_ipv4(row[1].rsplit(":", 1)[0]))
        except (OSError, ValueError):
            logger.debug("[ShortAddress] %s could not be read", name, exc_info=True)
    return frozenset(found - {""})


def _gated(port: int) -> bool:
    """Whether Kiboto's own sign-in gate stands at this port for an app ("Only through Kiboto's
    sign-in"). Its rule stays for a while after the app went (app_access.MISSING_DROP_SECS)."""
    from backend.services import firewall

    try:
        return any(a["web"] == port or port in a["ports"] for a in firewall.sign_in_only_apps()) and bool(
            firewall.state()["enabled"]
        )
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _held_at(port: int) -> frozenset[str]:
    at, found = _seen.get(port, (0.0, frozenset()))
    now = time.monotonic()
    if not at or now - at > SEEN_SECS:
        found = _listening(port) | (frozenset({ANY}) if _gated(port) else frozenset())
        _seen[port] = (now, found)
    return found


def busy(port: int, address: str = "") -> bool:
    """Whether something else than Kiboto answers at this port of `address` (this machine's address the
    visitor asked for; without one, of all its addresses). Files only, looked at again after SEEN_SECS:
    the web port asks it for a new connection."""
    if port == own_port():
        return False
    held = _held_at(port)
    return ANY in held or (bool(address) and address in held)


def _apps() -> dict[int, str]:
    """{port: the app's name} of the running apps that publish 80 or 443. It asks Docker."""
    from backend.services import app_access

    found: dict[int, str] = {}
    for c in app_access.containers():
        if c.get("state") != "running":
            continue
        for port in set(app_access.host_ports(c, "tcp")) & set(PORTS):
            found.setdefault(port, str(c.get("name") or ""))
    return found


def used_by(address: str = "") -> list[dict[str, Any]]:
    """What else uses the two ports: [{"port", "name"}], the name "" where only the port is known (a
    program on the machine, or the sign-in gate of an app that has just gone)."""
    held = [p for p in PORTS if busy(p, address)]  # what listens says so at once; the list of apps is a while old
    apps = _apps() if held else {}
    return [{"port": p, "name": apps.get(p, "")} for p in held]


# --- what people read ------------------------------------------------------------------------------


def works(address: str = "") -> bool:
    """Whether this machine's name or address alone opens Kiboto now: on, loaded, and no app there."""
    if own_port() in PORTS:
        return False  # the usual address has no number already
    return is_on() and not used_by(address) and _run(["systemctl", "is-active", UNIT])[1] == "active"


def number(address: str = "") -> str:
    """What stands behind this machine's name or address where people read it: "" while the short
    address opens Kiboto, else ":8082". Only for people: what another device stores has the number."""
    try:
        if works(address):
            return ""
    except (OSError, RuntimeError, ValueError, KeyError):
        logger.debug("[ShortAddress] not known whether it works", exc_info=True)
    return f":{own_port()}"


def look(address: str = "") -> dict[str, Any] | None:
    """For Settings: whether it is on, whether it opens Kiboto now, what uses it instead, and the
    number that always works. None where there is none (Kiboto Companion)."""
    if not runtime.managed_host() or own_port() in PORTS:
        return None
    on = is_on()
    return {
        "on": on,
        "used_by": used_by(address) if on else [],
        "works": on and works(address),
        "port": own_port(),
    }
