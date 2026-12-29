"""The network back to automatic, for Help and repair (services/help_guard.py): what somebody set by hand goes, and
the router gives the address.

One trial like every other change of managed.py, with the machine's own way back: when nothing keeps it, the
settings from before come back by themselves. It takes away Kiboto's own 05-kiboto-*.network and .netdev files and
writes an "address from the router" file for each port with a cable; no other file. A port's name (.link) stays as
it is. No operation of the root service leads here: it starts at the machine only, with a password.

Reading (`plan`) needs nothing of Kiboto's settings: it has to work when those cannot be read."""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
from collections.abc import Callable
from typing import Any

DIR = "/etc/systemd/network"
OTHERS = (DIR, "/run/systemd/network")  # netplan writes its files into the second
SYS_NET = "/sys/class/net"
LEASES = "/run/systemd/netif/leases"
KEPT = "/var/lib/kiboto-door/network-before.json"  # the files as they were, for root
MOST = 65536
_PORT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}")  # as managed.py takes them; no file is made for another
WAIT_SECS = 90  # for a router that answers
TRIAL_SECS = 120  # the machine's own way back, should this program be gone by then


def _text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(MOST)
    except OSError:
        return ""


def ours() -> dict[str, str]:
    """Kiboto's own files for networkd here, by name."""
    try:
        names = sorted(os.listdir(DIR))
    except FileNotFoundError:
        return {}
    return {
        n: _text(os.path.join(DIR, n))
        for n in names
        if n.startswith("05-kiboto-") and n.endswith((".network", ".netdev"))
    }


def _set_elsewhere() -> bool:
    """Whether a file of someone else's gives an address by hand; the one Kiboto writes for a port comes first."""
    for folder in OTHERS:
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            if name.endswith(".network") and not name.startswith("05-kiboto-"):
                if re.search(r"^Address=", _text(os.path.join(folder, name)), re.M):
                    return True
    return False


def connected() -> list[str]:
    """The machine's own wired ports with a cable in and something at its other end."""
    out = []
    for port in filter(_PORT.fullmatch, sorted(os.listdir(SYS_NET)) if os.path.isdir(SYS_NET) else []):
        base = os.path.join(SYS_NET, port)
        wireless = os.path.isdir(f"{base}/wireless") or os.path.exists(f"{base}/phy80211")
        if os.path.exists(f"{base}/device") and not wireless and _text(f"{base}/carrier").strip() == "1":
            out.append(port)
    return out


def _found(files: dict[str, str]) -> dict[str, Any]:
    """How many of each kind are set, and the first fixed address: what the page says will go."""
    text = "\n".join(files.values())
    kinds = re.findall(r"^Kind=(\S+)", text, re.M)
    addresses = [a.split("/")[0] for a in re.findall(r"^Address=(\S+)", text, re.M)]
    v4 = [a for a in addresses if ":" not in a]
    return {
        "address": v4[0] if v4 else "",
        "addresses": len(v4),
        "bonds": kinds.count("bond"),
        "vlans": kinds.count("vlan"),
        "bridges": kinds.count("bridge"),
        "routes": len(re.findall(r"^Destination=", text, re.M)),
        "dns": len(re.findall(r"^DNS=", text, re.M)),
        "sizes": len(re.findall(r"^MTUBytes=", text, re.M)),
        "v6": len(re.findall(r"^IPv6AcceptRA=no$", text, re.M)),
    }


def by_hand() -> bool:
    """Something is set here that the network can do without."""
    return any(_found(ours()).values()) or _set_elsewhere()


def plan(runs: bool, tried: bool, before: dict[str, str | None] | None = None) -> dict[str, Any]:
    """What would go, or in `why` the reason not to begin: "other" (another program runs the network), "trial" (a
    change is being tried), "automatic", "no_cable". `runs`: networkd runs it; `tried`: a trial is running. `before`:
    the files from before one that was cut off, by path; they come back first (begin)."""
    if not runs:
        return {"why": "other"}
    if tried:
        return {"why": "trial"}
    back = {os.path.basename(path): text for path, text in (before or {}).items()}
    found = _found({name: text for name, text in {**ours(), **back}.items() if text})
    if back and not any(found.values()):
        found = _found(ours())  # what is being taken back was the fixed address
    if not any(found.values()):
        if not _set_elsewhere():
            return {"why": "automatic"}
        found["addresses"] = 1  # its file stays: the one written for the port is read before it
    return {"why": "" if connected() else "no_cable", **found}


def leased(address: str) -> bool:
    """Whether a router gave the machine this address, not a file."""
    names = os.listdir(LEASES) if os.path.isdir(LEASES) else []
    return bool(address) and any(f"ADDRESS={address}" in _text(os.path.join(LEASES, n)).split("\n") for n in names)


def begin(managed: Any) -> str:
    """Begins the trial, now; its key. Raises when there is nothing to do or it could not begin, with everything as
    it was: managed.Busy when another change is being tried."""
    managed.settle()  # one that was cut off: what it had put away counts as set by hand too
    files, ports = ours(), connected()
    if not ports:
        raise RuntimeError("No port has a cable in.")
    new: dict[str, str | None] = {os.path.join(managed.DIR, name): None for name in files}
    for port in ports:
        new[managed.file_for(port)] = managed.network_file({"iface": port, "mode": "dhcp", "dns": []})

    def at_once(_secs: float, change: Callable[[], None]) -> None:
        """The way back is there. What was kept of an earlier change goes only now."""
        kept = False
        try:
            if files:
                managed.atomic_write_text(KEPT, json.dumps({"at": round(time.time()), "files": files}), mode=0o600)
                kept = True
            change()
        except (OSError, ValueError):
            managed.go_back(None)  # where it got halfway
            if kept:
                forget()
            raise

    return str(managed._begin(new, ports, TRIAL_SECS, "", None, at_once, pins=False)["canary_id"])


def forget() -> None:
    """The settings are back in place, so root's copy of them goes. After a change that was kept it stays: it is the
    only record of a bond, a VLAN or a bridge somebody wants to make again. The next change takes its place."""
    with contextlib.suppress(OSError):
        os.unlink(KEPT)
