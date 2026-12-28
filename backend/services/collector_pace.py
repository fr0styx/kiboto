"""How often the stats collector does a full round (hwidle-1).

The collector still looks every LOOK_S (2 s), but a look is cheap: the processor's temperature (one
sysfs read), the drives' readings the drive poller already keeps (never a drive read, so a sleeping
drive stays asleep) and a few values held in memory. A full round (fan control, the live numbers,
alerts, the front screen) runs on a look when one of these holds, else at least every STEADY_MAX_S:

- someone has a live page open or read /api/stats in the last STEADY_MAX_S (the numbers move every
  2 s for them, as before), or the front screen is lit while the box is busy (a copy, the processor
  or the network at work);
- something asked for it (a button, a setting, a page turn: ui_wake);
- a temperature rose since the last round: the processor by RISE_CPU_C (by any degree from
  WARM_CPU_C), a drive by any degree; a drive appeared, or its health changed;
- it is warm: the processor at hot_cpu_c() or more, a drive at HOT_DRIVE_C (NVMe HOT_NVME_C) or more;
- the fans are in a hurry: a critical temperature, the thermal watchdog, a spin-up pulse, a fan
  calibration, or fans handed back to the board; and once more when that ends;
- the UPS runs on battery;
- anything in Look.signals changed (the fan settings, the newest event, a card, the UPS, ...).

Where Kiboto drives the fans, a temperature it cannot trust never counts as steady: a processor or a
cooled, spinning drive without a reading (or with one too old to count), and a processor sensor that
has said exactly the same for FROZEN_S, mean a full round on every look.

So fan control reacts to a rise within one look, as it did, and a steady box does the whole round
five times less often. Falling temperatures wait for the next round: fans slow down at most
STEADY_MAX_S later, which only errs on the cool side.
"""

import time
from dataclasses import dataclass, field
from typing import Any

from backend.hardware import ups_state

LOOK_S = 2.0
STEADY_MAX_S = 10.0  # the hard maximum between two fan-control rounds
RISE_CPU_C = 2.0
WARM_CPU_C = 50.0  # the CPU fan's own curve starts here, with a step at 55 °C: from here any degree counts
RISE_DRIVE_C = 1.0
HOT_CPU_C = 60.0  # hot from here at the lowest, and where the processor reports no limit of its own
HOT_UNDER_CRITICAL_C = 20.0
HOT_DRIVE_C = 45.0
HOT_NVME_C = 60.0
FROZEN_S = 60.0
BUSY_CPU_PCT = 15.0
BUSY_NET_BYTES_S = 1024 * 1024


def hot_cpu_c() -> float:
    """Where the processor counts as hot: 20 °C under its critical level (fan_control), which follows the
    limit it reports itself. At a fixed 60 °C, a processor made for 105 or 110 °C that rests at 60 °C
    was hot for good: a full round every 2 s and a front screen that never settled, day and night."""
    from backend.services.fan_control import cpu_critical_c

    return max(HOT_CPU_C, cpu_critical_c() - HOT_UNDER_CRITICAL_C)


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Look:
    """What one look saw."""

    cpu: Any = None
    drives: dict[str, tuple[Any, str]] = field(default_factory=dict)  # (°C or None, health or "standby")
    driven: bool = False  # Kiboto sets this machine's fans
    woke: bool = False
    watched: bool = False
    urgent: bool = False
    signals: tuple = ()


