"""Where apps installed from now on keep their data, and the shared folders an install offers them
(App Center → Settings → Where app data lives, appcv-g).

- The place: an administrator picks a pool, and apps installed from then on keep their data in its
  `appdata` folder. Until one is picked, Kiboto's own place holds (app_catalog.default_storage_root),
  as before. Apps already installed stay where they are: nothing is copied, moved or rewritten in
  their folders or Compose files. Every pool picked is written down (`used`), so the apps put there
  stay apps' folders for their backups, their removal and the root service (apps_place.roots).
- Only pools the installer may use are offered: a pool the storage lists with a mount folder, not
  opened read-only, not locked, not the system disk or the boot flash, and not Kiboto's own data. A
  pick is refused with a plain reason when its pool is not here now or the folder can't be written.
  A picked pool that is away later makes installs use Kiboto's own place again until it is back.
- The shared folders offered at install: Media (read only) and Downloads (read and write) until an
  administrator changes the list. An install of an app of Kiboto's own catalog lists those that exist,
  each ticked, and the person unticks any; only a name on the list is given, mounted at
  /shares/<name> with the list's mode. Apps already installed keep what they have.

Both changes are for administrators only and go into the security log. The install dialog still
shows the place and lets the person change it per app, as before."""

from __future__ import annotations

import os
import re
from typing import Any

from backend.config import logger
from backend.fsutil import atomic_write_json, child_path, json_locked
from backend.services import apps_place

DEFAULT_OFFERED: tuple[dict[str, Any], ...] = (
    {"name": "Media", "read_only": True},
    {"name": "Downloads", "read_only": False},
)
MAX_OFFERED = 12
INSIDE = "/shares"  # where an offered folder is seen inside the app: /shares/<name>
EVENT_PLACE = "apps.new_place.changed"
EVENT_OFFERED = "apps.offered.changed"
_NAME = re.compile(r"^[^/\\\x00-\x1f]{1,64}$")
_NOT_A_PLACE = ("os_boot", "boot", "flash")


def _file() -> str:
    return apps_place.new_file()  # read at call time: tests point DATA_DIR elsewhere


def kibotos_place() -> str:
    from backend.services.app_catalog import default_storage_root

    try:
        return default_storage_root()
    except (OSError, ValueError, RuntimeError):
        return ""


def _pool_here(top: str) -> bool:
    """The pool's folder is mounted here now (on a machine set up for Kiboto, a pool that is away
    leaves an empty folder that is no mount); elsewhere a folder that is there is enough."""
    from backend.hardware.pal import system_disk

    return os.path.isdir(top) and (os.path.ismount(top) or not system_disk.applies())


def picked_folder() -> str:
    """The folder an administrator picked for new apps ("" while Kiboto's own place holds)."""
    folder = apps_place.new_record().get("folder")
    return folder if isinstance(folder, str) and folder in apps_place.picked() else ""


def for_new_apps() -> str:
    """Where an app installed now keeps its data unless the install says otherwise: the pool picked,
    while it is here; else Kiboto's own place."""
    folder = picked_folder()
    if folder and _pool_here(os.path.dirname(folder)):
        return folder
    return kibotos_place()


def app_places(own: str | None = None) -> list[str]:
    """Every place apps were ever put: Kiboto's own place first (`own` when the caller knows it),
    then each pool picked for new apps, whether picked now or before. What finds existing apps
    (their backups, the start after a restore, a whole-box restore, a removal without Docker) looks
    in all of them, so an app on a picked pool is found as one in Kiboto's own place is. The web
    process's list; the root service keeps its own rule (apps_place.picked: mounted pools only)."""
    out: list[str] = []
    for place in (kibotos_place() if own is None else own, *apps_place.picked()):
        if place and place not in out:
            out.append(place)
    return out


def _within(path: str, place: str) -> bool:
    p, top = os.path.normpath(path or ""), os.path.normpath(place)
    return p == top or p.startswith(top.rstrip("/") + "/")


