"""What the machine's own screen shows (Kiboto OS), told to the small program that draws it
(backend/machine_screen, kiboto-screen.service).

A Unix socket in a folder of its own in /run (web_user.ensure_screen_user makes it) that only the
screen's user can reach, and whose caller is checked (SO_PEERCRED): nothing here answers on the
network. Two questions: "state", and "restart" after R was
pressed twice on the machine's keyboard. The screen is there for anyone who stands before it, so the
answer names no person, shared folder, app, device or backup: the pool's name, sizes, a time and a
number of things to look at in Kiboto. The first sign-in code is in it while it waits, as on the text
screen, and is never logged."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import re
import socket
import stat
import struct
import threading
import time
from collections.abc import Callable
from typing import Any, NamedTuple

from backend import config, runtime
from backend.config import logger
from backend.machine_screen import here, words
from backend.services import package_work, web_user

FOLDER = web_user.SCREEN_RUN_DIR
BEFORE = "screen"  # in DATA_DIR: where the first version of this screen asked
SOCKET = "ask.sock"
MAX_ASK = 256
ANSWER_SECS = 5
FAILED_SECS = 180  # how long the screen says that a restart did not start
RESTART: dict[str, float] = {"failed_at": 0.0}
_COPY: dict[str, Any] = {}  # a start's copy does not change until the next one


class Power(NamedTuple):
    """How Kiboto restarts the machine, passed in by main.py: the power routes' own steps."""

    in_the_way: Callable[[], None]  # raises an ApiError when a restart has to wait
    machines_first: Callable[[], object]
    reboot: Callable[[], bool]


# what is wrong with a pool, in words that fit one line and name nothing
POOL_WORDS = (
    ("pool_missing", "a pool is missing"),
    ("disk_disabled", "a drive has failed"),
    ("pool_degraded", "needs a look"),
    ("damaged_files", "some files are damaged"),
    ("scrub_errors", "its check found errors"),
    ("disk_errors", "a drive has errors"),
    ("drive_out_of_use", "a drive is out of use"),
    ("pool_full", "almost full"),
)


def bays() -> list[list[str]]:
    """The drives in their bays with their sizes; free ones only where the number of bays is known."""
    from backend.hardware.chassis import ChassisEngine
    from backend.hardware.hal import DiskDiscoveryHAL

    st = ChassisEngine.get_chassis_status()
    cfg = ChassisEngine.load_bay_mapping_config()
    known = bool(st["chassis_known"] or cfg.get("total_bays") or cfg.get("mappings"))
    out = []
    for bay in st["bays"]:
        if bay["disk"]:
            out.append([words.size(bay["disk"]["size_bytes"]), "drive"])
        elif known:
            out.append(["Free", "free"])
    out += [[words.size(n["disk"]["size_bytes"]), "drive"] for n in st["nvme_slots"] if n["disk"]["role"] != "os"]
    if any(r.role == "os" for r in DiskDiscoveryHAL.discover_physical_disks()):
        out.append(["Kiboto", "sys"])
    return here.shown(out)


def _system_entries() -> set[str]:
    """The keys the pools' list gives the system disk, which is no place for files: its own entry while
    there is no pool, and what / is mounted from."""
    return {"system_flash", re.sub(r"[^a-z0-9]+", "_", os.path.basename(here.system_device()).lower()).strip("_")}


def storage_row(pools: list[dict[str, Any]], problems: list[dict[str, Any]]) -> list[str]:
    from backend.services.console_screen import plain

    kinds = {str(i.get("kind")) for i in problems}
    wrong = next((said for kind, said in POOL_WORDS if kind in kinds), "")
    if not pools:
        return ["warn", "Storage", wrong.capitalize()] if wrong else ["disk", "Storage", "Not set up yet"]
    name = f"Storage “{plain(pools[0]['name'], 24)}”" if len(pools) == 1 else f"Storage, {len(pools)} pools"
    if not wrong and not all(p["healthy"] for p in pools):
        wrong = "needs a look"
    used = words.used(sum(p["used"] for p in pools), sum(p["total"] for p in pools))
    return ["warn" if wrong else "disk", name, f"{used}, {wrong or 'healthy'}"]


def backup_row(verdict: dict[str, Any], now: float) -> list[str]:
    newest = verdict.get("newest")
    said = words.when(float(newest["when"]), now) if newest else "None yet"
    failed = verdict.get("level") == "failed"
    return ["warn" if failed else "shield", "Last backup", said + (", the newest try failed" if failed else "")]


