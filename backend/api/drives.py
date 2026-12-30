"""Drive Health: every drive's verdict in one call (the app's first page).

Each drive is read the way the S.M.A.R.T. detail reads it, never waking a sleeping one (a
sleeping drive is judged on its stored history). Drives are read side by side, so the page
takes as long as the slowest drive, not the sum of all of them.

Opening the window should feel instant: when every drive has a reading from the last
STALE_SECS (the SMART poller takes one every 30 minutes), the list is answered from those
readings at once, marked "stale", and a fresh read starts in the background; the window
then asks again with refresh=1, which joins that read instead of starting another.
"""

import asyncio
import re
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import require_scope
from backend.hardware.disks import DRIVE_NAME_RE, _discover_disks, cached_smart_detail, read_smart_detail
from backend.state import Z_STATE

router = APIRouter(tags=["Drive Health"])

# A reading this young is shown as current. It was 30 seconds while the open window asks every
# 60: every poll then started a fresh read of every awake drive (three smartctl runs per SATA
# drive), for as long as the window stayed open, also in a background tab (SET-09). The SMART
# poller takes a reading every 30 minutes; "Refresh" on the page still reads at once.
CACHE_SECS = 30 * 60
STALE_SECS = 2 * 3600  # a reading this young is shown at once while a fresh one is taken
MAX_PARALLEL = 4
ORDER = {"now": 0, "soon": 1, "watch": 2, "unknown": 3, "ok": 4}
HISTORY_MAX_DAYS = 90  # smart_history keeps 90 days
DAILY_MAX_DAYS = 365  # longer than that, the daily summary (smart_daily, kept 400 days) answers
_inflight: dict[str, Any] = {"task": None}


def _summary(disk: dict[str, Any], detail: dict[str, Any]) -> dict[str, Any]:
    health = detail.get("drive_health") or {}
    dev = disk.get("dev") or detail.get("dev")
    with Z_STATE.lock:
        active = (Z_STATE.active_smart_tests or {}).get(dev)
    model = detail.get("model") if not detail.get("is_standby") else None
    serial = detail.get("serial") if not detail.get("is_standby") else None
    return {
        "dev": dev,
        "model": model or disk.get("model") or "",
        "serial": serial or disk.get("serial") or "",
        "role": disk.get("role") or "",
        "transport": disk.get("transport") or ("nvme" if str(dev).startswith("nvme") else ""),
        "asleep": bool(detail.get("is_standby")),
        "temp": detail.get("temp"),
        "power_on_hours": detail.get("power_on_hours") if not detail.get("is_standby") else None,
        "capacity_bytes": (health.get("identity") or {}).get("capacity_bytes") or disk.get("size_bytes"),
        "kind": _kind(dev, disk, health, bool(detail.get("is_standby"))),
        "verdict": health.get("verdict", "unknown"),
        "label": health.get("label", "Not read yet"),
        "label_key": health.get("label_key", "unknown"),
        "summary": health.get("summary", ""),
        "summary_key": health.get("summary_key", ""),
        "summary_params": health.get("summary_params") or {},
        "findings": health.get("findings", []),
        "from_history": bool(health.get("from_history")),
        "reading_ts": health.get("reading_ts"),
        "active_test": active,
        "error": detail.get("error"),
        **({"no_self_test": True} if health.get("no_self_test") else {}),  # a virtual machine's disk
        **_record(health, dev, serial or disk.get("serial") or ""),
    }


def _kind(dev: Any, disk: dict[str, Any], health: dict[str, Any], asleep: bool) -> str:
    """hdd, ssd or nvme for the page's words ("8 TB hard drive"), or "" when not known: NVMe by its
    name or link, else the spin speed of its last awake reading; only a spinning drive sleeps."""
    ident = health.get("identity") or {}
    if str(dev or "").startswith("nvme") or "nvme" in (disk.get("transport"), ident.get("protocol")):
        return "nvme"
    rpm = ident.get("rotation_rpm")
    if isinstance(rpm, int):
        return "hdd" if rpm > 0 else "ssd"
    return "hdd" if asleep else ""


