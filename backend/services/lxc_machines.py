"""Light machines (LXC containers) as the Virtual Machines page sees them: what may be chosen, the
list, and each step asked of root (the host door on Kiboto OS, lxc_host itself in Companion).

Kiboto's own small record (DATA_DIR/lxc_machines.json) holds only what the page shows beside root's
list: who made a container and when, and a container still being made or whose making failed.
Root never reads it. Making one downloads about 100 MB, so it runs in the background and the list
says "creating" until it ends.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import door
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import lxc_host, lxc_options, lxc_probe, lxc_rules, lxc_update, vm_household
from backend.services.lxc_rules import Refused

PATH = os.path.join(DATA_DIR, "lxc_machines.json")
IMAGES_DIR = os.path.join(DATA_DIR, "lxc-images")


class Unavailable(RuntimeError):
    """Light machines can't run here (why: "not_here"), or are turned off (why: "off")."""

    def __init__(self, why: str):
        super().__init__("Light machines are turned off." if why == "off" else "Light machines can't run here.")
        self.why = why


class NameTaken(ValueError):
    pass


def _spawn(target: Callable[[], None]) -> None:
    threading.Thread(target=target, name="LxcCreate", daemon=True).start()


def usable() -> None:
    """Raises Unavailable unless light machines can run here and are turned on."""
    if not lxc_probe.status()["here"]:
        raise Unavailable("not_here")
    if not vm_household.read()["containers"]:
        raise Unavailable("off")


# --- Kiboto's own small record ------------------------------------------------------------------


def _notes() -> dict[str, dict[str, Any]]:
    raw = read_json(PATH, {})
    return (
        {k: v for k, v in raw.items() if isinstance(v, dict) and lxc_rules.NAME.fullmatch(k)}
        if isinstance(raw, dict)
        else {}
    )


def _note(name: str, **fields: Any) -> None:
    with locked_json(PATH):
        notes = _notes()
        notes[name] = {**notes.get(name, {}), **fields}
        atomic_write_json(PATH, notes)


def _forget(name: str) -> None:
    with locked_json(PATH):
        notes = _notes()
        notes.pop(name, None)
        atomic_write_json(PATH, notes)


# --- root's steps -------------------------------------------------------------------------------


def _root(op: str, here: Callable[..., Any], **args: Any) -> Any:
    try:
        if lxc_host.companion() and op != "lxc.list":
            with lxc_update.changing():
                return door.via(op, here, **args)
        return door.via(op, here, **args)
    except door.DoorError as e:
        if e.kind == "lookup":
            raise LookupError(str(e)) from None
        raise


def _network_view(c: dict[str, Any]) -> dict[str, Any]:
    running = c.get("state") == "running"
    chosen = str(c.get("network") or lxc_rules.NAT)
    if running and c.get("link"):
        mode = "nat" if c["link"] == lxc_rules.NAT_BRIDGE else "bridge"
    else:
        mode = "nat" if chosen == lxc_rules.NAT else "bridge"
    return {
        "mode": mode,
        "bridge": (c.get("link") if running else chosen) if mode == "bridge" else None,
        "chosen": chosen,
        "fell_back": bool(running and c.get("fell_back")),
    }


WEB_ONLY = ("notes", "tags")  # Kiboto's own small record; never root's, never the LXC configuration
MAX_NOTES = 8000
TAG = re.compile(r"[a-z0-9][a-z0-9._-]{0,23}")


def _shown(c: dict[str, Any], note: dict[str, Any]) -> dict[str, Any]:
    keep = ("name", "distro", "release", "cpus", "memory_mb", "network", "shares", "nesting", "autostart", "pool")
    out = {k: c.get(k) for k in keep}
    out.update({k: c.get(k, v) for k, v in lxc_options.DEFAULTS.items()})
    out["disk_backing"] = str(c.get("disk_backing") or "dir")
    out["notes"] = str(note.get("notes") or "")
    out["tags"] = [str(x) for x in note.get("tags") or [] if isinstance(x, str)]
    out.update(
        state=c.get("state") or "unknown",
        error="",
        ips=list(c.get("ips") or []),
        stats=c.get("stats") or {},
        terminal=bool(c.get("terminal")) and c.get("state") == "running",
        network_view=_network_view(c),
        created_by=str(note.get("created_by") or ""),
        created_at=float(note.get("created_at") or 0),
        desktop=_desktop_view(c, note),
    )
    return out


DESKTOP_DISTROS = ("debian", "ubuntu")  # lxc_desktop.DISTROS (that module reads this one)
DESKTOP_STEPS = {"adding": 6, "removing": 2}  # lxc_desktop.ADD_STEPS and REMOVE_STEPS


