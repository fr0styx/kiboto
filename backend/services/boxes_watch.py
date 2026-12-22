"""Several Kiboto boxes from one place (ADR 0030), batch M2: what this box shows a household box that
it lets watch it.

Three sealed operations, registered in peer_link.OPS:

  - `manage.caps` (any linked box of the household's own): the version of the overview's shape, the
    `manage.*` operations this box knows, its edition and version, what it can do (features), and what
    this box gave the asking box (watch, manage, paused). A friend's box and a box asking while Manage
    several boxes is off here are refused.
  - `manage.overview` (watch): name, version, uptime, edition, processor and memory now, temperatures,
    pools, drive verdicts (bay, model, verdict, temperature; no serial numbers), apps (name, state,
    update waiting), machines (id, name, kind, state), whether a Kiboto update waits, the last off-site
    backup results, the high-availability part and this box's own browser address.
  - `manage.alerts` (watch): what needs a look (status_summary), each item cut down to the fields
    the console shows; drive items say how many findings were acknowledged here.

Everything is read from what the server already keeps (the stats loop's last readings, the pool
check's cache, the update checks' answers, the saved machine list): no drive is woken and nothing
changes here. No file names, people, keys or addresses but this box's own browser address leave it.
Each household box may ask 30 times a minute ("busy" past that).
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import __version__
from backend.config import logger
from backend.services import fleet, peer_link

MANAGE_V = 1  # the overview's shape: fields are only ever added, never renamed
WATCH_PER_MIN = 30
OWN_SECS = 30.0  # this box's overview is read at most this often (it asks Tailscale for the address)
ITEM_FIELDS = ("id", "level", "kind", "subject", "detail", "detail_key", "open")
TEXT_MAX = 120
LIST_MAX = 64  # apps, machines, drives, pools, items: more are left out (the answer stays small)
# what reading a part may raise: a file or service gone, a reading in another shape, a database busy
READ_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, sqlite3.Error)

_lock = threading.Lock()
_asked: dict[str, list[float]] = {}  # box id -> when it asked in the last minute
_own: dict[str, Any] = {"at": -1e9, "overview": None}


# --- who may ask -------------------------------------------------------------------------------------
def _household_on(rec: dict[str, Any]) -> None:
    """A friend's box gets nothing, whatever its link record holds; nobody while the switch is off."""
    if not peer_link.household(rec):
        raise peer_link.LinkError("not_household", "Only the household's own boxes may ask this.")
    if not peer_link.boxes_enabled():
        raise peer_link.LinkError("off", "Manage several boxes is off on this box.")


def _count(peer: str, now: float | None = None) -> None:
    """At most WATCH_PER_MIN looks a minute per box ("busy" with the wait past that)."""
    now = time.monotonic() if now is None else now
    with _lock:
        recent = [t for t in _asked.get(peer, []) if now - t < 60.0]
        if len(recent) >= WATCH_PER_MIN:
            _asked[peer] = recent
            raise peer_link.LinkError("busy", "Asked too often: wait a minute.", int(60 - (now - recent[0])) + 1)
        recent.append(now)
        _asked[peer] = recent


def _sub(d: dict[str, Any], key: str) -> dict[str, Any]:
    """d[key] when it is a dict, else an empty one (a reading or an answer in another shape)."""
    v = d.get(key)
    return v if isinstance(v, dict) else {}


def _text(value: Any, limit: int = TEXT_MAX) -> str:
    return str(value if value is not None else "")[:limit]


def _number(value: Any) -> float | None:
    try:
        return None if value is None or isinstance(value, bool) else round(float(value), 1)
    except (TypeError, ValueError):
        return None


def _safe(name: str, read: Callable[[], Any], default: Any, missed: list[str]) -> Any:
    """One part of the overview; a part that cannot be read is named in `unread`, not taken as empty."""
    try:
        return read()
    except READ_ERRORS:
        logger.debug("[Boxes] the overview's %s could not be read", name, exc_info=True)
        missed.append(name)
        return default


# --- the parts -----------------------------------------------------------------------------------------
def _stats() -> dict[str, Any]:
    from backend.state import Z_STATE

    stats = getattr(Z_STATE, "cached_stats", None)
    return stats if isinstance(stats, dict) else {}


def _now_readings(stats: dict[str, Any]) -> dict[str, Any]:
    cpu = _sub(stats, "cpu")
    mem = _sub(stats, "mem")
    return {
        "cpu_pct": _number(cpu.get("util")),
        "cpu_temp": _number(cpu.get("temp")),
        "mem_pct": _number(mem.get("pct")),
        "mem_total_gb": _number(mem.get("total_gb")),
    }


