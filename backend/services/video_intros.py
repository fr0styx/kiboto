"""Skip intro (vidcv-f): where an episode's opening is, marked by hand or found by comparing the
episodes of its season.

- Marked by hand: anyone who may watch a video sets where its intro starts and ends (mark, unmark).
  A mark is the household's: everyone who may watch the video gets Skip intro there, and it wins over
  an intro that was found.
- Found: with the household's setting on (on unless an administrator turned it off), each tick of
  the scheduler takes one season, reads a Chromaprint fingerprint of the first ten minutes of each
  episode's sound and keeps the stretch two episodes share (15 seconds to 2 minutes) as their intro.
  A season is read only while the drives of all its episodes are awake, one episode after another,
  and again only when its episodes change. What was found is kept in DATA_DIR/videos_intros.json; the
  fingerprints are not kept.

The fingerprints come from Chromaprint's fpcalc (IMGDEPS), run by intro_prints without root at idle
priority. RUNNER takes a video's path and gives back what `fpcalc -raw -json -length 600` printed;
ready() is False where fpcalc is not found, and then the setting is not offered and nothing is read.
Tests put a fake runner there."""

from __future__ import annotations

import hashlib
import json
import os
import time
from array import array
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any

from backend.config import logger

STEP_S = 4096 / 3 / 11025  # one fingerprint point: Chromaprint hops 1365⅓ samples at 11 025 Hz
LENGTH_S = 600  # the first ten minutes of each episode
MAX_BITS = 6  # two points match when at most this many of their 32 bits differ
MIN_INTRO_S = 15.0
MAX_INTRO_S = 120.0
GAP_S = 3.5  # a shared stretch may hold this much that differs (a sound effect over the tune)
MAX_MARK_S = 600.0  # a mark is at most ten minutes long
COMPARE = 4  # an episode is compared with at most this many others
MAX_EPISODES = 40  # episodes of one season read at most
TICK_S = 600.0  # one season every ten minutes at most
# Seasons are read only at night, local time (A11-PERF-17): a big library takes days of reading, and
# by day each read kept the drives it woke up from going back to sleep
NIGHT_HOURS = (1, 6)
PAUSE_S = 2.0  # between two episodes, so the reading never takes the processor for long


def _fpcalc(path: str) -> str | None:
    from backend.services import intro_prints

    return intro_prints.read(path)


RUNNER: Callable[[str], str | None] | None = _fpcalc
_LAST = {"at": 0.0}


def data_file() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "videos_intros.json")


def _read(cached: bool = True) -> dict[str, Any]:
    from backend.fsutil import read_json, read_json_cached

    data = (read_json_cached if cached else read_json)(data_file(), {}) or {}
    return data if isinstance(data, dict) else {}


def _table(data: dict[str, Any], name: str) -> dict[str, Any]:
    got = data.get(name)
    return dict(got) if isinstance(got, dict) else {}


def _change(fn: Callable[[dict[str, Any]], object]) -> dict[str, Any]:
    from backend.fsutil import atomic_write_json, locked_json

    with locked_json(data_file()):
        data = _read(cached=False)
        fn(data)
        atomic_write_json(data_file(), data)
    return data


def _range(row: Any) -> tuple[float, float] | None:
    if not isinstance(row, dict):
        return None
    try:
        start, end = float(row["start"]), float(row["end"])
    except (KeyError, TypeError, ValueError):
        return None
    return (start, end) if 0 <= start < end else None


# --- what the player and the pages read -------------------------------------------------------------


def intro_for(path: str) -> dict[str, Any] | None:
    """{start, end, source: "marked" | "found"} for one video, or None. A mark wins."""
    data = _read()
    for source in ("marked", "found"):
        got = _range(_table(data, source).get(path))
        if got:
            return {"start": got[0], "end": got[1], "source": source}
    return None


def mark(path: str, start: float, end: float) -> dict[str, Any]:
    """Keeps the household's mark for one video; ValueError when the times can't be an intro."""
    start, end = round(float(start), 1), round(float(end), 1)
    if start < 0 or end - start < 1 or end - start > MAX_MARK_S:
        raise ValueError("The intro must end after it starts and last at most ten minutes")

    def put(data: dict[str, Any]) -> None:
        data["marked"] = {**_table(data, "marked"), path: {"start": start, "end": end, "at": round(time.time())}}

    _change(put)
    return {"start": start, "end": end, "source": "marked"}


