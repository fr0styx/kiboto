"""One start order for apps and virtual machines, with "wait until healthy" (ADR 0012).

The household keeps one list (apps and machines mixed): each entry starts after the ones above it,
and waits until the one above is healthy (an app's own health check, a machine's guest agent;
"it runs" where there is none) or a number of seconds, up to a limit (3 minutes by default).

Docker stays in charge of the apps: their restart policies are not touched, so the apps still start
when Kiboto does not. After Docker started them (a boot, a Docker update, power back), Kiboto walks
the list in order and restarts an app once, in turn, when it started before an entry above it was
ready. Only an app that started since the last walk is restarted, so Kiboto's own restart, or a
dependency that crashed and came back while its dependants ran on, restarts nothing.

The machines in the list are started by the walk at their turn (autostart leaves them to it);
machines not in the list keep their own "start with the NAS" order and wait.

Nothing here reads a pool: Docker's answers and the guest agent only, so no drive wakes. An empty
list (the default) does nothing.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from backend import config
from backend.errors import SaidError
from backend.fsutil import atomic_write_json, read_json

logger = config.logger

MAX_ENTRIES = 40
LIMIT_DEFAULT = 180
LIMIT_RANGE = (10, 1800)
SECONDS_MAX = 600
SETTLE_SECS = 5.0  # without a health check, running this long counts as ready
TICK_SECS = 120.0
POLL_SECS = 2.0
WAIT_FOR_DOCKER = 180.0
WAITS = ("healthy", "seconds")
_LOCK = threading.Lock()

Request = Callable[..., tuple[int, Any]]


def order_file() -> str:
    return os.path.join(config.DATA_DIR, "start_order.json")


def seen_file() -> str:
    return os.path.join(config.DATA_DIR, "start_order_seen.json")


# ---------------------------------------------------------------- the list


def load() -> list[dict[str, Any]]:
    data = read_json(order_file(), {}) or {}
    entries = data.get("entries") if isinstance(data, dict) else None
    return [e for e in entries or [] if isinstance(e, dict) and e.get("kind") in ("app", "vm") and e.get("name")]


def _clean_one(raw: dict[str, Any], apps: set[str], vms: set[str]) -> dict[str, Any]:
    kind, name = str(raw.get("kind") or ""), str(raw.get("name") or "").strip()
    if kind not in ("app", "vm"):
        raise SaidError("Each entry is an app or a virtual machine.", "start_order_kind")
    if name not in (apps if kind == "app" else vms):
        raise SaidError(f"There is no app or machine named {name}.", "start_order_unknown", name=name)
    wait = str(raw.get("wait") or "healthy")
    if wait not in WAITS:
        raise SaidError("Wait until it is healthy, or a number of seconds.", "start_order_wait")
    seconds = int(raw.get("seconds") or 0)
    limit = int(raw.get("limit") or LIMIT_DEFAULT)
    if not 0 <= seconds <= SECONDS_MAX or not LIMIT_RANGE[0] <= limit <= LIMIT_RANGE[1]:
        raise SaidError("Seconds go from 0 to 600, the limit from 10 to 1800.", "start_order_range", most=SECONDS_MAX)
    return {"kind": kind, "name": name, "wait": wait, "seconds": seconds, "limit": limit}


def clean(entries: list[dict[str, Any]], apps: set[str], vms: set[str]) -> list[dict[str, Any]]:
    """The list as it is kept; SaidError for an unknown name, a name twice or a value out of range."""
    if len(entries) > MAX_ENTRIES:
        raise SaidError(f"The list holds at most {MAX_ENTRIES} entries.", "start_order_long", most=MAX_ENTRIES)
    out: list[dict[str, Any]] = []
    for raw in entries:
        one = _clean_one(raw if isinstance(raw, dict) else {}, apps, vms)
        if any(o["kind"] == one["kind"] and o["name"] == one["name"] for o in out):
            raise SaidError(f"{one['name']} is in the list twice.", "start_order_twice", name=one["name"])
        out.append(one)
    return out


def save(entries: list[dict[str, Any]], apps: set[str], vms: set[str], request: Request | None = None) -> list[dict]:
    """Keeps the list. What runs now counts as seen, so a new order acts from the next start on and
    never restarts apps that started long ago."""
    stored = load()  # an entry whose app or machine is gone may stay until someone removes it
    apps = apps | {e["name"] for e in stored if e["kind"] == "app"}
    vms = vms | {e["name"] for e in stored if e["kind"] == "vm"}
    kept = clean(entries, apps, vms)
    with _LOCK:
        atomic_write_json(order_file(), {"entries": kept})
    if request is not None:
        try:
            _save_seen(_now_seen(request, kept))
        except (OSError, RuntimeError, ValueError) as e:
            logger.info("[Start order] Docker did not answer; the next walk looks at every app: %s", e)
    return kept


def vm_ids() -> set[str]:
    """The machines the walk starts at their turn (autostart leaves them out)."""
    return {str(e["name"]) for e in load() if e["kind"] == "vm"}


def apps_in_order(names: list[str]) -> list[str]:
    """App names in the household's one start order (A15): those in the list at their place in it,
    then the others by name (name is also the tie-break). Reads the list only: no Docker, no pool.
    A whole-box restore starts the apps it brings back in this order."""
    listed = [str(e["name"]) for e in load() if e["kind"] == "app"]
    place = {name: i for i, name in enumerate(listed)}
    return sorted(names, key=lambda n: (place.get(n, len(place)), str(n).lower(), str(n)))


def entry_of(kind: str, name: str) -> dict[str, Any] | None:
    return next((e for e in load() if e["kind"] == kind and e["name"] == name), None)


def forget(kind: str, name: str) -> None:
    """A removed app or machine leaves the list."""
    with _LOCK:
        entries = load()
        rest = [e for e in entries if not (e["kind"] == kind and e["name"] == name)]
        if len(rest) != len(entries):
            atomic_write_json(order_file(), {"entries": rest})


# ---------------------------------------------------------------- what Docker says


def ts(value: Any) -> float:
    """Docker's RFC 3339 time (nanoseconds, Z) as seconds since 1970; 0 when there is none."""
    text = str(value or "")
    if not text or text.startswith("0001-"):
        return 0.0
    head, _, frac = text.replace("Z", "+00:00").partition(".")
    zone = ""
    if frac:
        digits = "".join(ch for ch in frac if ch.isdigit())
        zone = frac[len(digits) :]
        head = f"{head}.{digits[:6].ljust(6, '0')}"
    try:
        return datetime.fromisoformat(head + zone).timestamp()
    except ValueError:
        return 0.0


