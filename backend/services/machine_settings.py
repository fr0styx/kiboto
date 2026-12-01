"""The machine's own settings in the settings copy, offered back after a restore (A2).

A fixed address, VLANs, a bond, the bridge for virtual machines, the time servers, the ZFS memory
limit and the power profile live on the system disk, not in Kiboto's data folder: a new system disk
lost them, and a settings copy did not hold them. Kiboto OS now writes them down in the data folder
(machine_settings.json), so every settings copy and backup carries them. When that record comes
back on another machine (a restore after a new system disk), it is not applied by itself: the page
offers it, and one click puts it back. The network files go back as one trial with the usual way
back, so a fixed address that does not fit this network is undone by itself.
"""

import contextlib
import os
import time
from typing import Any

from backend import runtime
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json

MACHINE_ID = "/etc/machine-id"
KINDS = ("ntp", "arc_max", "power_profile", "network")  # the network last: its trial is what the page shows


def _record_file() -> str:
    return os.path.join(DATA_DIR, "machine_settings.json")


def _offer_file() -> str:
    return os.path.join(DATA_DIR, "machine_settings_offer.json")


def machine_id(path: str = MACHINE_ID) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()[:64]
    except OSError:
        return ""


def gather() -> dict[str, Any]:
    """What this machine has now (read as Kiboto's user: nothing here needs root)."""
    from backend.hardware.net import managed
    from backend.hardware.pal import zfs_arc
    from backend.services import host_ntp, host_power_profile

    out: dict[str, Any] = {"machine": machine_id(), "at": time.time(), "network": managed.own_files()}
    try:
        out["ntp"] = list(host_ntp.read_custom_servers())
    except (OSError, ValueError):
        out["ntp"] = []
    out["arc_max"] = zfs_arc._read_configured_max()
    try:
        prof = host_power_profile.status_here()
        out["power_profile"] = prof.get("profile", "") if prof.get("editable") else ""
    except (OSError, ValueError):
        out["power_profile"] = ""
    return out


def check_restored() -> bool:
    """A record from another machine (a restore brought it) becomes the offer, before this machine's
    own record takes its place. True when it did."""
    found = read_json(_record_file(), None) if os.path.exists(_record_file()) else None
    if not isinstance(found, dict):
        return False
    here = machine_id()
    if not found.get("machine") or not here or found["machine"] == here:
        return False
    os.replace(_record_file(), _offer_file())
    logger.info("[Machine settings] The settings copy came from another machine: offered on the page")
    from backend.state import add_event, event_text

    add_event(
        "info",
        "Settings of the machine from the backup",
        "The restored settings copy holds the network, time and power settings of the machine it came from. "
        "Settings, System offers to put them back.",
        event_text("machine_settings_offered"),
    )
    return True


def record() -> dict[str, Any] | None:
    """Writes this machine's settings down (Kiboto OS only), for the next settings copy."""
    if not runtime.managed_host():
        return None
    check_restored()
    now = gather()
    atomic_write_json(_record_file(), now)
    return now


def offer() -> dict[str, Any] | None:
    """What a restored record would change here, item by item; None when nothing."""
    if not runtime.managed_host() or not os.path.exists(_offer_file()):
        return None
    from backend.hardware.net import managed

    old = read_json(_offer_file(), None)
    if not isinstance(old, dict):
        return None
    now = gather()
    items: list[dict[str, Any]] = []
    files = {n: t for n, t in (old.get("network") or {}).items() if isinstance(n, str) and isinstance(t, str)}
    changed = {n: t for n, t in files.items() if now["network"].get(n) != t}
    if changed:
        made = managed.links_of(files)
        missing = sorted(
            {
                managed.port_of(n)
                for n in changed
                if n.endswith(".network")
                and managed.port_of(n) not in made
                and not managed.is_a_port(managed.port_of(n))
            }
        )
        fits = {n: t for n, t in changed.items() if managed.port_of(n) not in missing}
    if changed and fits:  # ports this machine lacks are named beside what can go back, never alone
        items.append(
            {
                "kind": "network",
                "files": sorted(fits),
                "ports": sorted({managed.port_of(n) for n in fits}),
                "missing": missing,
            }
        )
    for kind in ("ntp", "arc_max", "power_profile"):
        value = old.get(kind)
        if value not in (None, "", []) and value != now.get(kind):
            items.append({"kind": kind, "value": value, "now": now.get(kind)})
    if not items:
        dismiss()  # everything is as the copy had it (kept, or chosen by hand): nothing left to offer
        return None
    return {"from": old.get("at"), "items": items}


def apply(kinds: list[str]) -> dict[str, Any]:
    """Puts the chosen items of the offer back. The network last, as a trial the page shows."""
    from backend import door
    from backend.hardware.net import managed
    from backend.hardware.pal import zfs_arc
    from backend.services import host_ntp, host_power_profile

    found = offer()
    if not found:
        raise ValueError("There are no settings from another machine to put back.")
    old = read_json(_offer_file(), {}) or {}
    by_kind = {i["kind"]: i for i in found["items"]}
    done: list[str] = []
    trial = None
    for kind in [k for k in KINDS if k in kinds and k in by_kind]:
        if kind == "ntp":
            host_ntp.set_servers(list(old["ntp"]))
        elif kind == "arc_max":
            zfs_arc.set_arc_max(int(old["arc_max"]))
        elif kind == "power_profile":
            host_power_profile.set_profile(str(old["power_profile"]))
        elif kind == "network" and by_kind["network"]["files"]:
            files = {n: old["network"][n] for n in by_kind["network"]["files"]}
            trial = door.via("network.try_files", managed.start_files_trial, files=files)
        done.append(kind)
    # the offer stays until this machine has what it says: a network trial gone back is offered again
    return {"applied": done, "trial": trial}


def dismiss() -> None:
    """The offer is not wanted (or was taken)."""
    with contextlib.suppress(FileNotFoundError):
        os.remove(_offer_file())