def _record(health: dict[str, Any], dev: Any, serial: str) -> dict[str, Any]:
    """The score, fleet risk, model note, forecast, spin churn, PCIe link, signals and warranty
    of a drive's record; signals, PCIe link and warranty read fresh (zero-wake)."""
    from backend import drive_record
    from backend.drive_notes import warranty_for
    from backend.hardware.drive_signals import signals_for

    dev_s = str(dev or "")
    pcie_link = health.get("pcie_link")
    if pcie_link is None and dev_s.startswith("nvme"):
        pcie_link = drive_record.pcie_link_for(dev_s)
    return {
        "score": health.get("score"),
        "score_reasons": health.get("score_reasons") or [],
        "risk": health.get("risk"),
        "model_note": health.get("model_note"),
        "forecast": health.get("forecast"),
        "spin_churn": health.get("spin_churn"),
        "pcie_link": pcie_link,
        "signals": signals_for(dev_s) if dev_s else health.get("signals"),
        "warranty": warranty_for(serial) if serial else health.get("warranty"),
        "trends": health.get("trends") or [],
    }


def _page(disks: list[dict[str, Any]], details: Sequence[dict[str, Any] | None], stale: bool = False) -> dict[str, Any]:
    out = [_summary(d, det or {}) for d, det in zip(disks, details, strict=True)]
    from backend.services import drive_registry

    drive_registry.note_present(out)
    out.sort(key=lambda r: (ORDER.get(r["verdict"], 3), r["dev"]))
    counts: dict[str, int] = {}
    for r in out:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    return {
        "drives": out,
        "counts": counts,
        "checked_at": time.time(),
        "stale": stale,
        "limits": _limits(),
        "intervals": _intervals(),
    }


def _limits() -> dict[str, list[int]]:
    """The (warning, too hot) levels per kind of drive (hard drives, SATA SSDs, NVMe), as the
    verdicts, alerts and fans use them; a drive given its own limit on its page uses that instead."""
    from backend.drive_health import usual_limits

    return {kind: list(usual_limits(kind)) for kind in ("hdd", "ssd", "nvme")}


def _intervals() -> dict[str, float]:
    """How often an awake drive is read (seconds), as Drive health's settings say it: not a choice
    there, because the fans follow these readings; an idle hard drive is read less so it can sleep."""
    from backend import config

    return {
        "hdd": float(config.SMART_POLL_INTERVAL_HDD),
        "nvme": float(config.SMART_POLL_INTERVAL_NVME),
        "idle": float(config.SMART_IDLE_POLL) if getattr(config, "SMART_IDLE_ADAPTIVE", True) else 0.0,
    }


def _disks() -> list[dict[str, Any]]:
    return [d for d in _discover_disks() if d.get("dev")]


def _read_one(dev: str, max_age: float) -> dict[str, Any]:
    return read_smart_detail(dev, False, max_age)  # an unreadable drive comes back as {"error": ...}


def _read_all(max_age: float = 0.0) -> dict[str, Any]:
    disks = _disks()
    if not disks:
        return _page([], [])
    with ThreadPoolExecutor(max_workers=min(MAX_PARALLEL, len(disks)), thread_name_prefix="DriveHealth") as pool:
        details = list(pool.map(lambda d: _read_one(d["dev"], max_age), disks))
    return _page(disks, details)


def _from_readings(max_age: float) -> dict[str, Any] | None:
    """The page from readings at most max_age old, or None when any drive has none."""
    disks = _disks()
    details = [cached_smart_detail(d["dev"], max_age) for d in disks]
    if not disks or any(det is None for det in details):
        return None
    return _page(disks, details)


def _start_fresh() -> "asyncio.Future[dict[str, Any]]":
    """The fresh read running now on this event loop, or a new one."""
    task = _inflight["task"]
    if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
        task = asyncio.ensure_future(asyncio.to_thread(_read_all, 0.0))
        _inflight["task"] = task
    return task


async def _fresh() -> dict[str, Any]:
    """One fresh read at a time: a second caller joins the read already running."""
    return await asyncio.shield(_start_fresh())


@router.get("/drives/health", dependencies=[Depends(require_scope("storage:read", "system:view"))])
async def drives_health(refresh: bool = False) -> dict[str, Any]:
    """Every drive with its verdict, reason and what to do; worst first. Never wakes a drive."""
    if refresh:
        return await _fresh()
    current = await asyncio.to_thread(_from_readings, CACHE_SECS)
    if current is not None:
        return current
    older = await asyncio.to_thread(_from_readings, STALE_SECS)
    if older is not None:
        _start_fresh()
        older["stale"] = True
        return older
    return await asyncio.to_thread(_read_all, CACHE_SECS)