def _list(request: Request) -> list[dict[str, Any]]:
    code, rows = request("GET", "/containers/json?all=1")
    if code != 200 or not isinstance(rows, list):
        raise RuntimeError("Docker did not list its containers")
    return rows


def _parts(rows: list[dict[str, Any]], app: str) -> list[dict[str, Any]]:
    """The app's containers that Docker runs (or keeps restarting): one a person stopped stays stopped."""
    from backend.hardware.docker_stats import is_kiboto_itself

    out = []
    for r in rows:
        labels = r.get("Labels") or {}
        name = str((r.get("Names") or [""])[0]).lstrip("/")
        if labels.get("com.docker.compose.project") != app or r.get("State") not in ("running", "restarting"):
            continue
        if not is_kiboto_itself(str(r.get("Id") or ""), name):
            out.append({"id": str(r.get("Id") or ""), "name": name, "labels": labels})
    return out


def _inspect(request: Request, cid: str) -> dict[str, Any]:
    code, info = request("GET", f"/containers/{cid}/json")
    return info if code == 200 and isinstance(info, dict) else {}


def _now_seen(request: Request, entries: list[dict[str, Any]]) -> dict[str, str]:
    rows = _list(request)
    seen = {}
    for e in entries:
        if e["kind"] == "app":
            for p in _parts(rows, e["name"]):
                seen[p["id"]] = str((_inspect(request, p["id"]).get("State") or {}).get("StartedAt") or "")
    return seen