def unmark(path: str) -> dict[str, Any] | None:
    """Removes the mark; what is left (an intro that was found) or None."""

    def drop(data: dict[str, Any]) -> None:
        marked = _table(data, "marked")
        marked.pop(path, None)
        data["marked"] = marked

    _change(drop)
    return intro_for(path)


def _on(data: dict[str, Any]) -> bool:
    """On unless an administrator turned it off: a NAS whose file has no choice yet (a new one, or one
    from before the setting was on by default) compares episodes; a stored False stays off."""
    return data.get("on") is not False


def is_on() -> bool:
    return _on(_read())


def ready() -> bool:
    """Whether fingerprints can be read here: fpcalc is in the image and Kiboto may start it."""
    from backend import media_tools

    return RUNNER is not None and bool(media_tools.fpcalc_version())


def public() -> dict[str, Any]:
    """{on, ready, found, marked}: the setting, whether it can work here and how many episodes have an
    intro found or marked."""
    data = _read()
    return {
        "on": _on(data),
        "ready": ready(),
        "found": len(_table(data, "found")),
        "marked": len(_table(data, "marked")),
    }


def set_on(on: bool) -> dict[str, Any]:
    def put(data: dict[str, Any]) -> None:
        data["on"] = bool(on)

    _change(put)
    return public()


# --- comparing fingerprints ----------------------------------------------------------------------


def parse_prints(text: str | None) -> list[int]:
    """The raw fingerprint fpcalc printed (`-raw`, as JSON or as FINGERPRINT=1,2,…); [] when there is none."""
    text = (text or "").strip()
    if not text:
        return []
    found: Any = None
    if text.startswith("{"):
        try:
            found = json.loads(text).get("fingerprint")
        except (ValueError, AttributeError):
            return []
    else:
        for line in text.splitlines():
            if line.startswith("FINGERPRINT="):
                found = line.split("=", 1)[1].split(",")
    try:
        return [int(v) & 0xFFFFFFFF for v in found or []]
    except (TypeError, ValueError):
        return []


def _shifts(a: Sequence[int], b: Sequence[int]) -> list[int]:
    """The offsets (b's point minus a's) at which equal points line up most often."""
    where: dict[int, list[int]] = {}
    for j, v in enumerate(b):
        spots = where.setdefault(v, [])
        if len(spots) < 4:
            spots.append(j)
    votes: Counter[int] = Counter()
    for i, v in enumerate(a):
        for j in where.get(v, ()):
            votes[j - i] += 1
    return [s for s, n in votes.most_common(5) if n >= 5]


def _longest_run(a: Sequence[int], b: Sequence[int], shift: int) -> tuple[int, int] | None:
    """The longest stretch of a (first and last point) that matches b moved by `shift`."""
    gap = round(GAP_S / STEP_S)
    best: tuple[int, int] | None = None
    first = last = -1
    for i in range(max(0, -shift), min(len(a), len(b) - shift)):
        if (a[i] ^ b[i + shift]).bit_count() > MAX_BITS:
            continue
        if last < 0 or i - last > gap:
            first = i
        last = i
        if best is None or last - first > best[1] - best[0]:
            best = (first, last)
    return best


def _sec(point: int) -> float:
    return round(point * STEP_S, 1)