def _bays(stats: dict[str, Any]) -> dict[str, tuple[int, bool]]:
    """dev -> (number, M.2) as the chassis page maps them, from the stats loop's last reading."""
    mapped = _sub(stats, "drive_bays")
    out: dict[str, tuple[int, bool]] = {}
    for i, dev in enumerate(mapped.get("bays") or []):
        if dev:
            out[str(dev)] = (i + 1, False)
    for i, dev in enumerate(mapped.get("m2") or []):
        if dev:
            out[str(dev)] = (i + 1, True)
    return out


def _drives(stats: dict[str, Any]) -> list[dict[str, Any]]:
    """Each drive's verdict as Drive Health shows it, with its bay, model and temperature (none while
    it sleeps). Read from the stats loop's last reading and the cached drive list: none is woken."""
    from backend.hardware import disks

    bays = _bays(stats)
    out = []
    for d in (stats.get("disks") or [])[:LIST_MAX]:
        if not isinstance(d, dict) or d.get("usb"):
            continue
        dev = str(d.get("dev") or "")
        bay = bays.get(dev)
        out.append(
            {
                "dev": _text(dev, 32),  # what a managing box names it by (M5)
                "name": _text(d.get("name") or dev, 40),
                "bay": bay[0] if bay else None,
                "m2": bool(bay and bay[1]),
                "model": _text(disks.drive_model(dev), 60),
                "verdict": _text(d.get("health_label"), 60),
                "score": _number(d.get("health_score")),
                "temp": None if d.get("standby") else _number(d.get("temp")),
                "asleep": bool(d.get("standby")),
                "nvme": bool(d.get("is_nvme")),
            }
        )
    return out


def _pools() -> list[dict[str, Any]]:
    from backend.services import pool_alerts

    return [{**p, "name": _text(p.get("name"), 60)} for p in pool_alerts.sizes()[:LIST_MAX]]


def _apps(stats: dict[str, Any]) -> list[dict[str, Any]]:
    """Each app's name and state, and whether a newer version waits (the last update check's answer)."""
    from backend.services import docker_updates
    from backend.services.way_back_names import is_kept_copy

    known = docker_updates.get_cached_update_status().get("containers") or {}
    out = []
    for c in stats.get("docker") or []:
        name = str((c or {}).get("name") or "") if isinstance(c, dict) else ""
        if not name or is_kept_copy(name):
            continue
        found = known.get(name) if isinstance(known, dict) else None
        out.append(
            {
                "name": _text(name, 80),
                "state": _text(c.get("state"), 20),
                "update": bool(isinstance(found, dict) and found.get("has_update")),
            }
        )
    return out[:LIST_MAX]


def _machines() -> list[dict[str, Any]]:
    """The machines as the saved list keeps them (Kiboto writes the state on every start and stop):
    no guest agent, process or disk is asked. Templates are left out."""
    from backend.fsutil import read_json
    from backend.services import vm_store

    saved = read_json(vm_store.VMS_CONFIG_FILE, default=None) or []
    return [
        {
            "id": _text(vm.get("id"), 64),  # what a managing box names it by (M3)
            "name": _text(vm.get("name"), 80),
            "kind": "vm",
            "os": _text(vm.get("os_family"), 20),
            "state": _text(vm.get("state") or "stopped", 20),
        }
        for vm in saved
        if isinstance(vm, dict) and vm.get("id") and not vm.get("template")
    ][:LIST_MAX]


def _backups() -> list[dict[str, Any]]:
    """The off-site backups: id (what a managing box names one by, M5), name and last result."""
    from backend.services import offsite_backup

    return [
        {
            "id": _text(r.get("id"), 41),
            "name": _text(r.get("name") or r.get("id"), 80),
            "last_backup": r.get("last_backup"),
            "last_result": _text(r.get("last_result"), 40),
        }
        for r in offsite_backup.list_repos()[:LIST_MAX]
        if isinstance(r, dict)
    ]


def _kiboto_update() -> dict[str, Any]:
    from backend.services import update_watch

    st = update_watch.state()
    return {"waiting": bool(st.get("available")), "latest": _text(st.get("latest"), 40)}


def _ha_role() -> str:
    from backend.services import ha_link

    return ha_link.role()


def _edition() -> str:
    from backend import runtime

    return runtime.edition()


def _summary() -> dict[str, Any]:
    """What RES-9 pairs already see (name, version, uptime, storage, off-site backups, address)."""
    return fleet.summary()