def _load_seen() -> dict[str, str]:
    data = read_json(seen_file(), {}) or {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _save_seen(seen: dict[str, str]) -> None:
    atomic_write_json(seen_file(), seen)


# ---------------------------------------------------------------- readiness


def ready_since(info: dict[str, Any], entry: dict[str, Any]) -> float:
    """When a part that is ready now became ready, as well as Docker's answer tells: its start plus
    the seconds; the first good health check after the last failed one (Docker keeps five); or its
    start plus a few seconds when it has no health check."""
    state = info.get("State") or {}
    started = ts(state.get("StartedAt"))
    if entry["wait"] == "seconds":
        return started + entry["seconds"]
    health = state.get("Health")
    if not health:
        return started + SETTLE_SECS
    log = [x for x in health.get("Log") or [] if isinstance(x, dict)]
    first_ok, failed = 0.0, False
    for item in log:
        if item.get("ExitCode") == 0:
            first_ok = first_ok or ts(item.get("End"))
        else:
            first_ok, failed = 0.0, True
    if first_ok and (failed or len(log) < 5):
        return first_ok
    return started


def is_ready(info: dict[str, Any], entry: dict[str, Any], now: float) -> bool:
    state = info.get("State") or {}
    if not state.get("Running") or state.get("Restarting"):
        return False
    started = ts(state.get("StartedAt"))
    if entry["wait"] == "seconds":
        return now >= started + entry["seconds"]
    health = (state.get("Health") or {}).get("Status")
    if health:
        return health == "healthy"
    return now >= started + SETTLE_SECS


def _wait_app(request: Request, ids: list[str], entry: dict[str, Any], clock, sleep) -> float:
    """Waits until every part of the app is ready, or its limit passed; the moment it was ready."""
    deadline = clock() + entry["limit"]
    first = True
    while True:
        infos = [_inspect(request, cid) for cid in ids]
        now = clock()
        if all(is_ready(i, entry, now) for i in infos):
            return max(ready_since(i, entry) for i in infos) if first else now
        if now >= deadline:
            logger.info("[Start order] %s was not ready within %ss; the next ones go on", entry["name"], entry["limit"])
            return now
        first = False
        sleep(POLL_SECS)


def _depends(labels: dict[str, str]) -> set[str]:
    raw = str(labels.get("com.docker.compose.depends_on") or "")
    return {item.split(":")[0] for item in raw.split(",") if item.strip()}


def in_part_order(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The parts of one app with each after the parts it depends on (Compose's own label)."""
    by_service = {str(p["labels"].get("com.docker.compose.service") or p["name"]): p for p in parts}
    done: list[str] = []

    def visit(svc: str, path: tuple[str, ...]) -> None:
        if svc in done or svc in path or svc not in by_service:
            return
        for dep in sorted(_depends(by_service[svc]["labels"])):
            visit(dep, (*path, svc))
        done.append(svc)

    for svc in sorted(by_service):
        visit(svc, ())
    return [by_service[s] for s in done]


def _restart(request: Request, parts: list[dict[str, Any]]) -> bool:
    ok = True
    for p in in_part_order(parts):
        code, _ = request("POST", f"/containers/{p['id']}/restart?t=10")
        ok = ok and code in (200, 204)
    return ok


# ---------------------------------------------------------------- virtual machines


class Machines:
    """What the walk needs of the virtual machines. `start(vm_id)` is autostart's own start (it
    lives above the services); '' when the machine runs, else why not."""

    def __init__(self, start: Callable[[str], str] | None = None):
        self._start = start

    def wants_start(self, vm_id: str) -> bool:
        from backend.services import vm_household, vm_qemu, vm_view

        if vm_household.start_none():  # "Don't start any machines" (maintenance)
            return False
        vm = next((v for v in vm_qemu.load_vms() if str(v.get("id")) == vm_id), None)
        return bool(vm) and (vm_view.autostart_view(vm)["on"] or bool(vm.get("start_again")))

    def running(self, vm_id: str) -> bool:
        from backend.services import vm_qemu

        return bool(vm_qemu.is_qemu_process_alive(vm_id))

    def agent(self, vm_id: str) -> bool:
        from backend.services import vm_guest

        return bool(vm_guest.agent_info(vm_id, True).get("connected"))

    def start(self, vm_id: str) -> str:
        return self._start(vm_id) if self._start else "no way to start machines here"


def _vm_turn(machines: Machines, entry: dict[str, Any], boot: bool, clock, sleep) -> float:
    """A machine's turn: started when it should start with the NAS (only in the walk after
    Kiboto's own start), then waited for. The moment it was ready, or 0 when there is nothing to
    wait for (it does not run, or it ran before this walk)."""
    vm_id = entry["name"]
    if machines.running(vm_id):
        return 0.0
    if not (boot and machines.wants_start(vm_id)):
        return 0.0
    why = machines.start(vm_id)
    if why:
        logger.warning("[Start order] The machine %s did not start: %s", vm_id, why)
        return 0.0
    started = clock()
    deadline = started + entry["limit"]
    while clock() < deadline:
        if entry["wait"] == "seconds" and clock() >= started + entry["seconds"]:
            break
        if entry["wait"] == "healthy" and machines.agent(vm_id):
            break
        sleep(POLL_SECS)
    return clock()


# ---------------------------------------------------------------- the walk


_WALK_FAILS = (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError)
# the walk after Kiboto's own start is done: a restarted watcher thread must not start again
# the machines a person stopped since (kept here, not in the thread)
_BOOT = {"done": False}


def _app_parts(request: Request, rows: list[dict[str, Any]], name: str, seen: dict[str, str]) -> tuple[list, bool]:
    parts = _parts(rows, name)
    for p in parts:
        p["started"] = str((_inspect(request, p["id"]).get("State") or {}).get("StartedAt") or "")
    return parts, any(seen.get(p["id"]) != p["started"] for p in parts)


def _plan(
    request: Request | None, entries: list[dict[str, Any]], seen: dict[str, str], boot: bool, machines: Machines
) -> list[dict[str, Any]]:
    try:
        rows = _list(request) if request else []
    except _WALK_FAILS as e:  # Docker still settling: the machines still start in their turn
        logger.warning("[Start order] Docker's list of apps could not be read: %s", e)
        request, rows = None, []
    plan = []
    for e in entries:
        if e["kind"] == "app" and request is not None:
            try:
                parts, fresh = _app_parts(request, rows, e["name"], seen)
            except _WALK_FAILS as err:
                logger.warning("[Start order] %s could not be looked at: %s", e["name"], err)
                parts, fresh = [], False
        elif e["kind"] == "vm":
            parts, fresh = [], boot and not machines.running(e["name"]) and machines.wants_start(e["name"])
        else:
            parts, fresh = [], False
        plan.append({"entry": e, "parts": parts, "fresh": fresh})
    return plan


def walk(
    request: Request | None,
    machines: Machines | None = None,
    boot: bool = False,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], Any] = time.sleep,
) -> dict[str, list[str]]:
    """One walk down the list: {"restarted": apps, "started": machines}. `request` None means
    Docker does not answer: the machines still start in their order."""
    entries = load()
    machines = machines or Machines()
    if not entries:
        return {"restarted": [], "started": []}
    seen = _load_seen()
    plan = _plan(request, entries, seen, boot, machines)
    last = max((i for i, p in enumerate(plan) if p["fresh"]), default=-1)
    restarted: list[str] = []
    started: list[str] = []
    ready_at = 0.0
    for item in plan[: last + 1]:
        e = item["entry"]
        try:  # one entry that fails (Docker flapping, a reset socket) never stops the ones below
            moment = _turn(item, request, machines, boot, ready_at, restarted, started, clock, sleep)
        except _WALK_FAILS as err:
            logger.warning("[Start order] %s: its turn failed (%s); the walk goes on", e["name"], err)
            moment = 0.0
        ready_at = max(ready_at, moment)
    if request is not None:
        try:
            _save_seen(_now_seen(request, entries))
        except _WALK_FAILS as err:
            logger.warning("[Start order] What runs now could not be noted: %s", err)
    _tell(restarted)
    return {"restarted": restarted, "started": started}


def _turn(
    item: dict[str, Any],
    request: Request | None,
    machines: Machines,
    boot: bool,
    ready_at: float,
    restarted: list[str],
    started: list[str],
    clock: Callable[[], float],
    sleep: Callable[[float], Any],
) -> float:
    """One entry's turn; the moment it was ready (0 when there is nothing to wait for)."""
    e, parts = item["entry"], item["parts"]
    if e["kind"] == "vm":
        moment = _vm_turn(machines, e, boot, clock, sleep)
        started += [e["name"]] if moment else []
        return moment
    if not parts or request is None:
        return 0.0
    early = min(ts(p["started"]) for p in parts)
    if item["fresh"] and ready_at and early < ready_at and _restart(request, parts):
        restarted.append(e["name"])
        logger.info("[Start order] %s started before what it waits for was ready; restarted", e["name"])
    return _wait_app(request, [p["id"] for p in parts], e, clock, sleep)


def _tell(restarted: list[str]) -> None:
    if not restarted:
        return
    from backend.state import add_event, event_text

    apps = ", ".join(restarted)
    add_event(
        "info",
        "Apps restarted in their order",
        f"After the start, these apps were restarted once what they wait for was ready: {apps}.",
        event_text("start_order_restarted", apps=apps),
    )


def _docker_or_none(sleep: Callable[[float], Any], waited: float = 0.0) -> Request | None:
    """Docker's request function once Docker answers; None after WAIT_FOR_DOCKER."""
    from backend.services.container_mutator import docker_request

    while True:
        try:
            _list(docker_request)
            return docker_request
        except (OSError, RuntimeError) as e:
            if waited >= WAIT_FOR_DOCKER:
                logger.warning("[Start order] Docker did not answer: %s", e)
                return None
            sleep(5.0)
            waited += 5.0


def keep_watching(start_vm: Callable[[str], str] | None = None, sleep: Callable[[float], Any] = time.sleep) -> None:
    """The walk after Kiboto's own start (machines in the list start at their turn, Docker is
    waited for), then a light look every TICK_SECS for apps Docker started again (a Docker restart
    while Kiboto ran); with an empty list it only sleeps."""
    machines = Machines(start_vm)
    while True:
        boot = not _BOOT["done"]
        try:
            _one_walk(machines, boot, sleep)
        except (*_WALK_FAILS, sqlite3.Error) as e:
            logger.warning("[Start order] The walk stopped: %s", e)
        finally:
            _BOOT["done"] = True
        sleep(TICK_SECS)


def _one_walk(machines: Machines, boot: bool, sleep: Callable[[float], Any]) -> None:
    entries = load()
    if not entries:
        return
    apps = any(e["kind"] == "app" for e in entries)
    request = _docker_or_none(sleep, 0.0 if boot else WAIT_FOR_DOCKER) if apps else None
    walk(request, machines, boot=boot)