def _desktop_view(c: dict[str, Any], note: dict[str, Any]) -> dict[str, Any]:
    """A light machine's desktop as the page shows it (lxc_desktop): its state, the user, a step while it changes,
    why it failed, and the Remote Desktop address on a machine joined to the home network. Never its password."""
    raw = note.get("desktop")
    d: dict[str, Any] = raw if isinstance(raw, dict) else {}
    state = str(d.get("state") or "none")
    can = str(c.get("distro") or "") in DESKTOP_DISTROS
    view = _network_view(c)
    ip = next((a for a in c.get("ips") or [] if "." in str(a)), "")
    rdp = f"{ip}:3389" if state == "on" and c.get("state") == "running" and view["mode"] == "bridge" and ip else ""
    return {
        "state": state,
        "user": str(d.get("user") or ""),
        "step": int(d.get("step") or 0),
        "steps": DESKTOP_STEPS.get(state, 0),
        "code": str(d.get("code") or ""),
        "error": str(d.get("error") or ""),
        "was": str(d.get("was") or ""),
        "can": can,
        "rdp": rdp,
    }


def desktop_note(name: str) -> dict[str, Any] | None:
    """Kiboto's own note of a machine's desktop (lxc_desktop), its sealed screen password included."""
    d = _notes().get(name, {}).get("desktop")
    return dict(d) if isinstance(d, dict) else None


def note_desktop(name: str, desktop: dict[str, Any] | None) -> None:
    with locked_json(PATH):
        notes = _notes()
        mine = notes.get(name, {})
        if desktop is None:
            mine.pop("desktop", None)
        else:
            mine["desktop"] = desktop
        if mine:
            notes[name] = mine
        else:
            notes.pop(name, None)
        atomic_write_json(PATH, notes)


def containers() -> list[dict[str, Any]]:
    """Root's list, with the ones still being made or whose making failed."""
    notes = _notes()
    made = _root("lxc.list", lxc_host.list_here) or []
    out = [_shown(c, notes.get(str(c.get("name")), {})) for c in made if isinstance(c, dict)]
    names = {c["name"] for c in out}
    for name, note in sorted(notes.items()):
        if name in names or note.get("state") not in ("creating", "failed"):
            continue
        kept = note.get("spec")
        spec: dict[str, Any] = kept if isinstance(kept, dict) else {"name": name}
        row = _shown({**spec, "pool": note.get("pool") or "", "state": note["state"]}, note)
        row["error"] = str(note.get("error") or "")
        if note["state"] == "creating":
            row["stage"] = _stage(name)
        out.append(row)
    return out


def _stage(name: str) -> str:
    """How far a make has come, from what root has made so far: "download" (the image list and the
    image are fetched and their signatures and sums checked) until root makes the container's own
    folder, which it does only once every check passed; "unpack" from then on. The web process may
    look into root's folder (0711) for a name it knows, nothing more."""
    return "unpack" if os.path.isdir(os.path.join(lxc_host.lxcpath(), name)) else "download"


def _givable(shares: list[dict[str, Any]], may_use: Callable[[str], bool]) -> None:
    """Each folder is one this person may give, and none is encrypted (encrypted_places)."""
    from backend import encrypted_places

    for s in shares:
        why = encrypted_places.refused_for_programs(s["path"])
        if why:
            raise Refused(why)
        if not may_use(s["path"]):
            raise Refused(f"You can't give {s['path']} to a light machine.")


def check_new(spec: Any, pool: str, serial: str, may_use: Callable[[str], bool]) -> dict[str, Any]:
    """A new container's choices, checked against what this person may give it."""
    spec = lxc_rules.checked_spec(spec)
    lxc_rules.check_serial(serial)
    _givable(spec["shares"], may_use)
    if spec["name"] in {c["name"] for c in containers()}:
        raise NameTaken(f"A light machine named {spec['name']} is already there.")
    if not lxc_host.companion() and not any(p["path"] == pool for p in pools()):
        raise Refused("Pick a pool for the light machine's disk.")
    return spec


def create(spec: dict[str, Any], pool: str, serial: str, username: str) -> dict[str, Any]:
    """Starts making the container in the background; returns it as the list shows it now."""
    name = spec["name"]
    _note(name, state="creating", error="", spec=spec, pool=pool, created_by=username, created_at=time.time())

    def work() -> None:
        try:
            _root("lxc.create", lxc_host.create_here, spec=spec, pool=pool, serial=serial)
        except (OSError, ValueError, RuntimeError, LookupError) as e:
            logger.warning("[Light machines] %s was not made: %s", name, e)
            _note(name, state="failed", error=str(e)[:500])
            return
        _note(name, state="made", error="")

    _spawn(work)
    return next((c for c in containers() if c["name"] == name), {})


def one(name: str) -> dict[str, Any]:
    found = next((c for c in containers() if c["name"] == name), None)
    if found is None:
        raise LookupError(f"There is no light machine named {name}.")
    return found