def shared_opening(a: Sequence[int], b: Sequence[int]) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Where the stretch a and b share lies in each ((start, end) in seconds), when it is as long as an
    intro: 15 seconds to 2 minutes. Longer is the same video twice or a recap, not an intro."""
    best: tuple[int, int, int] | None = None
    for shift in _shifts(a, b):
        run = _longest_run(a, b, shift)
        if run and (best is None or run[1] - run[0] > best[1] - best[0]):
            best = (run[0], run[1], shift)
    if best is None:
        return None
    first, last, shift = best
    length = (last - first + 1) * STEP_S
    if not MIN_INTRO_S <= length <= MAX_INTRO_S:
        return None
    return (_sec(first), _sec(last + 1)), (_sec(first + shift), _sec(last + 1 + shift))


def find_in_season(prints: dict[str, Sequence[int]]) -> dict[str, tuple[float, float]]:
    """Each episode's intro (start, end), from the stretch it shares with another episode of the
    season. An episode is compared first with those already matched, at most COMPARE times."""
    found: dict[str, tuple[float, float]] = {}
    paths = [p for p in prints if prints[p]]
    for p in paths:
        if p in found:
            continue
        others = sorted((q for q in paths if q != p), key=lambda q: q not in found)
        for q in others[:COMPARE]:
            got = shared_opening(prints[p], prints[q])
            if got:
                found[p] = got[0]
                found.setdefault(q, got[1])
                break
    return found


# --- the background pass -------------------------------------------------------------------------


def seasons() -> dict[str, list[dict[str, Any]]]:
    """The index's episodes by season ("show key|season"), each season in episode order; only seasons
    with two episodes or more can be compared."""
    from backend.services import video_catalog

    out: dict[str, list[dict[str, Any]]] = {}
    for e in video_catalog.entries():
        if e.get("kind") != "episode" or e.get("left_out") or not e.get("ok", True) or e.get("season") is None:
            continue
        out.setdefault(f"{e.get('show_key')}|{e.get('season')}", []).append(e)
    return {
        k: sorted(v, key=lambda e: (e.get("episode") or 0, e["path"]))[:MAX_EPISODES]
        for k, v in out.items()
        if len(v) >= 2
    }


def _signature(episodes: list[dict[str, Any]]) -> str:
    rows = sorted((e["path"], e.get("size"), e.get("mtime_ns")) for e in episodes)
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]


def _awake(episodes: list[dict[str, Any]]) -> bool:
    from backend.services import video_library

    return not any(video_library.asleep(e["path"]) for e in episodes)


def _prints_of(path: str) -> list[int]:
    run = RUNNER
    if run is None:
        return []
    try:
        return parse_prints(run(path))
    except (OSError, RuntimeError, ValueError):
        logger.debug("[Videos] no fingerprint for an episode", exc_info=True)
        return []


def _read_season(episodes: list[dict[str, Any]]) -> dict[str, tuple[float, float]]:
    prints: dict[str, Sequence[int]] = {}
    for n, e in enumerate(episodes):
        if n:
            time.sleep(PAUSE_S)
        prints[e["path"]] = array("I", _prints_of(e["path"]))
    return find_in_season(prints)


def _keep(key: str, sig: str, episodes: list[dict[str, Any]], found: dict[str, tuple[float, float]]) -> None:
    def put(data: dict[str, Any]) -> None:
        table = _table(data, "found")
        for e in episodes:
            table.pop(e["path"], None)
        at = round(time.time())
        table.update({p: {"start": s, "end": t, "at": at} for p, (s, t) in found.items()})
        data["found"] = table
        data["seasons"] = {**_table(data, "seasons"), key: {"sig": sig, "at": at}}

    _change(put)


def tick(now: float | None = None) -> str | None:
    """Reads one season that changed since it was last read and whose drives are all awake; the
    season's key, or None when there was nothing to do (off, not ready, too soon, all read)."""
    now = time.time() if now is None else now
    if not is_on() or not ready() or not at_night(now) or now - _LAST["at"] < TICK_S:
        return None
    _LAST["at"] = now
    done = _table(_read(cached=False), "seasons")
    for key, episodes in seasons().items():
        sig = _signature(episodes)
        if (done.get(key) or {}).get("sig") == sig or not _awake(episodes):
            continue
        found = _read_season(episodes)
        _keep(key, sig, episodes, found)
        logger.info("[Videos] intros found in a season: %d of %d episodes", len(found), len(episodes))
        return key
    return None


def at_night(now: float) -> bool:
    """Whether `now` falls in NIGHT_HOURS on this NAS's clock."""
    return NIGHT_HOURS[0] <= time.localtime(now).tm_hour < NIGHT_HOURS[1]


def due(now: float | None = None) -> bool:
    """Whether the scheduler should start a pass (cheap: the setting, the program and the hour)."""
    return is_on() and ready() and at_night(time.time() if now is None else now)
