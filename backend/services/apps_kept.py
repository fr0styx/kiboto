"""What apps of before a reset still keep: volumes and folders no list shows any more ("Kept by apps you
had", System disk page). An app installed again under its old name takes them again; until then they are
listed here and left out of the clean-up of unused volumes."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, read_small_file

FILE = os.path.join(DATA_DIR, "kept_apps.json")
_VOLUME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}")


def _inspects() -> list[dict[str, Any]]:
    from backend.docker_client import docker_request

    status, rows = docker_request("GET", "/containers/json?all=1", timeout=20)
    if status != 200 or not isinstance(rows, list):
        raise RuntimeError("Docker did not list its containers.")
    found = []
    for r in rows:
        status, info = docker_request("GET", f"/containers/{r.get('Id')}/json", timeout=20)
        if status == 200 and isinstance(info, dict):
            found.append(info)
        elif status != 404:  # gone meanwhile is fine; not knowing what one uses is not
            raise RuntimeError("Docker did not say what a container uses.")
    return found


def _holds(info: dict[str, Any], roots: list[str]) -> tuple[set[str], set[str]]:
    """The volumes a container uses, and the folders right inside an apps' folder it mounts from."""
    volumes, folders = set(), set()
    for m in info.get("Mounts") or []:
        if m.get("Type") == "volume" and _VOLUME.fullmatch(str(m.get("Name") or "")):
            volumes.add(str(m["Name"]))
        elif m.get("Type") == "bind" and m.get("Source"):
            real = os.path.realpath(str(m["Source"]))
            for root in roots:
                if real.startswith(root + os.sep):
                    folders.add(os.path.join(root, real[len(root) + 1 :].split(os.sep)[0]))
    return volumes, folders


def of_now(roots: list[str], only: set[str] | None = None) -> list[dict[str, Any]]:
    """[{name, volumes, folders}] of the apps there are now; Kiboto's own containers left out. The parts of
    one app (a Compose project) are one row. `only`: just the containers with these ids."""
    from backend.hardware.docker_stats import is_kiboto_own

    apps: dict[str, tuple[set[str], set[str]]] = {}
    for info in _inspects():
        name = str(info.get("Name") or "").lstrip("/")
        if is_kiboto_own(str(info.get("Id")), name) or (only is not None and str(info.get("Id")) not in only):
            continue
        labels = (info.get("Config") or {}).get("Labels") or {}
        volumes, folders = _holds(info, roots)
        have = apps.setdefault(str(labels.get("com.docker.compose.project") or name), (set(), set()))
        have[0].update(volumes)
        have[1].update(folders)
    return [{"name": n, "volumes": sorted(v), "folders": sorted(f)} for n, (v, f) in sorted(apps.items()) if v or f]


class Unreadable(RuntimeError):
    """The list is there and can't be read."""


def _noted(file: str = "") -> list[dict[str, Any]]:
    """The list. Raises when it is there and can't be read: then nobody knows what to leave alone, so no
    volume is cleaned up and the list is not written again."""
    try:
        os.lstat(file or FILE)
    except FileNotFoundError:
        return []
    except OSError as e:
        raise Unreadable("The list of what apps kept can't be read.") from e
    raw = read_small_file(file or FILE)
    if raw is None:
        raise Unreadable("The list of what apps kept can't be read.")
    try:
        rows = json.loads(raw)["apps"]
    except (ValueError, KeyError, TypeError) as e:
        raise Unreadable("The list of what apps kept can't be read.") from e
    if not isinstance(rows, list):
        raise Unreadable("The list of what apps kept can't be read.")
    for row in rows:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("name"), str)
            or not row["name"]
            or not isinstance(row.get("volumes"), list)
            or not isinstance(row.get("folders"), list)
            or not all(isinstance(v, str) and _VOLUME.fullmatch(v) for v in row["volumes"])
            or not all(
                isinstance(p, str)
                and os.path.isabs(p)
                and "\x00" not in p
                and os.path.normpath(p) == p
                and ".." not in p.split("/")
                for p in row["folders"]
            )
        ):
            raise Unreadable("The list of what apps kept can't be read.")
    return rows


def add(rows: list[dict[str, Any]], file: str) -> None:
    """Root, after a reset: the apps of before join the list; one that is on it already is brought up to date."""
    if not rows:
        return
    have = {r["name"]: r for r in _noted(file)}
    for r in rows:
        old = have.get(r["name"], {"volumes": [], "folders": []})
        have[r["name"]] = {
            "name": r["name"],
            "volumes": sorted({*old["volumes"], *r["volumes"]}),
            "folders": sorted({*old["folders"], *r["folders"]}),
        }
    atomic_write_json(file, {"apps": list(have.values())})


def volumes() -> set[str]:
    """Every volume an app of before keeps; the clean-up leaves them alone."""
    return {v for r in _noted() for v in r["volumes"]}


def _free(roots: list[str]) -> list[dict[str, Any]]:
    """What is still there and no app of today uses."""
    from backend.docker_client import docker_request

    noted = _noted()
    if not noted:
        return []
    used_v: set[str] = set()
    used_f: set[str] = set()
    for info in _inspects():
        v, f = _holds(info, roots)
        used_v |= v
        used_f |= f
    status, res = docker_request("GET", "/volumes", timeout=20)
    if status != 200 or not isinstance(res, dict):
        raise RuntimeError("Docker did not list its volumes.")
    there = {str(v.get("Name")) for v in res.get("Volumes") or []}
    out = []
    for r in noted:
        v = [x for x in r["volumes"] if x in there and x not in used_v]
        f = [x for x in r["folders"] if x not in used_f and os.path.dirname(x) in roots and os.path.isdir(x)]
        if v or f:
            out.append({"name": r["name"], "volumes": v, "folders": f})
    return out


def page() -> list[dict[str, Any]]:
    """[{name, bytes, more, pools}]: what is on the system disk with its size; what is on a pool is named
    without one (`more`), so no drive is woken to add it up."""
    from backend.hardware.pal import system_disk
    from backend.services import app_folder_remove

    rows = _free(app_folder_remove.apps_roots())
    sizes = _volume_sizes() if any(r["volumes"] for r in rows) else {}
    out = []
    for r in rows:
        here = [f for f in r["folders"] if system_disk.on_it(f)]
        total = sum(system_disk.allocated(f) for f in here) + sum(max(0, sizes.get(v, 0)) for v in r["volumes"])
        out.append({"name": r["name"], "bytes": total, "more": len(here) < len(r["folders"])})
    return out


def _volume_sizes() -> dict[str, int]:
    from backend.docker_client import docker_request

    status, res = docker_request("GET", "/system/df?type=volume", timeout=60)
    rows = res.get("Volumes") if status == 200 and isinstance(res, dict) else None
    return {str(v.get("Name")): int((v.get("UsageData") or {}).get("Size") or 0) for v in rows or []}