def away_reason(folder: str) -> str:
    """Why an app's folder can't be used now: it is on a pool picked for apps that is not here (a
    restore would otherwise write onto the empty folder the pool is mounted on). "" when it is here,
    or the folder is not on a picked pool."""
    for place in apps_place.picked():
        top = os.path.dirname(place)
        if _within(folder, place) and not _pool_here(top):
            name = _pool_name(place) or os.path.basename(top)
            return f"The pool {name} that holds {folder} is not here now. Connect it, then try again."
    return ""


def folder_of(name: str, own: str | None = None) -> str:
    """The folder an app called `name` has in the places apps were put: the first that is there,
    else the one Kiboto makes now (for a removal or a sign-in setup when Docker does not answer)."""
    places = app_places(own)
    if not places:
        raise ValueError("No app storage folder is available.")
    for place in places:
        # Check each candidate before even asking the filesystem about it.
        folder = child_path(place, name)
        if os.path.islink(folder):
            raise ValueError("An app folder cannot be a symbolic link.")
        if os.path.isdir(folder):
            return folder
    return child_path(places[0], name)


def _eligible(pool: Any) -> str:
    """The pool's `appdata` when new apps may keep their data there, else ""."""
    from backend.fsutil import is_protected
    from backend.hardware.pal import system_disk

    top = str(getattr(pool, "mountpoint", "") or "").rstrip("/")
    if not top.startswith("/") or top.startswith("/boot") or getattr(pool, "read_only", False):
        return ""
    if getattr(pool, "locked", False) or str(getattr(pool, "pool_type", "")) in _NOT_A_PLACE:
        return ""
    if str(getattr(pool, "fs_type", "")) == "overlay" or system_disk.on_it(top):
        return ""
    folder = os.path.join(top, apps_place.FOLDER)
    return "" if is_protected(top) or is_protected(folder) else folder


def choices() -> list[dict[str, Any]]:
    """The pools new apps may keep their data on: {id, name, folder, free_bytes}, as the storage
    lists them (nothing on a drive is read here)."""
    from backend.hardware.pal_storage import get_storage_platform

    out, seen = [], set()
    for pool in get_storage_platform().list_pools():
        folder = _eligible(pool)
        if folder and folder not in seen:
            seen.add(folder)
            free = int(getattr(pool, "free_bytes", 0) or 0)
            out.append({"id": str(pool.id), "name": str(pool.name), "folder": folder, "free_bytes": free})
    return out


def _writable(folder: str) -> bool:
    """Kiboto can make apps' folders there: the folder itself when it is there, else its pool's."""
    return os.access(folder if os.path.isdir(folder) else os.path.dirname(folder), os.W_OK)


def check_pick(folder: str) -> str:
    """The folder a pick names, checked: "" for Kiboto's own place, else one of choices() whose pool is
    here and can be written to. ValueError with a plain reason otherwise."""
    folder = str(folder or "").strip()
    if not folder:
        return ""
    found = next((c for c in choices() if c["folder"] == folder), None)
    if found is None:
        raise ValueError("New apps can keep their data only on one of the pools listed.")
    if not _pool_here(os.path.dirname(folder)):
        raise ValueError(f"{found['name']} is not here now. Connect it, or pick another place.")
    if not _writable(folder):
        raise ValueError(f"Kiboto can't write to {found['name']}. Pick another place.")
    return folder


@json_locked(lambda *a, **k: _file())
def _save(changes: dict[str, Any]) -> dict[str, Any]:
    data = {**apps_place.new_record(), **changes}
    os.makedirs(os.path.dirname(_file()), exist_ok=True)
    atomic_write_json(_file(), data)
    return data


def _log(event: str, who: Any, details: dict[str, Any]) -> None:
    from backend.users_db import log_security_event

    log_security_event(
        event,
        "success",
        actor_id=getattr(who, "user_id", None) or None,
        actor_username=getattr(who, "username", None) or None,
        details=details,
    )