def disk_of(name: str) -> str:
    """The machine's own disk as this side sees it, from root's list ("" when it is not there): where Screen reaches
    its desktop's socket (lxc_screen). Never shown on the page."""
    found = (c for c in _root("lxc.list", lxc_host.list_here) or [] if isinstance(c, dict) and c.get("name") == name)
    return str(next(found, {}).get("rootfs") or "")


def check_web_only(changes: dict[str, Any]) -> dict[str, Any]:
    """Notes and tags, which only the page shows: plain text, kept in Kiboto's own record."""
    out: dict[str, Any] = {}
    if "notes" in changes:
        notes = changes["notes"]
        if not isinstance(notes, str) or len(notes) > MAX_NOTES or "\x00" in notes:
            raise Refused(f"Notes are text of up to {MAX_NOTES} characters.")
        out["notes"] = notes
    if "tags" in changes:
        tags = changes["tags"]
        if (
            not isinstance(tags, list)
            or len(tags) > 12
            or not all(isinstance(x, str) and TAG.fullmatch(x) for x in tags)
        ):
            raise Refused("Tags are up to 12 short words: small letters, digits, dots, dashes and underscores.")
        out["tags"] = list(dict.fromkeys(tags))
    return out


def risky_changes(name: str, changes: dict[str, Any]) -> list[str]:
    """What of `changes` needs an administrator's password: Privileged turned on, or a device given."""
    root = {k: v for k, v in changes.items() if k not in WEB_ONLY}
    if not root:
        return []
    now = one(name)
    spec = {k: now[k] for k in lxc_rules.SPEC_KEYS}
    spec.update({k: now[k] for k in lxc_options.OPTION_KEYS})
    return lxc_options.needs_admin(spec, lxc_rules.changed_spec(spec, root))


def configure(
    name: str, changes: dict[str, Any], may_use: Callable[[str], bool], admin: tuple[str, str] | None = None
) -> dict[str, Any]:
    """New settings: notes and tags here, the rest by root (with `admin`, the administrator's id
    and password for Privileged or a device, which root checks again)."""
    name = lxc_rules.check_name(name)
    web = check_web_only(changes)
    root = {k: v for k, v in changes.items() if k not in WEB_ONLY}
    _givable(lxc_rules.check_shares(root.get("shares", [])), may_use)
    if root and admin:
        _root(
            "lxc.configure_admin",
            lxc_host.configure_admin_here,
            name=name,
            changes=root,
            user_id=admin[0],
            password=admin[1],
        )
    elif root:
        _root("lxc.configure", lxc_host.configure_here, name=name, changes=root)
    elif name not in {c["name"] for c in containers()}:
        raise LookupError(f"There is no light machine named {name}.")
    if web:
        _note(name, **web)
    return one(name)


def start(name: str) -> dict[str, Any]:
    _root("lxc.start", lxc_host.start_here, name=lxc_rules.check_name(name))
    return one(name)


def stop(name: str, force: bool) -> dict[str, Any]:
    from backend.services import lxc_terminal

    # its open terminals end first: a shell left behind would hold the stop (lxc_terminal)
    lxc_terminal.end_all(lxc_rules.check_name(name))
    _root("lxc.stop", lxc_host.stop_here, name=lxc_rules.check_name(name), force=bool(force))
    return one(name)


def restart(name: str) -> dict[str, Any]:
    stop(name, False)
    return start(name)


def delete(name: str, keep_disk: bool) -> dict[str, Any]:
    """Deletes the container (a failed one is only forgotten); its disk stays when asked."""
    name = lxc_rules.check_name(name)
    note = _notes().get(name, {})
    if note.get("state") == "failed" and name not in {c["name"] for c in _root("lxc.list", lxc_host.list_here) or []}:
        _forget(name)
        return {"deleted": True, "kept": ""}
    if note.get("state") == "creating":
        raise Refused("The light machine is still being made.")
    if next((c for c in containers() if c["name"] == name), {}).get("protection"):
        raise Refused("This light machine is protected: turn Protection off in its settings first.")
    done = _root("lxc.delete", lxc_host.delete_here, name=name, keep_disk=bool(keep_disk))
    _forget(name)
    return {"deleted": True, "kept": str((done or {}).get("kept") or "")}