def overview(now: float | None = None) -> dict[str, Any]:
    """This box's overview, read at most every OWN_SECS (the console's own card asks it too)."""
    now = time.monotonic() if now is None else now
    with _lock:
        if _own["overview"] is not None and now - _own["at"] < OWN_SECS:
            return dict(_own["overview"])
    stats = _stats()
    missed: list[str] = []
    base = _safe("summary", _summary, {}, missed)
    backups = _safe("backups", _backups, [], missed)
    address = _text(base.get("address"), 200)
    out = {
        "manage_v": MANAGE_V,
        "name": _text(peer_link.my_name(), 80),
        "version": __version__,
        "edition": _safe("edition", _edition, "", missed),
        "uptime": _number(base.get("uptime")),
        "now": _safe("now", lambda: _now_readings(stats), {}, missed),
        "storage": [
            {"total": int(s.get("total") or 0), "used": int(s.get("used") or 0)}
            for s in (base.get("storage") or [])[:LIST_MAX]
            if isinstance(s, dict)
        ],
        "pools": _safe("pools", _pools, [], missed),
        "drives": _safe("drives", lambda: _drives(stats), [], missed),
        "apps": _safe("apps", lambda: _apps(stats), [], missed),
        "machines": _safe("machines", _machines, [], missed),
        "kiboto_update": _safe("kiboto_update", _kiboto_update, {"waiting": False, "latest": ""}, missed),
        "backups": backups,
        "ha_role": _safe("ha_role", _ha_role, "", missed),
        "addresses": [address] if address.startswith(("https://", "http://")) else [],
        "unread": missed,
        "at": time.time(),
    }
    with _lock:
        _own.update(at=now, overview=out)
    return dict(out)


def _item(item: dict[str, Any], acked: dict[str, int]) -> dict[str, Any]:
    """One "needs a look" item with only the fields a console shows: a damaged-files item's list of
    file names, a hot drive's details and anything else an item may carry stay here."""
    out: dict[str, Any] = {k: _text(item.get(k)) for k in ITEM_FIELDS if item.get(k) not in (None, "")}
    params = item.get("detail_params")
    if isinstance(params, dict):
        kept = {
            str(k)[:40]: v
            for k, v in list(params.items())[:8]
            if isinstance(v, (int, float, str)) and not isinstance(v, bool)
        }
        out["detail_params"] = {k: (v[:TEXT_MAX] if isinstance(v, str) else v) for k, v in kept.items()}
    dev = str(item.get("id") or "")
    if dev.startswith("drive:"):
        out["acked"] = acked.get(dev[6:], 0)
    return out


def _acked() -> dict[str, int]:
    """dev -> how many of its findings were acknowledged here (Drive Health's "I know about this
    one"); serial numbers are looked up here and never leave."""
    from backend import drive_acks
    from backend.hardware import disks

    out = {}
    for dev, serial in disks.drive_serials_by_dev().items():
        n = len(drive_acks.acks_for(serial))
        if n:
            out[dev] = n
    return out


def alerts() -> dict[str, Any]:
    """What needs a look here, as the Overview lists it, cut down for another box."""
    from backend.services import status_summary

    found = status_summary.summary()
    missed: list[str] = []
    acked = _safe("acks", _acked, {}, missed)
    items = [_item(i, acked) for i in (found.get("items") or [])[:LIST_MAX] if isinstance(i, dict)]
    return {
        "ok": bool(found.get("ok")) and not missed,
        "items": items,
        "unchecked": [_text(u, 40) for u in (found.get("unchecked") or [])][:LIST_MAX] + missed,
        "at": time.time(),
    }


def _features() -> dict[str, bool]:
    edition = _edition()
    return {
        "vms": os.path.exists("/dev/kvm") or bool(_machines()),
        "lxc": False,
        "os_updates": edition == "os",
        "power": edition == "os",
        "wol": _wake() is not None,
    }


def _wake() -> dict[str, str] | None:
    from backend.services import boxes_wake

    return boxes_wake.my_wake()


# --- the operations ------------------------------------------------------------------------------------
def _op_caps(peer: str, _args: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    _household_on(rec)
    _count(peer)
    held = peer_link.box_grants(rec)
    out = {
        "manage_v": MANAGE_V,
        "ops": sorted(op for op in peer_link.OPS if op.startswith("manage.")),
        "name": _text(peer_link.my_name(), 80),
        "edition": _edition(),
        "kiboto_version": __version__,
        "features": _features(),
        "given": {"watch": held["watch"], "manage": held["manage"], "paused": held["paused"]},
    }
    if held["manage"]:  # how to wake this box: only for a box that may manage it (M5)
        wake = _safe("wake", _wake, None, [])
        if wake:
            out["wake"] = wake
    return out


def _op_overview(peer: str, _args: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    _household_on(rec)
    _count(peer)
    return overview()


def _op_alerts(peer: str, _args: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    _household_on(rec)
    _count(peer)
    return alerts()


# what a household box may ask here (peer_link.OPS); `watch` holds only as peer_link.box_grants says
LINK_OPS: dict[str, tuple[Callable[[str, dict[str, Any], dict[str, Any]], Any], str]] = {
    "manage.caps": (_op_caps, "known"),
    "manage.overview": (_op_overview, "watch"),
    "manage.alerts": (_op_alerts, "watch"),
}
peer_link.OPS.update(LINK_OPS)
