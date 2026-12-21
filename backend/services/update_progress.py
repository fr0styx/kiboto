"""How far an app update is, said in the Jobs centre.

The copy kept before an update is counted in bytes written of the folders' total ("Keeping a copy
of sonarr, dozzle: 1.2 of 6.5 GB"); the total comes from a short walk of those folders, never from
a sleeping drive (then the detail says so instead of a number). The job's bar is made of slices,
one per app, weighted by the size of its copy plus a fixed part for pulling, recreating and checking
it; an app's own steps move only inside its slice, so the bar never goes back. While a parity check,
a drive rebuild or another storage check runs, the detail adds that it takes longer.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

STEP_BYTES = 1 << 30  # pulling, recreating and checking an app weighs as much as copying 1 GiB
WALK_SECONDS = 10.0  # the walk that finds the copy's total, all folders together
TELL_EVERY = 0.5  # seconds between two progress lines while bytes are written
SLOW_EVERY = 30.0  # seconds between two looks at the storage
UPDATE_SHARE = 0.8  # of an app's steps after the copy: its parts' updates, then the health check
_FAILS = (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError)

SLOW = {
    "parity": ("jobs.d.slow_parity", "A parity check is running, so this takes longer."),
    "rebuild": ("jobs.d.slow_rebuild", "A drive is being rebuilt, so this takes longer."),
    "check": ("jobs.d.slow_check", "A storage check is running, so this takes longer."),
}


def storage_slow() -> str:
    """ "rebuild", "parity" or "check" while the storage is busy with one (Unraid's parity check or
    rebuild, a pool's scrub or resilver elsewhere), else "". Nothing is woken to find out."""
    from backend.hardware.pal.base import PlatformType
    from backend.hardware.pal_storage import get_storage_platform

    try:
        adapter = get_storage_platform()
        if adapter.get_platform_type() == PlatformType.UNRAID:
            from backend.hardware.unraid import read_unraid_status

            pc = (read_unraid_status() or {}).get("parity_check") or {}
            if not pc.get("active"):
                return ""
            return "rebuild" if str(pc.get("action") or "").lower().startswith("recon") else "parity"
        return "check" if adapter.is_storage_busy() else ""
    except _FAILS as e:
        logger.debug("[Apps] Could not tell whether the storage is busy: %s", e)
        return ""


def fmt_bytes(n: int) -> str:
    """1.2 GB, as the English line says it (the page formats the *_bytes values itself)."""
    size = float(max(0, n))
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"  # pragma: no cover - the loop returns at GB


class Bar:
    """One job's percent, made of slices (one per app, weighted). It never goes back."""

    def __init__(self, job_id: str, weights: list[float] | None = None, slow: Callable[[], str] = storage_slow):
        widths = [max(0.0, float(w)) for w in (weights or [1.0])]
        if not sum(widths):
            widths = [1.0] * len(widths)
        total = sum(widths)
        self.job_id = job_id
        # A batch uses one job even while working on an individual Compose service.
        self.current_app = ""
        self.percent = 0.0
        self._slices: list[tuple[float, float]] = []
        start = 0.0
        for w in widths:
            self._slices.append((start, w / total))
            start += w / total
        self._slow_fn = slow
        self._slow = ""
        self._slow_at = -SLOW_EVERY

    def part(self, i: int) -> Slice:
        start, width = self._slices[min(max(0, i), len(self._slices) - 1)]
        return Slice(self, start, width)

    def slow(self) -> str:
        now = time.monotonic()
        if now - self._slow_at >= SLOW_EVERY:
            self._slow, self._slow_at = self._slow_fn(), now
        return self._slow

    def move(self, frac: float) -> float:
        self.percent = max(self.percent, min(100.0, 100.0 * frac))
        return self.percent


class Slice:
    """A part of a job's bar: 0..1 inside it maps to its place on the whole bar."""

    def __init__(self, bar: Bar, start: float, width: float):
        self.bar, self.start, self.width = bar, start, width

    def sub(self, at: float, width: float) -> Slice:
        return Slice(self.bar, self.start + self.width * at, self.width * width)

    def say(self, frac: float | None, detail: str, key: str, params: dict[str, Any] | None = None) -> None:
        """The job's detail line (English, its key and values) and, when `frac` is given, how far
        this slice is; a parity check or rebuild running is named beside it."""
        from backend.services.jobs import job_manager

        values = dict(params or {})
        if self.bar.current_app:
            values["update_app"] = self.bar.current_app
        why = self.bar.slow()
        if why:
            values["slow_id"], values["slow"] = SLOW[why]
        fields: dict[str, Any] = {"detail": detail, "detail_id": key, "detail_params": values}
        if frac is not None:
            fields["percent"] = self.bar.move(self.start + self.width * min(1.0, max(0.0, frac)))
        job_manager.update(self.bar.job_id, **fields)


def measure(
    folders: list[str],
    asleep: Callable[[str], bool] | None = None,
    size: Callable[[str, float], tuple[int, bool]] | None = None,
) -> tuple[int | None, str]:
    """(bytes, "") of the folders together; (None, "asleep") when one is on a sleeping drive (it is
    not walked), (None, "long") when the walk ran out of time."""
    from backend.services import app_storage

    asleep = asleep or app_storage._asleep
    size = size or app_storage.folder_size
    deadline = time.monotonic() + WALK_SECONDS
    total = 0
    for folder in folders:
        if os.path.isfile(folder):
            total += os.path.getsize(folder)
            continue
        if asleep(folder):
            return None, "asleep"
        got, complete = size(folder, deadline)
        if not complete:
            return None, "long"
        total += got
    return total, ""


class CopyMeter:
    """Counts the copy made before an update and says it on its app's slice of the job's bar: the
    copy takes as big a share of the slice as its bytes weigh against STEP_BYTES."""

    def __init__(self, whole: Slice, measure_fn: Callable[[list[str]], tuple[int | None, str]] = measure):
        self.whole = whole
        self.where = whole.sub(0.0, 0.0)
        self.share = 0.0
        self._measure = measure_fn
        self.names: list[str] = []
        self.total: int | None = None
        self.why = ""
        self.done = 0
        self._told = 0.0

    def start(self, names: list[str], folders: list[str]) -> None:
        self.names = [n for n in names if n]
        self.total, self.why = self._measure(folders)
        self.share = self.total / (self.total + STEP_BYTES) if self.total else 0.0
        self.where = self.whole.sub(0.0, self.share)
        self.done = 0
        self._tell()

    def add(self, n: int) -> None:
        self.done += max(0, int(n))
        if time.monotonic() - self._told >= TELL_EVERY:
            self._tell()

    def _tell(self) -> None:
        self._told = time.monotonic()
        names = ", ".join(self.names)
        params: dict[str, Any] = {"names": names, "done": fmt_bytes(self.done), "done_bytes": self.done}
        if self.total:
            params.update(total=fmt_bytes(self.total), total_bytes=self.total)
            text = f"Keeping a copy of {names}: {params['done']} of {params['total']}"
            self.where.say(min(1.0, self.done / self.total), text, "jobs.d.app_copy_of", params)
        elif self.why == "asleep":
            text = (
                f"Keeping a copy of {names}: {params['done']} so far (a drive is asleep, so the total was not measured)"
            )
            self.where.say(None, text, "jobs.d.app_copy_asleep", params)
        else:
            self.where.say(None, f"Keeping a copy of {names}: {params['done']} so far", "jobs.d.app_copy_sofar", params)


def copy_weights(apps: list[list[str]]) -> list[float]:
    """Each app's slice of an "Update all" bar: the size of its parts' data as last measured (the
    Apps space measurement; nothing is read from the drives) plus STEP_BYTES."""
    from backend.services import app_storage

    known = (app_storage.last() or {}).get("apps") or {}
    return [float(STEP_BYTES + sum(int((known.get(n) or {}).get("data_bytes") or 0) for n in names)) for names in apps]


class AppSteps:
    """One app's update on its slice of the job's bar: the copy first (CopyMeter), then each part's
    update, then the health check. Without a slice (an update outside a job) it says nothing."""

    def __init__(self, where: Slice | None):
        self.where = where
        self.meter = CopyMeter(where) if where else None
        self._part = (0, 1)  # which part is being updated, of how many
        self._name = ""
        self._image = ""
        self._parts: dict[str, dict[str, Any]] = {}

    def begin(self, parts: list[str]) -> None:
        self._parts = {name: {"state": "waiting"} for name in parts}

    def _snapshot(self) -> dict[str, Any]:
        # Replace each entry on transition so earlier samples never change under a reader.
        return {"update_parts": self._parts.copy()} if self._parts else {}

    def download(self, names: list[str], image: str, state: str, size: int) -> None:
        """A shared image can serve several rows. Worker reports are serialized by the caller."""
        for name in names:
            self._parts[name] = {"state": state, "bytes": size}
        rest = self._rest()
        if rest:
            active = [n for n, p in self._parts.items() if p["state"] == "pulling"]
            if active:
                which = ", ".join(active) if len(self._parts) > 1 else image
                ready = sum(p["state"] == "ready" for p in self._parts.values())
                i, count = self._part
                frac = UPDATE_SHARE * ((i + 0.1) / count if self._name else 0.1 + 0.4 * ready / len(self._parts))
                rest.say(frac, f"Getting {which}", "jobs.d.apply_getting", {"image": which, **self._snapshot()})

    def applied(self, name: str, running: bool) -> None:
        self._parts[name] = {"state": "started" if running else "checked"}

    def verifying(self, name: str) -> None:
        self._parts[name] = {"state": "checking"}

    def checks(self, states: dict[str, dict[str, Any]]) -> None:
        """A timed watch belongs only to a part without a Docker health check."""
        self._parts.update(states)
        pending = [p for p in states.values() if p["state"] == "checking"]
        if pending and all("duration" in p for p in pending):
            self.checking(pending[0]["elapsed"], pending[0]["duration"])
        else:
            self.checking()

    def _rest(self) -> Slice | None:
        if not self.where or not self.meter:
            return None
        return self.where.sub(self.meter.share, 1.0 - self.meter.share)

    def copying(self) -> None:
        if self.where:
            self.where.say(0.0, "Keeping a copy first", "jobs.d.app_copy_first", {})

    def updating(self, i: int, count: int, name: str) -> None:
        self._part = (i, max(1, count))
        self._name = name
        rest = self._rest()
        if rest:
            rest.say(
                UPDATE_SHARE * i / max(1, count),
                f"Updating {name}",
                "jobs.d.app_updating",
                {"name": name, **self._snapshot()},
            )

    def step(self, kind: str, value: str) -> None:
        """A step inside a part's update (docker_updates.STEP): getting its new version, then
        making it again and starting it."""
        rest = self._rest()
        i, count = self._part
        if not rest:
            return
        if kind == "getting":
            self._image = value
            self.download([self._name], value, "pulling", 0)
        elif kind == "downloaded":
            self.download([self._name], self._image, "pulling", int(value))
        elif kind == "restarting":
            self._parts[self._name] = {"state": "restarting"}
            rest.say(
                UPDATE_SHARE * (i + 0.6) / count,
                f"Restarting {value}…",
                "appact.restart_doing",
                {"name": value, **self._snapshot()},
            )

    def restoring(self) -> None:
        if self.where:
            self.where.say(None, "Restoring the previous version", "jobs.d.app_restoring")

    def checking(self, elapsed: int = 0, duration: int = 0) -> None:
        rest = self._rest()
        if rest:
            watch = {"elapsed": elapsed, "duration": duration} if duration else {}
            if self._name and len(self._parts) == 1 and self._parts[self._name]["state"] != "checking":
                self.verifying(self._name)
            rest.say(UPDATE_SHARE, "Checking that it runs", "jobs.d.app_checking", {**watch, **self._snapshot()})