@router.get("/drives/history", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def drive_history(dev: str, days: int = 30) -> dict[str, Any]:
    """A drive's temperature and error counters over time, and its age and wear outlook, from the
    stored readings: a sleeping drive is not touched (Drive Health revamp)."""
    from backend.db import get_smart_history_samples
    from backend.services import drive_health

    dev = dev.removeprefix("/dev/")
    if not DRIVE_NAME_RE.fullmatch(dev):  # virtio disks (vda) too; never a partition
        raise HTTPException(status_code=400, detail="Invalid device parameter.")
    days = max(1, min(int(days), DAILY_MAX_DAYS))
    if days > HISTORY_MAX_DAYS:  # a year: one row a day, the error counters from the full 90 days
        from backend.db import get_smart_daily
        from backend.drive_health import daily_view

        recent = get_smart_history_samples(dev, days=HISTORY_MAX_DAYS, bucket_secs=HISTORY_MAX_DAYS * 86400 // 120)
        return {
            "dev": dev,
            "days": days,
            "history": daily_view(get_smart_daily(dev, days), drive_health.history_view(recent)),
            "life": drive_health.life_outlook(recent),
        }
    samples = get_smart_history_samples(dev, days=days, bucket_secs=max(3600, days * 86400 // 120))
    return {
        "dev": dev,
        "days": days,
        "history": drive_health.history_view(samples),
        "life": drive_health.life_outlook(samples),
    }


DEV_RE = DRIVE_NAME_RE
# a kernel name that is not a whole drive: a partition (vdb1, sda2, nvme0n1p1) or a name cut short or
# too long (vd, vdaaa). The history refused them; the timeline took them for a serial number.
NOT_A_DRIVE_RE = re.compile(r"(x?vd|sd)[a-z]*[0-9]*|nvme[0-9]+(n[0-9]+(p[0-9]+)?)?")


def _dev_and_serial(key: str) -> tuple[str | None, str]:
    """A drive's kernel name and serial from either one (the drive must be present for a dev)."""
    from backend.hardware.disks import drive_serials_by_dev
    from backend.services.drive_notes import SERIAL_RE

    key = key.strip().removeprefix("/dev/")
    by_dev = drive_serials_by_dev()
    if DEV_RE.fullmatch(key):
        return key, by_dev.get(key, "")
    if not SERIAL_RE.match(key) or NOT_A_DRIVE_RE.fullmatch(key):
        raise HTTPException(status_code=400, detail="Invalid drive.")
    dev = next((d for d, s in by_dev.items() if s.strip().upper() == key.upper()), None)
    return dev, key


@router.get("/drives/{key}/timeline", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def drive_timeline(key: str, days: int = 90) -> dict[str, Any]:
    """A drive's story, newest first: verdict changes, first errors, self-tests, firmware and
    device-name changes, hot days and the owner's dates. `key` is its serial number (or its
    kernel name while it is in the box). From stored records only: no drive is woken."""
    from backend import drive_timeline as timeline

    dev, serial = _dev_and_serial(key)
    days = max(1, min(int(days), HISTORY_MAX_DAYS))
    events = timeline.build(serial, dev, days)
    if serial:  # the drive's finished new-drive checks (their certificates) belong on it too
        from backend.services import drive_burn_in, spare_copy

        since = time.time() - days * 86400
        events += [e for e in drive_burn_in.timeline_events(str(serial)) if e["ts"] >= since]
        events += [e for e in spare_copy.timeline_events(str(serial)) if e["ts"] >= since]  # copies to a spare
        events.sort(key=lambda e: -e["ts"])
    return {"serial": serial, "dev": dev, "days": days, "events": events}


class DriveNotes(BaseModel):
    serial: str = Field(min_length=1, max_length=64)
    bought: str = Field(default="", max_length=10)
    warranty_until: str = Field(default="", max_length=10)
    note: str = Field(default="", max_length=1000)
    temp_limit: int | None = Field(default=None, ge=30, le=90)


class DriveAck(BaseModel):
    serial: str = Field(min_length=1, max_length=64)
    code: str = Field(min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)
    severity: str = Field(max_length=10)
    title: str = Field(default="", max_length=300)


class DriveAckForget(BaseModel):
    serial: str = Field(min_length=1, max_length=64)
    code: str = Field(min_length=1, max_length=64)


@router.post("/drives/acks", dependencies=[Depends(require_scope("storage:write", "storage:admin"))])
def acknowledge_finding(req: DriveAck) -> dict[str, Any]:
    """Marks a finding as known: it stops setting the drive's verdict (and its alerts) until its
    numbers change. Findings that say replace now can't be acknowledged."""
    from backend.services import drive_acks
    from backend.services.drive_notes import BadNotes

    try:
        fp = drive_acks.acknowledge(req.serial, req.code, req.params, req.severity, req.title)
    except BadNotes as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {"fingerprint": fp}


@router.post("/drives/acks/forget", dependencies=[Depends(require_scope("storage:write", "storage:admin"))])
def forget_acknowledgement(req: DriveAckForget) -> dict[str, Any]:
    """Shows an acknowledged finding again, and lets it set the verdict."""
    from backend.services import drive_acks

    return {"forgotten": drive_acks.forget(req.serial, req.code)}


@router.get("/drives/notes", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def drive_notes() -> dict[str, Any]:
    """When each drive was bought, until when its warranty runs and a note, by serial number."""
    from backend.services import drive_notes as notes

    return {"notes": notes.all_notes()}


@router.put("/drives/notes", dependencies=[Depends(require_scope("storage:write", "storage:admin"))])
def save_drive_notes(req: DriveNotes) -> dict[str, Any]:
    """Stores a drive's purchase date, warranty end and note; all empty removes them."""
    from backend.services import drive_notes as notes

    try:
        saved = notes.save(req.serial, req.bought, req.warranty_until, req.note, req.temp_limit)
    except notes.BadNotes as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {"serial": req.serial.strip(), "notes": saved}


class DriveForget(BaseModel):
    serial: str = Field(min_length=1, max_length=64)


@router.get("/drives/retired", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def drives_taken_out() -> dict[str, Any]:
    """Drives seen before that aren't in the box now: model, size, last verdict, when last seen."""
    from backend.services import drive_registry

    present = [d.get("serial") or "" for d in _disks()]
    return {"drives": drive_registry.taken_out(present)}


@router.post("/drives/retired/forget", dependencies=[Depends(require_scope("storage:write", "storage:admin"))])
def forget_taken_out(req: DriveForget) -> dict[str, Any]:
    """Drops the record of a drive that was taken out."""
    from backend.services import drive_registry

    return {"forgotten": drive_registry.forget(req.serial)}


@router.get("/drives/attributes", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def drive_attributes(serial: str, days: int = 30) -> dict[str, Any]:
    """Every S.M.A.R.T. value of a drive over time, from the stored readings (no drive is woken)."""
    from backend.db import get_smart_attribute_history
    from backend.services.drive_notes import SERIAL_RE

    serial = serial.strip()
    if not SERIAL_RE.match(serial):
        raise HTTPException(status_code=400, detail="Invalid serial number.")
    days = max(1, min(int(days), 90))
    return {"serial": serial, "days": days, "attributes": get_smart_attribute_history(serial, days)}


class DriveStrictness(BaseModel):
    mode: Literal["home", "careful"]


@router.get("/drives/strictness", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def drive_strictness() -> dict[str, Any]:
    """How strict Drive Health is for the whole machine: "home" (the usual thresholds) or
    "careful" (earlier warnings; docs/STORAGE.md says what changes)."""
    from backend import drive_strictness as strictness

    return {"mode": strictness.mode()}


@router.put("/drives/strictness", dependencies=[Depends(require_scope("storage:admin"))])
def save_drive_strictness(req: DriveStrictness) -> dict[str, Any]:
    """Sets how strict Drive Health is. The kept readings are dropped, so the next opening judges
    every drive again: awake ones are read, a sleeping one is judged on its stored history."""
    from backend import drive_strictness as strictness
    from backend.hardware.disks import forget_smart_detail

    saved = strictness.set_mode(req.mode)
    for d in _disks():
        forget_smart_detail(str(d["dev"]))
    return {"mode": saved}


class SsdLimits(BaseModel):
    life_warn_pct: int = Field(ge=10, le=50, description="Warn once an SSD has this much of its life left (%).")
    written_tb_warn: int | None = Field(
        default=None, ge=1, le=100_000, description="Warn once an SSD has written this many TB; null: off."
    )


class SsdLimitsView(SsdLimits):
    defaults: SsdLimits = Field(description="What Drive Health uses when nothing is saved.")


def _ssd_limits_view(saved: dict[str, Any]) -> SsdLimitsView:
    from backend import drive_wear_limits

    return SsdLimitsView(**saved, defaults=SsdLimits(**drive_wear_limits.DEFAULTS))


@router.get(
    "/drives/ssd-limits",
    response_model=SsdLimitsView,
    dependencies=[Depends(require_scope("storage:read", "system:view"))],
)
def drive_ssd_limits() -> SsdLimitsView:
    """The SSD limits Drive Health warns at, for the whole machine: life left (%) and data
    written (TB, off unless set). Nothing is read from a drive."""
    from backend import drive_wear_limits

    return _ssd_limits_view(drive_wear_limits.limits())


@router.put("/drives/ssd-limits", response_model=SsdLimitsView, dependencies=[Depends(require_scope("storage:admin"))])
def save_drive_ssd_limits(req: SsdLimits) -> SsdLimitsView:
    """Sets the SSD limits. The kept readings are dropped, so the next opening judges every drive
    again (a sleeping drive on its stored history, never woken)."""
    from backend import drive_wear_limits
    from backend.hardware.disks import forget_smart_detail

    try:
        saved = drive_wear_limits.save(req.life_warn_pct, req.written_tb_warn)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    for d in _disks():
        forget_smart_detail(str(d["dev"]))
    return _ssd_limits_view(saved)


TempKind = Literal["hdd", "ssd", "nvme"]


class TempLimit(BaseModel):
    kind: TempKind = Field(description="hdd: hard drives, ssd: SATA SSDs, nvme: NVMe drives.")
    warn: int | None = Field(
        default=None, ge=30, le=89, description="Warning level, °C; null with hot: the usual pair."
    )
    hot: int | None = Field(default=None, ge=31, le=90, description="Too hot (fans at full speed), °C.")


class TempLimitsView(BaseModel):
    limits: dict[str, list[int]] = Field(description="(warning, too hot) per kind, as used now.")
    usual: dict[str, list[int]] = Field(description="The pair each kind uses when nothing is saved.")
    saved: list[str] = Field(description="The kinds with a pair of their own.")
    hot_max: dict[str, int] = Field(description="The highest “too hot” each kind may have (fan safety).")


def _temp_view() -> TempLimitsView:
    from backend import drive_temp_limits
    from backend.drive_health import today_limits

    kinds = drive_temp_limits.KINDS
    return TempLimitsView(
        limits=_limits(),
        usual={k: list(today_limits(k)) for k in kinds},
        saved=sorted(drive_temp_limits.saved()),
        hot_max=dict(drive_temp_limits.HOT_MAX),
    )


@router.get(
    "/drives/temp-limits",
    response_model=TempLimitsView,
    dependencies=[Depends(require_scope("storage:read", "system:view"))],
)
def drive_temp_limits_view() -> TempLimitsView:
    """The temperature limits per kind of drive (warning and too hot) and their usual values."""
    return _temp_view()


@router.put(
    "/drives/temp-limits", response_model=TempLimitsView, dependencies=[Depends(require_scope("storage:admin"))]
)
def save_drive_temp_limits(req: TempLimit) -> TempLimitsView:
    """Sets one kind's pair (both null: back to the usual pair). The verdicts, the alerts and the
    fans use it from their next reading; the kept readings are dropped so the page judges again."""
    from backend import drive_temp_limits
    from backend.hardware.disks import forget_smart_detail

    try:
        if req.warn is None and req.hot is None:
            drive_temp_limits.forget(req.kind)
        else:
            drive_temp_limits.save(req.kind, req.warn, req.hot)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    for d in _disks():
        forget_smart_detail(str(d["dev"]))
    return _temp_view()


class ReportExample(BaseModel):
    title: str
    message: str


@router.get(
    "/drives/report-example",
    response_model=ReportExample,
    dependencies=[Depends(require_scope("system:config", "storage:admin"))],
)
def drive_report_example() -> ReportExample:
    """The monthly drive report as it would be sent now, to look at before turning it on. Built
    from stored records only: nothing is sent and no drive is woken."""
    from backend.services import drive_digest

    title, message = drive_digest.report()
    return ReportExample(title=title, message=message)