def update_words(now: float) -> str:
    """ ", up to date" or ", an update is ready", from the note of the last check; "" when it failed or is old."""
    from backend.services.console_screen import UPDATES_NOTE

    try:
        with open(os.path.join(config.DATA_DIR, UPDATES_NOTE), encoding="utf-8") as f:
            note = json.load(f)
        if now - float(note["checked_at"]) > 3 * 86400 or note.get("failed"):
            return ""
        return ", an update is ready" if note.get("update_available") else ", up to date"
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def _started_from() -> dict[str, Any] | None:
    if "copy" not in _COPY:
        from backend.services import boot_environments

        _COPY["copy"] = boot_environments.started_from(boot_environments.detect_root_layout())
    return _COPY["copy"]


def boxes(code: str, copy: dict[str, Any] | None, key_changed: float) -> list[dict[str, Any]]:
    from backend.services.console_screen import plain

    out: list[dict[str, Any]] = []
    if code:
        lines = [["Sign in the first time as admin, with this code:", "head"], [code, "code"]]
        lines.append(["You then choose your own password, and this code goes away.", "small"])
        out.append({"edge": "teal", "lines": lines})
    if copy:
        made = float(copy.get("made_at") or 0)
        before = f"the update to {plain(copy['before'], 20)}" if copy.get("before") else "an update"
        back = "Restart to return to the current system."
        lines = [[f"Kiboto as it was before {before}", "notice"]]
        lines.append([f"Saved {words.date(made)}. {back}" if made else back, "plain"])
        out.append({"edge": "amber", "lines": lines})
    if key_changed:
        day = words.date(key_changed).rsplit(" ", 1)[0]
        lines = [[f"The recovery key was changed on {day}.", "head"]]
        lines.append(["If nobody here did that, make a new one in Kiboto.", "small"])
        out.append({"edge": "amber", "lines": lines})
    return out


def _address() -> str:
    """The name people at home open; "" where Kiboto does not answer to one."""
    from backend.services import nas_name

    cfg = nas_name.config()
    if not cfg["enabled"] or cfg["held"]:
        return ""
    said = nas_name.answers()
    return f"{said['answers'][0] if said else cfg['name']}.local"


def _or(default: Any, look: Any, *args: Any) -> Any:
    """What `look` finds. One part that cannot be read leaves the rest of the screen as it is."""
    try:
        return look(*args)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        logger.debug("[Screen] %s could not be read", getattr(look, "__name__", "a part"), exc_info=True)
        return default


def _items() -> tuple[list[dict[str, Any]], bool]:
    from backend.services import status_summary

    found = status_summary.summary()
    return [i for i in found["items"] if i.get("kind") != "default_password"], not found["unchecked"]


def state(now: float | None = None) -> dict[str, Any]:
    """Everything the picture needs from Kiboto."""
    from backend import first_run, machine_key
    from backend.services import backup_verdict, pool_alerts, pool_numbers, short_address
    from backend.tls_names import scheme

    now = time.time() if now is None else now
    code = _or("", first_run.read_code) if first_run.waiting() else ""
    copy = _or(None, _started_from)
    items, all_checked = _or(([], False), _items)
    sub = words.running(here.uptime())
    look = {"mood": "happy", "light": "g", "title": "Everything is fine."}
    if first_run.waiting():
        look = {"mood": "idle", "light": "a", "title": "Kiboto is ready to be set up."}
        sub = "Sign in with the code to begin."
    elif copy:
        look = {"mood": "idle", "light": "a", "title": "Started from a saved copy."}
        sub += "."
    elif items:
        n = len(items)
        look = {"mood": "unsure", "light": "a", "title": "1 thing needs you." if n == 1 else f"{n} things need you."}
        sub = "Open Kiboto to see it." if n == 1 else "Open Kiboto to see them."
    else:
        if not all_checked:
            look = {"mood": "idle", "light": "g", "title": "Kiboto is running."}
        sub += _or("", update_words, now) + "."
    pools = [p for p in _or([], pool_numbers.pool_numbers) if p["key"] not in _system_entries()]
    rows = [storage_row(pools, _or([], pool_alerts.current))]
    if not first_run.waiting():
        rows += [r for r in [_or(None, lambda: backup_row(backup_verdict.verdict(now), now))] if r]
    failed = now - RESTART["failed_at"] < FAILED_SECS
    return {
        **look,
        "sub": sub,
        "bays": _or([], bays),
        "rows": rows,
        "boxes": boxes(code, copy, float(_or(0, machine_key.recovery_changed_at) or 0)),
        "address": _or("", _address),
        "port": int(getattr(config.SETTINGS, "port", 8082) or 8082),
        "short": _or(False, short_address.works),  # the address opens Kiboto without the number
        "scheme": scheme(),
        "stay_lit": bool(code),  # the code stays readable until it is used
        "note": "The restart did not start. Open Kiboto to see more." if failed else "",
    }