class Pace:
    """Decides, look by look, whether the collector does a full round."""

    def __init__(self, clock=None) -> None:
        self.clock = clock or time.monotonic
        self.last_full: float | None = None
        self.cpu: float | None = None
        self.drives: dict[str, tuple[Any, str]] = {}
        self.cooled: set[str] = set()  # the drives the fans cool (not USB, not a virtual machine's)
        self.signals: tuple = ()
        self.hurry = False
        self._cpu_seen: float | None = None
        self._cpu_since = self.clock()

    def why_full(self, look: Look) -> str:
        """The reason for a full round now, or "" when this look is enough."""
        now = self.clock()
        cpu = _num(look.cpu)
        if cpu != self._cpu_seen:
            self._cpu_seen, self._cpu_since = cpu, now
        if self.last_full is None:
            return "first"
        if look.woke:
            return "asked"
        if look.watched:
            return "watched"
        if look.urgent or self.hurry:
            return "urgent"
        if now - self.last_full >= STEADY_MAX_S - 0.05:  # a look a hair early still counts
            return "due"
        if look.driven and self._blind(look, cpu, now):
            return "blind"
        if self._cpu_moved(cpu):
            return "cpu"
        if any(self._drive_moved(dev, t, health) for dev, (t, health) in look.drives.items()):
            return "drive"
        return "changed" if look.signals != self.signals else ""

    def _blind(self, look: Look, cpu: float | None, now: float) -> bool:
        """A temperature the fans follow is missing, or the processor's may be stuck."""
        if cpu is None or cpu <= 0 or now - self._cpu_since >= FROZEN_S:
            return True
        for dev in self.cooled:
            temp, health = look.drives.get(dev, (None, ""))  # not there: the poller has not read it yet
            if health != "standby" and (_num(temp) or 0.0) <= 0:
                return True
        return False

    def _cpu_moved(self, cpu: float | None) -> bool:
        if cpu is None or self.cpu is None:
            return cpu is not self.cpu  # lost, or back
        rise = cpu - self.cpu
        return cpu >= hot_cpu_c() or rise >= RISE_CPU_C or (rise > 0 and cpu >= WARM_CPU_C)

    def _drive_moved(self, dev: str, temp: Any, health: str) -> bool:
        if dev not in self.drives or health != self.drives[dev][1]:  # new, asleep, awake, or judged anew
            return True
        if health == "standby":  # it keeps the reading it went to sleep with
            return False
        t, before = _num(temp), _num(self.drives[dev][0])
        if t is None or before is None:
            return t is not before  # lost, or back
        return t >= (HOT_NVME_C if dev.startswith("nvme") else HOT_DRIVE_C) or t - before >= RISE_DRIVE_C

    def full_done(self, look: Look, cpu: Any, disks: list[dict[str, Any]], hurry: bool = False) -> None:
        """A round went through: `look` is what was seen just before it, `cpu` and `disks` what the fans
        were set by, `hurry` whether they are still in a hurry after it."""
        self.last_full = self.clock()
        self.cpu = _num(cpu)
        self.drives = dict(look.drives)
        self.signals = look.signals
        self.hurry = hurry
        self.cooled = {str(d.get("dev")) for d in disks if not d.get("usb") and not d.get("virtual")}


def urgent(state: Any, ups: Any = None, calibrating: bool = False) -> bool:
    """The fans are in a hurry, or the UPS runs on battery."""
    if (
        calibrating
        or getattr(state, "critical_temp_active", False)
        or getattr(state, "thermal_watchdog_engaged", False)
    ):
        return True
    if getattr(state, "fans_released", False) and not getattr(state, "fans_locked", False):
        return True  # the watchdog gave them to the board: Kiboto takes them back as soon as it can
    now = time.time()
    for zone in dict(getattr(state, "fan_state_tracker", {}) or {}).values():
        if isinstance(zone, dict) and now < float(zone.get("kickstart_until") or 0.0):
            return True
    return isinstance(ups, dict) and ups_state.power_state(ups.get("status")) == ups_state.ON_BATTERY


def busy(stats: dict | None) -> bool:
    """Something is going on (a copy, the processor or the network at work, or a hot processor), by the
    last round's numbers."""
    stats = stats or {}
    net, cpu = stats.get("net") or {}, stats.get("cpu") or {}
    return (
        bool((stats.get("copy_state") or {}).get("active"))
        or (_num(cpu.get("util")) or 0.0) >= BUSY_CPU_PCT
        or (_num(cpu.get("temp")) or 0.0) >= hot_cpu_c()
        or (_num(net.get("rx_bytes_sec")) or 0.0) + (_num(net.get("tx_bytes_sec")) or 0.0) >= BUSY_NET_BYTES_S
    )


_ASKED = {"at": float("-inf")}


def note_asked(now: float | None = None) -> None:
    """Someone read the live numbers (collect(): GET /api/stats): they stay fresh for a while."""
    _ASKED["at"] = time.monotonic() if now is None else now


def watched(state: Any, subscribers: int, now: float | None = None) -> bool:
    """Someone sees the numbers move: a live page, a recent reader, or a lit front screen on a busy box."""
    now = time.monotonic() if now is None else now
    if subscribers or now - _ASKED["at"] < STEADY_MAX_S:
        return True
    lit = bool(getattr(state, "lcd_renderer_active", False)) and not getattr(state, "lcd_blanked", False)
    return lit and busy(getattr(state, "cached_stats", None))