def pick(folder: str, who: Any = None) -> str:
    """Apps installed from now on keep their data in `folder` ("" for Kiboto's own place). Apps
    already installed stay where they are. Returns the folder new apps now get."""
    chosen = check_pick(folder)
    before = picked_folder()
    with_used = apps_place.new_record().get("used")
    used = [p for p in with_used if isinstance(p, str)] if isinstance(with_used, list) else []
    if chosen and chosen not in used:
        used.append(chosen)  # stays an apps' folder for the apps put there (apps_place.roots)
    _save({"folder": chosen, "used": used})
    _log(EVENT_PLACE, who, {"from": before or "kiboto", "to": chosen or "kiboto"})
    logger.info("[Apps] Apps installed from now on keep their data in %s", chosen or "Kiboto's own place")
    return for_new_apps()


def offered() -> list[dict[str, Any]]:
    """The shared folders an install offers, {name, read_only}, as saved or Kiboto's default."""
    raw = apps_place.new_record().get("offered")
    if not isinstance(raw, list):
        return [dict(o) for o in DEFAULT_OFFERED]
    return [
        {"name": o["name"], "read_only": o.get("read_only") is not False}
        for o in raw
        if isinstance(o, dict) and isinstance(o.get("name"), str) and _NAME.match(o["name"])
    ]


def shares() -> dict[str, str]:
    """{shared folder's name: its folder} for the shared folders an app may be given ({} when they
    can't be listed): never an encrypted one."""
    from backend.services.app_catalog import share_mounts_for_apps

    try:
        return share_mounts_for_apps()
    except (OSError, ValueError, RuntimeError, AttributeError):
        return {}


def _encrypted_share(name: str) -> str:
    """Why the shared folder `name` can't be offered to apps: it is encrypted ("" when it isn't)."""
    from backend import encrypted_places
    from backend.services.app_catalog import share_mounts

    try:
        found = {n.lower(): (n, p) for n, p in share_mounts().items()}
    except (OSError, ValueError, RuntimeError, AttributeError):
        return ""
    hit = found.get(name.lower())
    return encrypted_places.refused_for_programs(hit[1], hit[0]) if hit else ""


def set_offered(items: list[dict[str, Any]], who: Any = None) -> list[dict[str, Any]]:
    """Saves the list of shared folders an install offers. A name must be a shared folder here now,
    or already on the list (Media and Downloads may wait for their folder). ValueError otherwise."""
    if len(items) > MAX_OFFERED:
        raise ValueError(f"At most {MAX_OFFERED} shared folders can be offered.")
    known = {s.lower() for s in shares()} | {o["name"].lower() for o in offered()}
    out: list[dict[str, Any]] = []
    for item in items:
        name = str(item.get("name") or "").strip()
        if not _NAME.match(name) or name in (".", ".."):
            raise ValueError("Pick a shared folder by its name.")
        if name.lower() not in known:
            raise ValueError(_encrypted_share(name) or f"There is no shared folder called {name}.")
        if all(o["name"].lower() != name.lower() for o in out):
            out.append({"name": name, "read_only": item.get("read_only") is not False})
    before = offered()
    _save({"offered": out})
    _log(EVENT_OFFERED, who, {"from": before, "to": out})
    return out