def autostart() -> None:
    """At Kiboto's start: the containers set to start with the NAS, unless "Don't start any
    machines" is on. Never keeps the next one back."""
    try:
        usable()
    except Unavailable:
        return
    if vm_household.start_none():
        return
    try:
        if lxc_host.companion():
            # This runs on the background boot thread. Wait out the updater's health
            # check or rollback before touching accounts and before the first lxc-info.
            with lxc_update.changing(wait=True):
                lxc_host.companion_ids()
        found = containers()
    except (OSError, ValueError, RuntimeError, LookupError) as e:
        logger.warning("[Light machines] The list was not read at start: %s", e)
        return
    for c in start_order(found):
        try:
            start(c["name"])
        except (OSError, ValueError, RuntimeError, LookupError) as e:
            logger.warning("[Light machines] %s did not start with the NAS: %s", c["name"], e)
            continue
        if c.get("start_delay"):
            _wait(int(c["start_delay"]))


def start_order(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The machines that start with this Kiboto, in their start order (the
    lowest first, those without one last, by name)."""
    due = [c for c in found if c.get("autostart") and c.get("state") == "stopped"]
    return sorted(due, key=lambda c: (int(c.get("start_order") or 0) or 1_000_000, str(c.get("name"))))


def _wait(seconds: int) -> None:
    time.sleep(min(seconds, lxc_options.START_DELAY[1]))


# --- what the page offers -----------------------------------------------------------------------


def pools() -> list[dict[str, Any]]:
    """Where a new container's disk may live: the pools Kiboto runs (Kiboto OS); Kiboto's data
    folder in Companion (path ""). Each with its free space ({free, total, at, asleep}, or None when
    it was never read): a sleeping pool is not read, its last reading is shown (place_space)."""
    from backend.services import place_space

    if lxc_host.companion():
        return [{"pool": "data", "path": "", "space": place_space.reading(DATA_DIR, False)}]
    from backend.hardware.pal import pool_registry
    from backend.services.standby_paths import asleep_by_words

    out = []
    for row in pool_registry.load():
        mount = str(row.get("mountpoint") or "")
        if mount and not row.get("ejected"):
            asleep = asleep_by_words(mount)  # a sleeping pool keeps its last reading, as Where machines live
            name = str(row.get("name") or os.path.basename(mount))
            out.append({"pool": name, "path": mount, "space": place_space.reading(mount, asleep)})
    return out


def shares(may_use: Callable[[str], bool]) -> list[dict[str, str]]:
    """The shared folders this person may give a container."""
    from backend.services.app_catalog import share_mounts

    try:
        found = share_mounts()
    except (OSError, RuntimeError, ValueError):
        return []
    return [{"path": path, "name": name} for name, path in sorted(found.items()) if may_use(path)]


def choices(may_use: Callable[[str], bool]) -> dict[str, Any]:
    from backend.proc import run_bounded
    from backend.services import lxc_images, vm_host, vm_net

    images, error = lxc_images.cached_choices(IMAGES_DIR, run_bounded)
    nets = [n for n in vm_net.networks() if n.get("id") != lxc_rules.NAT_BRIDGE]
    return {
        "images": images,
        "images_error": error,
        "pools": pools(),
        "networks": nets,
        "host_threads": vm_host.host_threads(),
        "memory_mb_max": max(lxc_rules.MEMORY_MB[0], vm_host._get_host_memory_bytes() // (1024 * 1024)),
        "shares": shares(may_use),
        "devices": devices(),
        "privileged_ok": lxc_host.privileged_ok(),
        "devices_ok": not lxc_host.companion(),
    }


DEV_GLOBS = (
    "/dev/dri/*",
    "/dev/tty[UA]*",
    "/dev/ttyS[0-9]",
    "/dev/serial/by-id/*",
    "/dev/net/tun",
    "/dev/snd/*",
    "/dev/video*",
    "/dev/media*",
    "/dev/hidraw*",
    "/dev/bus/usb/*/*",
    "/dev/kfd",
    "/dev/accel/*",
    "/dev/apex_*",
    "/dev/i2c-*",
    "/dev/gpiochip*",
)


def devices() -> list[dict[str, str]]:
    """The character devices here that a light machine may be given (lxc_options.DEVICE), each with
    where it leads (a /dev/serial/by-id name leads to its ttyUSB)."""
    import glob
    import stat

    out = []
    for pattern in DEV_GLOBS:
        for path in sorted(glob.glob(pattern)):
            try:
                is_char = stat.S_ISCHR(os.stat(path).st_mode)
            except OSError:
                continue
            if is_char and lxc_options.DEVICE.fullmatch(path):
                real = os.path.realpath(path)
                out.append({"path": path, "real": real if real != path else ""})
    return out[:200]


def may_use_for(principal: Any) -> Callable[[str], bool]:
    """Whether this person may give a folder: one of the shared folders, not an encrypted one, and
    one they may open."""
    from backend import encrypted_places
    from backend.services.path_access import user_can_access_path
    from backend.services.shared_folders import in_a_shared_folder

    return lambda path: (
        in_a_shared_folder(path)
        and not encrypted_places.refused_for_programs(path)
        and user_can_access_path(path, principal)
    )