def page_opens() -> bool:
    """Whether Kiboto's own page answers here: this thread may be well while the web server is not."""
    port = int(getattr(config.SETTINGS, "port", 8082) or 8082)
    ask = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        ask.request("GET", "/api/health")
        return ask.getresponse().status in (200, 503)
    except (OSError, http.client.HTTPException):
        return False
    finally:
        ask.close()


def _restart_now(power: Power) -> None:
    started = False
    try:
        power.machines_first()
        started = power.reboot()
    finally:
        if not started:
            RESTART["failed_at"] = time.time()
            logger.error("[Screen] the restart asked for at the machine's own screen did not start")


def restart(power: Power) -> dict[str, Any]:
    """As Restart in Kiboto does it, without "anyway": refused while packages are changed or work runs, the
    virtual machines are closed first. {"ok", "why"}; the reasons name no job, folder or person."""
    from backend.errors import ApiError
    from backend.services import host_power
    from backend.state import add_event, event_text

    if not host_power.can("reboot")["ok"]:
        return {"ok": False, "why": "This machine cannot restart itself. Open Kiboto to see why."}
    try:
        power.in_the_way()
    except ApiError as e:
        if e.error == "package_work":
            if e.detail == package_work.UPDATE_SAID:
                return {"ok": False, "why": f"Not now: {e.detail}"}
            return {"ok": False, "why": "Not now: updates are being installed. Try again in a few minutes."}
        return {"ok": False, "why": "Not now: Kiboto is still working, for example on a copy. Open Kiboto to see it."}
    add_event("warning", "System", "Restart asked for at the machine's own screen", event_text("reboot_screen"))
    RESTART["failed_at"] = 0.0
    threading.Thread(target=_restart_now, args=(power,), name="ScreenRestart", daemon=True).start()
    return {"ok": True, "why": ""}


def answer(asked: bytes, power: Power) -> dict[str, Any]:
    if asked == b"state\n":
        return state() if page_opens() else {"away": True}
    if asked == b"restart\n":
        return restart(power)
    return {"ok": False, "why": "unknown"}


def _peer(conn: socket.socket) -> int:
    return struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))[1]


def _screen_uid() -> int | None:
    import pwd

    try:
        return pwd.getpwnam(web_user.SCREEN_USER).pw_uid
    except KeyError:
        return None


def serve_one(conn: socket.socket, power: Power) -> None:
    with conn:
        if _peer(conn) != _screen_uid():
            logger.warning("[Screen] a caller that is not Kiboto's own screen was turned away")
            return
        conn.settimeout(ANSWER_SECS)
        asked = b""
        while not asked.endswith(b"\n") and len(asked) < MAX_ASK:
            part = conn.recv(MAX_ASK)
            if not part:
                return
            asked += part
        conn.sendall(json.dumps(answer(asked, power)).encode() + b"\n")


def listen(folder: str = "") -> socket.socket:
    """The socket in the folder root made for it: this process's own, so nobody else can put anything
    there, and in the screen's group, which its files get."""
    folder = folder or FOLDER
    whose = os.lstat(folder)
    if not stat.S_ISDIR(whose.st_mode) or whose.st_uid != os.geteuid():
        raise PermissionError(f"{folder} is not this process's own folder")
    path = os.path.join(folder, SOCKET)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        if os.path.lexists(path):
            os.unlink(path)
        server.bind(path)
        os.chmod(path, 0o660)  # nobody else can enter the folder, and the caller is checked as well
        server.listen(2)
    except OSError:
        server.close()
        raise
    return server


def serve(power: Power) -> None:
    """Answers the screen, one question at a time (a supervised thread; it only waits in between)."""
    before = os.path.join(config.DATA_DIR, BEFORE)
    with contextlib.suppress(OSError):  # an earlier version's, no longer used
        os.unlink(os.path.join(before, SOCKET))
        os.rmdir(before)
    with listen() as server:
        while True:
            conn, _ = server.accept()
            try:
                serve_one(conn, power)
            except (OSError, ValueError) as e:
                logger.debug("[Screen] a question was not answered: %s", type(e).__name__)


def wanted() -> bool:
    from backend.services import screen_unit

    return runtime.managed_host() and screen_unit.for_this_machine()