def offers_for(app: dict[str, Any], known: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """The offered shared folders an install of `app` lists: {name, read_only, target, path}, only
    for an app of Kiboto's own catalog or a Kiboto pick (mkt-p) and only folders that exist; the
    media folder an app already reads as its library is left out (it has it already)."""
    if not app or app.get("source_id", "builtin") not in ("builtin", "picks"):
        return []
    from backend.services.app_catalog import media_library_bind

    have = shares() if known is None else known
    by_lower = {n.lower(): n for n in have}
    library = (media_library_bind(app) or "").split(":")[0]
    ours = library_shares(have) if app.get("offer_library") else []
    out = []
    for o in [*offered(), *({"name": n, "read_only": True} for n in ours)]:
        real = by_lower.get(o["name"].lower())
        if not real or (library and have[real] == library) or any(x["name"] == real for x in out):
            continue
        ro = o["read_only"] or real in ours  # a media server reads the household's library, never writes it
        out.append({"name": real, "read_only": ro, "target": f"{INSIDE}/{real}", "path": have[real]})
    return out


LIBRARY_SHARES = ("music",)  # offered to a media server beside the Videos folders, when there


def library_shares(have: dict[str, str]) -> list[str]:
    """The shared folders that hold the folders Kiboto's Videos shows (Kib's folders not ticked for
    Photos only), and a Music shared folder when there is one: what a media server such as Jellyfin
    is offered at install (mkt-i). Read from Kiboto's settings only; no folder is listed."""
    from backend.services import media_folders, video_sources

    try:
        cfg = video_sources.kib_config()
    except (OSError, ValueError, RuntimeError):
        cfg = {}
    tab = media_folders.table()
    folders = [os.path.normpath(str(p)) for p in cfg.get("watched_paths") or [] if str(p).strip()]
    folders = [f for f in folders if media_folders.shows_in(f, "videos", tab)]
    out: list[str] = []
    for name, top in sorted(have.items()):
        holds = any(_within(f, top) for f in folders)
        if (holds or name.lower() in LIBRARY_SHARES) and name not in out:
            out.append(name)
    return out


def binds_for(app: dict[str, Any], picks: list[str] | None) -> tuple[list[str], str]:
    """The binds for the offered folders the person left ticked, or why one can't be given. A name not
    offered to this app is refused; the mode is always the list's, never the request's."""
    names = [str(p) for p in picks or [] if p]
    if not names:
        return [], ""
    offers = {o["name"]: o for o in offers_for(app)}
    wrong = [n for n in names if n not in offers]
    if wrong:
        return [], f"{', '.join(wrong)} is not offered to new apps."
    return [f"{offers[n]['path']}:{offers[n]['target']}:{'ro' if offers[n]['read_only'] else 'rw'}" for n in names], ""


def paths_of(binds: list[str]) -> list[str]:
    """The folders on this machine the binds give (for the check of what a non-administrator gives)."""
    return [b.split(":")[0] for b in binds]


def gpu_here() -> bool:
    """A graphics chip apps can use: a render node is passed in to Kiboto (/dev/dri/renderD*), the
    same that installs hand to an app that asks for /dev/dri. No program is started."""
    from backend import media_tools

    return bool(media_tools.render_nodes())


def view() -> dict[str, Any]:
    """What App Center's Settings shows of it: the folder new apps get, the pool's name, its free
    space (only while its drive is awake), whether a picked pool is away, the offered folders, and
    whether this NAS has a graphics chip apps can use."""
    folder = for_new_apps()
    picked = picked_folder()
    return {
        "new_data_folder": folder,
        "new_data_picked": bool(picked),
        "new_data_away": bool(picked) and folder != picked,
        "new_data_name": _pool_name(folder),
        "new_data_free": _free(folder),
        "offered": offered(),
        "gpu": gpu_here(),
    }


def _pool_name(folder: str) -> str:
    """The name of the pool Kiboto made or took in that holds `folder` ("" when none does)."""
    from backend.hardware.pal import pool_registry

    real = os.path.realpath(folder) if folder else ""
    best = ("", "")
    for row in pool_registry.load():
        mp = str(row.get("mountpoint") or "")
        if mp and (real == mp or real.startswith(mp.rstrip("/") + "/")) and len(mp) > len(best[0]):
            best = (mp, str(row.get("name") or ""))
    return best[1]


def _free(folder: str) -> int | None:
    """Free bytes where new apps go, asked only while its drive is awake (None otherwise)."""
    import shutil

    from backend.services.sleep_wait import path_asleep

    if not folder or path_asleep(folder):
        return None
    place = folder if os.path.isdir(folder) else os.path.dirname(folder)
    try:
        return int(shutil.disk_usage(place).free)
    except OSError:
        return None
