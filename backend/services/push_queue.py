"""What waits for one phone (notifcv-b): pushes its push service did not take, kept per device.

A push goes out at once through the phone's push service (web_push.send). When that fails (the NAS
has no internet, the push service is down or says "later"), the message waits here, under the
device's id (web_push.device_id), until the Kiboto app on that phone checks in: its service worker
asks POST /api/push/check-in when the app opens and after every push, and shows what waited.
At most QUEUE_MAX per device; what is older than KEEP_S goes. Nothing here sends.
"""

import os
import time
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, json_locked, read_json

QUEUE_FILE = os.path.join(DATA_DIR, "push_queue.json")
QUEUE_MAX = 30
KEEP_S = 7 * 86400
FIELDS = ("id", "title", "body", "level", "url", "ts")


def _fresh(items: Any, now: float) -> list[dict[str, Any]]:
    return [i for i in items or [] if isinstance(i, dict) and now - float(i.get("ts") or 0) < KEEP_S]


@json_locked(lambda *a, **k: QUEUE_FILE)
def put(device: str, message: dict[str, Any], now: float | None = None) -> int:
    """Keeps a message for a device; the oldest go past QUEUE_MAX. How many wait for it now."""
    now = time.time() if now is None else now
    data = read_json(QUEUE_FILE, {}) or {}
    items = _fresh(data.get(device), now)
    items.append({k: message.get(k) for k in FIELDS})
    data[device] = items[-QUEUE_MAX:]
    atomic_write_json(QUEUE_FILE, data)
    return len(data[device])


@json_locked(lambda *a, **k: QUEUE_FILE)
def take(device: str, now: float | None = None) -> list[dict[str, Any]]:
    """What waits for a device, oldest first; it no longer waits."""
    now = time.time() if now is None else now
    data = read_json(QUEUE_FILE, {}) or {}
    if device not in data:
        return []
    items = _fresh(data.pop(device), now)
    atomic_write_json(QUEUE_FILE, data)
    return items


@json_locked(lambda *a, **k: QUEUE_FILE)
def drop(devices: list[str]) -> None:
    """A device that is gone (removed, its push address dead, its person deleted) keeps nothing."""
    data = read_json(QUEUE_FILE, {}) or {}
    if any(d in data for d in devices):
        atomic_write_json(QUEUE_FILE, {k: v for k, v in data.items() if k not in devices})


def waiting(now: float | None = None) -> dict[str, int]:
    """{device: how many messages wait for it}."""
    now = time.time() if now is None else now
    data = read_json(QUEUE_FILE, {}) or {}
    return {d: n for d, items in data.items() if (n := len(_fresh(items, now)))}
