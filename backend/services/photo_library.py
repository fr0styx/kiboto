"""The Photos app's library: every photo Kib's index knows that the asking person may open.

Only the index (rag_index.db) is read, never a drive, so every view answers while the disks sleep:
the timeline by day, On this day, smart albums of places and things, the map and search. Each
photo says whether its drive sleeps right now (asked without waking it): the app then shows it as
"asleep" and opening it is the person's choice. Thumbnails come from the index too
(/api/media/thumbnail/<file_id>).

Access: the index's own rules in SQL, then a check of each path without touching the disk
(photo_index), so a person sees only photos in folders they may open.

A RAW + JPEG (or HEIC) pair of one shot is one photo here (photo_raw_pairs): every view and count
shows the JPEG or HEIC, and its item names the RAW file (`raw`), found among the index's names.
"""

from __future__ import annotations

import datetime
import json
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from typing import Any

from backend import db_crypto
from backend.config import logger
from backend.services import photo_bursts, photo_formats, photo_index, photo_raw_pairs, photo_rule_store, photo_timeline

MAX_PAGE = 1000
MAX_PLACES = 60
MAX_THINGS = 40
MIN_THING = 2  # a tag on fewer photos than this is no album
MAX_POINTS = 600
MAX_JOINED = 64  # map squares one pin of the map may join (an album of kind "cell" with several keys)
MAX_MONTHS = 24  # months a map point lists (newest first)
MAX_YEAR_ITEMS = 60  # On this day: photos shown per year
MAX_ONE_YEAR = 1000  # On this day for one year (a memory opened in the viewer): every photo of that day
MAX_WORDS = 8
_CHUNK = 400
# The whole library of one person, sorted, kept between the timeline's pages (A11-PERF-2): each page
# of 300 re-read, re-checked and re-sorted everything. A view that starts (the first page, the
# overview) always reads it afresh; the pages after it use it for SNAPSHOT_TTL_S. Kept for the last
# SNAPSHOT_PEOPLE sign-ins (about 20 MB per 100,000 photos each). The photos of a page are read and
# checked again as always (details), so the snapshot decides only their order and the day counts.
SNAPSHOT_TTL_S = 30.0
SNAPSHOT_PEOPLE = 2
_SNAPSHOTS: OrderedDict[tuple, dict[str, Any]] = OrderedDict()
_SNAP_LOCK = threading.Lock()
_SNAP_BUILD = threading.Lock()  # pages asked at once wait for one reading instead of each making one

_LIGHT_SQL = """
SELECT f.file_id, f.canonical_path, f.mtime_ns, p.taken_at{extra}
FROM indexed_files f JOIN photo_assets p ON p.file_id = f.file_id
WHERE f.parse_status = 'ok' AND ({where}) AND {{rbac}}
"""

_DETAIL_SQL = """
SELECT f.file_id, f.canonical_path, f.file_name, f.parent_dir, f.backing_dev, f.mtime_ns, f.size_bytes,
       p.width, p.height, p.taken_at, p.location_label, p.dominant_hex, (p.thumb_webp IS NOT NULL) AS has_thumb,
       p.thumb_edge
FROM indexed_files f JOIN photo_assets p ON p.file_id = f.file_id
WHERE f.parse_status = 'ok' AND f.file_id IN ({marks}) AND {{rbac}}
"""

Light = tuple[int, str, float | None]  # file_id, path, time (camera clock read as UTC; None: none known)


def _time(row: Any) -> float:
    if row["taken_at"] is not None:
        return float(row["taken_at"])
    return photo_timeline.local_as_camera((row["mtime_ns"] or 0) / 1e9)


def light(
    principal: Any, where: str = "1=1", params: Iterable[Any] = (), extra: str = "", leave: Iterable[str] = ()
) -> list[Any]:
    """The rows (file_id, canonical_path, mtime_ns, taken_at and `extra` columns) the person may
    open, without those in the folders of `leave`."""
    params = list(params)
    for folder in leave:
        where = f"({where}) AND f.canonical_path NOT LIKE ? ESCAPE '\\'"
        params.append(_like_prefix(folder))
    sql = _LIGHT_SQL.format(where=where, extra=extra)
    return photo_index._query(sql, params, principal)


def _like_prefix(folder: str) -> str:
    """A LIKE pattern for everything inside `folder`."""
    base = folder.rstrip("/") or ""
    return base.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"


def scope(principal: Any) -> list[str]:
    """The folders the person's library leaves out: folders ticked for Videos only, and their own
    Phone uploads when they chose not to see them in Photos."""
    from backend.services import media_folders, photo_settings

    out = media_folders.left_out("photos")
    who = str(getattr(principal, "username", "") or "")
    if who and not photo_settings.prefs(who)["my_uploads"]:
        out.append(photo_settings.uploads_folder(who))
    return out


def mine(principal: Any, where: str = "1=1", params: Iterable[Any] = (), extra: str = "") -> list[Any]:
    """light() for the library's views: the person's photos in the folders Photos shows, a RAW +
    JPEG pair once (its JPEG or HEIC)."""
    return _one_per_shot(principal, light(principal, where, params, extra, scope(principal)), where == "1=1")[0]


def library_rows(principal: Any, extra: str = "") -> tuple[list[Any], dict[int, int]]:
    """Every photo the person's library shows, as mine() (a RAW + JPEG pair once, its JPEG or HEIC)
    with the `extra` columns, and {RAW file_id: the file_id of the photo that leads its shot}."""
    return _one_per_shot(principal, light(principal, extra=extra, leave=scope(principal)), True)


_FOLDER_SQL = """
SELECT f.file_id, f.canonical_path, f.file_name, f.size_bytes, f.mtime_ns
FROM indexed_files f JOIN photo_assets p ON p.file_id = f.file_id
WHERE f.parse_status = 'ok' AND f.parent_dir IN ({marks}) AND lower(f.file_ext) IN ({exts}) AND {{rbac}}
"""


def _in_folders(principal: Any, folders: Iterable[str], exts: Iterable[str]) -> list[Any]:
    """The index's photos with these extensions in these folders that the person may open."""
    folders, exts = sorted(set(folders)), sorted(exts)
    out: list[Any] = []
    for i in range(0, len(folders), _CHUNK):
        part = folders[i : i + _CHUNK]
        sql = _FOLDER_SQL.format(marks=",".join("?" for _ in part), exts=",".join("?" for _ in exts))
        out += photo_index._query(sql, [*part, *exts], principal)
    return out


def lead_of(principal: Any, paths: Iterable[str], known: list[Any] | None = None) -> dict[str, tuple[int, str]]:
    """{RAW path: (file_id, path) of the JPEG or HEIC that leads its shot}, for the RAW files among
    `paths` whose shot has one in the index that the person may open. `known`: index rows that
    already hold every such JPEG or HEIC (no query then)."""
    raws = [p for p in paths if photo_formats.is_raw(p)]
    if not raws:
        return {}
    if known is None:
        known = _in_folders(principal, {os.path.dirname(p) for p in raws}, photo_raw_pairs.LEAD_EXTS)
    ids = {r["canonical_path"]: int(r["file_id"]) for r in known}
    found = photo_raw_pairs.leads(ids)
    return {p: (ids[found[k]], found[k]) for p in raws if (k := photo_raw_pairs.key(p)) in found}


def _one_per_shot(principal: Any, rows: list[Any], whole: bool) -> tuple[list[Any], dict[int, int]]:
    """The rows without the RAW files that a JPEG or HEIC leads, and {RAW file_id: its lead's}.
    `whole`: the rows are all the person's photos, so they hold every lead already. A RAW file that
    matched without its lead (a caption, place or date only the RAW has) stands in as the lead: the
    pair is found, shown by its JPEG or HEIC, with what the RAW's row held (A11-QA-20)."""
    leads = lead_of(principal, [r["canonical_path"] for r in rows], rows if whole else None)
    if not leads:
        return rows, {}
    swaps = {int(r["file_id"]): leads[r["canonical_path"]][0] for r in rows if r["canonical_path"] in leads}
    have = {int(r["file_id"]) for r in rows}
    out: list[Any] = []
    for r in rows:
        lead = swaps.get(int(r["file_id"]))
        if lead is None:
            out.append(r)
        elif lead not in have:
            have.add(lead)  # once, however many of the pair's RAW files matched
            out.append({**dict(r), "file_id": lead, "canonical_path": leads[r["canonical_path"]][1]})
    return out, swaps


def pair_of(principal: Any, path: str) -> dict[str, Any] | None:
    """{lead, raws} of the RAW + JPEG pair `path` is part of, from the index's names (no drive is
    read); None when it is a photo on its own, or the index has not seen its partner."""
    if not (photo_formats.is_raw(path) or photo_raw_pairs.is_lead(path)):
        return None
    rows = _in_folders(principal, [os.path.dirname(path)], photo_raw_pairs.LEAD_EXTS + tuple(photo_formats.RAW_EXTS))
    names = [r["canonical_path"] for r in rows if photo_raw_pairs.key(r["canonical_path"]) == photo_raw_pairs.key(path)]
    lead = photo_raw_pairs.leads(names).get(photo_raw_pairs.key(path))
    raws = photo_raw_pairs.raws_of(names).get(lead or "", [])
    if not lead or not raws or path not in (lead, *raws):
        return None
    return {"lead": lead, "raws": raws}


def _with_raws(found: dict[int, dict[str, Any]], principal: Any) -> None:
    """Each JPEG or HEIC that leads a RAW + JPEG pair names its RAW file (`raw`): the grid's badge,
    the viewer's switch, both files in Details and Delete's question."""
    leads = {it["path"]: it for it in found.values() if photo_raw_pairs.is_lead(it["path"])}
    if not leads:
        return
    rows = _in_folders(principal, {os.path.dirname(p) for p in leads}, photo_formats.RAW_EXTS)
    by_path = {r["canonical_path"]: r for r in rows}
    for lead, raws in photo_raw_pairs.raws_of([*leads, *by_path]).items():
        if lead in leads:
            r = by_path[raws[0]]
            leads[lead]["raw"] = {
                "path": r["canonical_path"],
                "name": r["file_name"],
                "file_id": int(r["file_id"]),
                "size": int(r["size_bytes"] or 0),
                "mtime": (r["mtime_ns"] or 0) / 1e9,
            }


def _lights(rows: list[Any]) -> list[Light]:
    return [(int(r["file_id"]), r["canonical_path"], _time(r)) for r in rows]


def place_parts(label: str) -> tuple[str, str]:
    """(place, country) from an index label such as "Rome, Lazio, Italy"."""
    parts = [p.strip() for p in (label or "").split(",") if p.strip()]
    if not parts:
        return "", ""
    return parts[0], (parts[-1] if len(parts) > 1 else "")


def place_key(label: str) -> str:
    name, country = place_parts(label)
    return f"{name}, {country}" if country else name


def tags_of(raw: str | None) -> list[str]:
    try:
        value = json.loads(raw or "[]")
    except ValueError:
        return []
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(t.strip().lower() for t in value if isinstance(t, str) and t.strip()))


class Sleep:
    """Whether a photo's drive sleeps, asked once per drive (or folder) in one answer, never waking it."""

    def __init__(self) -> None:
        self.memo: dict[str, bool] = {}

    def __call__(self, dev: str, folder: str) -> bool:
        key = dev or folder
        if key not in self.memo:
            self.memo[key] = self._ask(dev, folder)
        return self.memo[key]

    @staticmethod
    def _ask(dev: str, folder: str) -> bool:
        from backend.services import sleep_wait

        if not dev:
            return sleep_wait.path_asleep(folder)
        try:
            from backend.hardware import power_state
            from backend.services.rag_standby import is_backing_disk_in_standby

            return bool(is_backing_disk_in_standby(dev, unknown=power_state.CHECK))
        except (ImportError, OSError, ValueError, RuntimeError, AttributeError):
            logger.debug("[Photos] standby check for %s failed", dev, exc_info=True)
            return False


def item(row: Any, asleep: bool) -> dict[str, Any]:
    """One photo as the app draws it."""
    name, _country = place_parts(row["location_label"] or "")
    return {
        "path": row["canonical_path"],
        "name": row["file_name"],
        "file_id": int(row["file_id"]),
        "taken_at": photo_index.iso(row["taken_at"]),
        "mtime": (row["mtime_ns"] or 0) / 1e9,
        "size": int(row["size_bytes"] or 0),
        "width": int(row["width"] or 0),
        "height": int(row["height"] or 0),
        "dominant": row["dominant_hex"] or "",
        "thumb": bool(row["has_thumb"]),
        # the small picture's long side once made upright at 512 px; 0: an older one (224 px)
        "thumb_edge": int(row["thumb_edge"] or 0) if row["has_thumb"] else 0,
        "place": name,
        "asleep": bool(asleep),
    }


def details(ids: list[int], principal: Any, sleep: Sleep | None = None) -> dict[int, dict[str, Any]]:
    """The photos with these ids, as items (only those the person may open)."""
    sleep = sleep or Sleep()
    out: dict[int, dict[str, Any]] = {}
    for i in range(0, len(ids), _CHUNK):
        part = ids[i : i + _CHUNK]
        sql = _DETAIL_SQL.format(marks=",".join("?" for _ in part))
        for r in photo_index._query(sql, part, principal):
            out[int(r["file_id"])] = item(r, sleep(r["backing_dev"] or "", r["parent_dir"] or ""))
    _with_raws(out, principal)
    return out


def _day(ts: float | None) -> str:
    if ts is None:
        return ""
    return datetime.datetime.fromtimestamp(ts, tz=datetime.UTC).date().isoformat()


GROUP_LEN = {"day": 10, "month": 7, "year": 4}  # "2023-06-01", "2023-06", "2023"


def _ordered(rows: list[Light], oldest: bool) -> list[Light]:
    """Newest first unless `oldest`, undated last either way."""
    sign = 1.0 if oldest else -1.0
    return sorted(rows, key=lambda r: (r[2] is None, sign * (r[2] or 0.0), r[1]))


def _totals(rows: list[Light]) -> dict[str, int]:
    """How many photos each day holds (months and years are sums of these)."""
    totals: dict[str, int] = {}
    for r in rows:
        day = _day(r[2])
        totals[day] = totals.get(day, 0) + 1
    return totals


def page(
    rows: list[Light], principal: Any, offset: int = 0, limit: int = 200, group: str = "day", oldest: bool = False
) -> dict[str, Any]:
    """A page of photos by the day (or month, or year) they were taken, newest first unless
    `oldest` (undated last either way)."""
    rows = _ordered(rows, oldest)
    return _page_of(rows, _totals(rows), principal, offset, limit, group)


def _page_of(
    rows: list[Light], days_total: dict[str, int], principal: Any, offset: int, limit: int, group: str
) -> dict[str, Any]:
    """page() of rows already in their order, with the photos per day of all of them."""
    offset, limit = max(0, int(offset)), max(1, min(int(limit), MAX_PAGE))
    cut = GROUP_LEN.get(group, 10)
    totals: dict[str, int] = {}
    for day, n in days_total.items():
        totals[day[:cut]] = totals.get(day[:cut], 0) + n
    chunk = rows[offset : offset + limit]
    found = details([r[0] for r in chunk], principal)
    days: list[dict[str, Any]] = []
    for fid, _path, ts in chunk:
        it = found.get(fid)
        if it is None:
            continue
        day = _day(ts)[:cut]
        if not days or days[-1]["date"] != day:
            days.append({"date": day, "count": totals[day], "items": []})
        days[-1]["items"].append(it)
    nxt = offset + limit
    return {
        "total": len(rows),
        "offset": offset,
        "next_offset": nxt if nxt < len(rows) else None,
        "group": group if group in GROUP_LEN else "day",
        "days": days,
    }


_BURST_EXTRA = ", f.file_name, f.parent_dir, p.camera_make, p.camera_model, p.burst_id, p.burst_pick"


def bursts(principal: Any) -> dict[str, list[int]]:
    """The bursts among the person's photos ({key: file ids in the order taken}), from the index's
    burst ids, names, folders, cameras and times (photo_bursts.py): no drive wakes."""
    return photo_bursts.find(mine(principal, extra=_BURST_EXTRA))


def _left_out(principal: Any, snap: dict[str, Any] | None = None) -> tuple[set[int], dict[int, dict[str, Any]]]:
    """(the photos the Library leaves out, {a stacked burst's first photo: {key, count}}): those a
    photo rule hid from the person's Timeline (photo_rules.py), and each burst's photos after its
    first while they stack bursts (photo_settings "bursts", off by default). Both empty otherwise,
    and the Library is as it always was."""
    from backend.services import photo_settings

    who = str(getattr(principal, "username", "") or "")
    hidden = photo_rule_store.hidden_ids(who) if who else set()
    if not who or not photo_settings.prefs(who)["bursts"]:
        return hidden, {}
    found = None
    if snap is not None:
        with _SNAP_LOCK:
            found = snap.get("bursts")
    if found is None:
        computed = bursts(principal)
        if snap is not None:
            with _SNAP_LOCK:
                found = snap.setdefault("bursts", computed)
        else:
            found = computed
    covers, behind = photo_bursts.stacks(found, hidden)
    return hidden | behind, covers


def _with_bursts(out: dict[str, Any], covers: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """A stacked burst's first photo says so: {key, count} (the tile's count, opening the burst)."""
    if covers:
        for day in out["days"]:
            for it in day["items"]:
                if it["file_id"] in covers:
                    it["burst"] = covers[it["file_id"]]
    return out


def timeline(principal: Any, offset: int = 0, limit: int = 200, group: str = "day", oldest: bool = False) -> dict:
    snap = _snapshot(principal, fresh=int(offset) <= 0)
    drop, covers = _left_out(principal, snap)
    if snap is None:
        rows = [r for r in _lights(mine(principal)) if r[0] not in drop]
        return _with_bursts(page(rows, principal, offset, limit, group, oldest), covers)
    if drop:
        rows = [r for r in _ordered(snap["rows"], oldest) if r[0] not in drop]
        return _with_bursts(_page_of(rows, _totals(rows), principal, offset, limit, group), covers)
    with _SNAP_LOCK:
        rows = snap["order"].get(oldest)
        if rows is None:
            rows = snap["order"][oldest] = _ordered(snap["rows"], oldest)
    return _page_of(rows, snap["days"], principal, offset, limit, group)


def newest_id() -> int:
    """The newest photo in Kib's index (its file id; 0 when there is none): a photo rule acts on
    photos read after it was made."""
    v = _version()
    return int(v[1] or 0) if v else 0


def _who(principal: Any) -> tuple | None:
    """Everything the person's view of the library depends on in this request: who they are, how
    they signed in (a token's folders, the session that opened a private folder and which ones are
    open), the shared folders they may read and the folders the library leaves out. None: their
    library is not kept (a person with an age limit, or no index)."""
    from backend.services import index_age_limit, path_access

    engine = photo_index._engine()
    if index_age_limit.check_for(principal) is not None or not os.path.exists(engine.db_path):
        return None
    rbac_sql, rbac_params = engine._build_rbac_clause(principal, "f")
    return (engine.db_path, path_access.who_key(principal), rbac_sql, tuple(rbac_params), tuple(scope(principal)))


def _version() -> tuple | None:
    """How many photos the index holds and its newest one: a photo added or gone changes it."""
    engine = photo_index._engine()
    conn = photo_index._conn(engine)
    if conn is None:
        return None
    try:
        return tuple(conn.execute("SELECT COUNT(*), MAX(file_id) FROM photo_assets").fetchone())
    except (*db_crypto.errors(), ValueError):  # the stdlib's or SQLCipher's
        logger.debug("[Photos] the photo index's version could not be read", exc_info=True)
        return None
    finally:
        conn.close()


MAX_COVERS = 5  # a month's mosaic in the Months zoom
MAX_MONTH_PLACES = 2
_MONTH_EXTRA = ", p.location_label, (p.thumb_webp IS NOT NULL) AS has_thumb"


def _row_col(row: Any, key: str, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(key, default)
    return row[key] if key in row.keys() else default


def _snapshot(principal: Any, fresh: bool) -> dict[str, Any] | None:
    """The person's whole library as light rows with its photos per day, kept SNAPSHOT_TTL_S while
    the index holds the same photos; `fresh`: read it again whatever is kept (a view that starts)."""
    who = _who(principal)
    if who is None:
        return None
    with _SNAP_BUILD:
        version = _version()
        now = time.monotonic()
        with _SNAP_LOCK:
            for k in [k for k, v in _SNAPSHOTS.items() if now - v["at"] >= SNAPSHOT_TTL_S]:
                del _SNAPSHOTS[k]
            snap = _SNAPSHOTS.get(who)
            if snap is not None and not fresh and version is not None and snap["version"] == version:
                _SNAPSHOTS.move_to_end(who)
                return snap
        raw_rows = mine(principal, extra=_MONTH_EXTRA)
        rows = _lights(raw_rows)
        place_by_id: dict[int, str] = {}
        thumb_ids: set[int] = set()
        for r in raw_rows:
            fid = int(r["file_id"])
            loc = _row_col(r, "location_label", "") or ""
            if loc:
                name = place_parts(loc)[0]
                if name:
                    place_by_id[fid] = name
            if _row_col(r, "has_thumb", 0):
                thumb_ids.add(fid)
        snap = {
            "at": now,
            "version": version,
            "rows": rows,
            "days": _totals(rows),
            "order": {},
            "places": place_by_id,
            "thumbs": thumb_ids,
            "months": {},
        }
        with _SNAP_LOCK:
            _SNAPSHOTS[who] = snap
            _SNAPSHOTS.move_to_end(who)
            while len(_SNAPSHOTS) > SNAPSHOT_PEOPLE:
                _SNAPSHOTS.popitem(last=False)
    return snap


def forget_snapshots() -> None:
    """Drops every kept library (tests; a flushed index)."""
    with _SNAP_LOCK:
        _SNAPSHOTS.clear()


def _spread(ids: list[int], n: int) -> list[int]:
    """Up to n of the ids, spread evenly from the first to the last (not five of one burst)."""
    if len(ids) <= n:
        return ids
    return [ids[round(i * (len(ids) - 1) / (n - 1))] for i in range(n)]


def _copy_months(res: dict[str, Any]) -> dict[str, Any]:
    return {
        "total": res["total"],
        "order": res["order"],
        "months": [
            {
                "month": m["month"],
                "count": m["count"],
                "places": list(m["places"]),
                "covers": list(m["covers"]),
                "edges": list(m["edges"]),
            }
            for m in res["months"]
        ],
    }


def _months_from_snap(principal: Any, snap: dict[str, Any], oldest: bool) -> dict[str, Any]:
    from backend.services import photo_settings

    who = str(getattr(principal, "username", "") or "")
    hidden = photo_rule_store.hidden_ids(who) if who else set()
    bursts_on = bool(who and photo_settings.prefs(who)["bursts"])
    cache_key = (bool(oldest), frozenset(hidden), bursts_on)
    with _SNAP_LOCK:
        cached = snap.setdefault("months", {}).get(cache_key)
        if cached is not None:
            return _copy_months(cached)
    drop, _covers = _left_out(principal, snap)
    with _SNAP_LOCK:
        ordered_rows = snap["order"].get(bool(oldest))
        if ordered_rows is None:
            ordered_rows = snap["order"][bool(oldest)] = _ordered(snap["rows"], bool(oldest))
    groups: dict[str, list[int]] = {}
    total = 0
    for fid, _path, ts in ordered_rows:
        if fid in drop:
            continue
        total += 1
        groups.setdefault(_day(ts)[:7], []).append(fid)
    place_by_id: dict[int, str] = snap.get("places", {})
    thumb_ids: set[int] = snap.get("thumbs", set())
    out: list[dict[str, Any]] = []
    for key, fids in groups.items():
        places: dict[str, int] = {}
        covers: list[int] = []
        for fid in fids:
            name = place_by_id.get(fid)
            if name:
                places[name] = places.get(name, 0) + 1
            if fid in thumb_ids:
                covers.append(fid)
        out.append(
            {
                "month": key,
                "count": len(fids),
                "places": sorted(places, key=lambda k: -places[k])[:MAX_MONTH_PLACES],
                "covers": _spread(covers, MAX_COVERS),
            }
        )
    edges = photo_index.edges([i for m in out for i in m["covers"]])
    for m in out:
        m["edges"] = [edges.get(i, 0) for i in m["covers"]]
    result = {"total": total, "order": "oldest" if oldest else "newest", "months": out}
    with _SNAP_LOCK:
        snap.setdefault("months", {})[cache_key] = result
    return _copy_months(result)


def months(principal: Any, oldest: bool = False) -> dict[str, Any]:
    """The timeline's months in its order: how many photos each holds, the places they show most and
    up to five photos with a thumbnail Kib keeps (a mosaic, a year's cover). The app builds its zoom
    levels and date scrubber from it and loads each month at its offset in the timeline (the sum of
    the counts before it). Read from the index alone, like every view: no drive wakes."""
    snap = _snapshot(principal, fresh=False)
    if snap is not None:
        return _months_from_snap(principal, snap, oldest)
    sign = 1.0 if oldest else -1.0
    drop, _covers = _left_out(principal)  # as the Library shows them: its offsets are these counts
    rows = sorted(
        (
            (_time(r), r["canonical_path"], r)
            for r in mine(principal, extra=_MONTH_EXTRA)
            if int(r["file_id"]) not in drop
        ),
        key=lambda x: (sign * x[0], x[1]),
    )
    groups: dict[str, list[Any]] = {}  # insertion order is the timeline's order
    for ts, _path, r in rows:
        groups.setdefault(_day(ts)[:7], []).append(r)
    out: list[dict[str, Any]] = []
    for key, group in groups.items():
        places: dict[str, int] = {}
        for r in group:
            name = place_parts(r["location_label"] or "")[0]
            if name:
                places[name] = places.get(name, 0) + 1
        covers = [int(r["file_id"]) for r in group if r["has_thumb"]]
        out.append(
            {
                "month": key,
                "count": len(group),
                "places": sorted(places, key=lambda k: -places[k])[:MAX_MONTH_PLACES],
                "covers": _spread(covers, MAX_COVERS),
            }
        )
    edges = photo_index.edges([i for m in out for i in m["covers"]])
    for m in out:
        m["edges"] = [edges.get(i, 0) for i in m["covers"]]  # each cover's picture edge (its address)
    return {"total": len(rows), "order": "oldest" if oldest else "newest", "months": out}


def with_edges(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cards whose "cover" ({"file_id": ...}) gets the edge of its picture, so its address changes
    when the index makes the picture again."""
    edges = photo_index.edges([int(c["cover"]["file_id"]) for c in cards if c.get("cover")])
    for c in cards:
        if c.get("cover"):
            c["cover"]["edge"] = edges.get(int(c["cover"]["file_id"]), 0)
    return cards


_YEAR_EXTRA = ", (p.thumb_webp IS NOT NULL) AS has_thumb, p.dominant_hex, f.backing_dev, f.parent_dir"


def years(principal: Any) -> list[dict[str, Any]]:
    """Year albums: each year the person's photos were taken in, newest first, with how many and a
    cover: the year's newest photo whose small picture the index already has (no drive wakes for
    it). A year with no such picture has none; `asleep` then says its newest photo's drive sleeps."""
    by_year: dict[int, list[Any]] = {}
    for r in mine(principal, "p.taken_at IS NOT NULL", extra=_YEAR_EXTRA):
        y = datetime.datetime.fromtimestamp(float(r["taken_at"]), tz=datetime.UTC).year
        by_year.setdefault(y, []).append(r)
    sleep = Sleep()
    out = []
    for y in sorted(by_year, reverse=True):
        rows = sorted(by_year[y], key=lambda r: -float(r["taken_at"]))
        shown = next((r for r in rows if r["has_thumb"]), None)
        card: dict[str, Any] = {"year": y, "count": len(rows), "cover": _cover(shown) if shown else None}
        if shown is None:
            card["asleep"] = sleep(rows[0]["backing_dev"] or "", rows[0]["parent_dir"] or "")
        out.append(card)
    return with_edges(out)


def on_this_day(principal: Any, today: datetime.date, year: int | None = None) -> dict[str, Any]:
    """Photos taken on today's month and day in earlier years, by year, newest year first; with
    `year`, that year alone with all its photos of the day (up to MAX_ONE_YEAR), for the viewer."""
    md = today.strftime("%m-%d")
    where = "p.taken_at IS NOT NULL AND strftime('%m-%d', p.taken_at, 'unixepoch') = ? "
    where += "AND CAST(strftime('%Y', p.taken_at, 'unixepoch') AS INTEGER) < ?"
    params: list[Any] = [md, today.year]
    if year is not None:
        where += " AND CAST(strftime('%Y', p.taken_at, 'unixepoch') AS INTEGER) = ?"
        params.append(year)
    most = MAX_YEAR_ITEMS if year is None else MAX_ONE_YEAR
    rows = _lights(mine(principal, where, params))
    by_year: dict[int, list[Light]] = {}
    for r in rows:
        year = datetime.datetime.fromtimestamp(r[2] or 0, tz=datetime.UTC).year
        by_year.setdefault(year, []).append(r)
    years = []
    for year in sorted(by_year, reverse=True):
        group = sorted(by_year[year], key=lambda r: (-(r[2] or 0.0), r[1]))
        found = details([r[0] for r in group[:most]], principal)
        items = [found[r[0]] for r in group[:most] if r[0] in found]
        years.append({"year": year, "years_ago": today.year - year, "count": len(group), "items": items})
    return {"date": md, "total": len(rows), "years": years}


_ALBUM_EXTRA = ", p.location_label, p.scene_tags_json, (p.thumb_webp IS NOT NULL) AS has_thumb, p.dominant_hex"


def _cover(row: Any) -> dict[str, Any]:
    return {
        "file_id": int(row["file_id"]),
        "path": row["canonical_path"],
        "thumb": bool(row["has_thumb"]),
        "dominant": row["dominant_hex"] or "",
    }


def _ranked(groups: dict[str, list[Any]], limit: int, minimum: int = 1) -> list[tuple[str, list[Any]]]:
    kept = [(k, v) for k, v in groups.items() if k and len(v) >= minimum]
    kept.sort(key=lambda kv: (-len(kv[1]), kv[0]))
    return kept[:limit]


def smart_albums(principal: Any) -> dict[str, Any]:
    """Places and things the person's photos show, most photos first, each with its newest photo."""
    rows = mine(principal, extra=_ALBUM_EXTRA)
    rows.sort(key=lambda r: -_time(r))
    places: dict[str, list[Any]] = {}
    things: dict[str, list[Any]] = {}
    for r in rows:
        places.setdefault(place_key(r["location_label"] or ""), []).append(r)
        for tag in tags_of(r["scene_tags_json"]):
            things.setdefault(tag, []).append(r)
    out_places = []
    for key, members in _ranked(places, MAX_PLACES):
        name, country = place_parts(members[0]["location_label"])
        out_places.append(
            {"key": key, "name": name, "country": country, "count": len(members), "cover": _cover(members[0])}
        )
    out_things = [
        {"key": tag, "name": tag, "count": len(members), "cover": _cover(members[0])}
        for tag, members in _ranked(things, MAX_THINGS, MIN_THING)
    ]
    return {"total": len(rows), "places": with_edges(out_places), "things": with_edges(out_things)}


def _cell_of(lat: float, lon: float, cell: float) -> str:
    return f"{int((lat + 90) // cell)}:{int((lon + 180) // cell)}"


def _filter(kind: str, key: str, cell: float) -> tuple[str, Callable[[Any], bool]]:
    """The extra columns and the test a row passes to be in album `kind`/`key`."""
    if kind == "place":
        return _ALBUM_EXTRA, lambda r: place_key(r["location_label"] or "") == key
    if kind == "thing":
        want = key.strip().lower()
        return _ALBUM_EXTRA, lambda r: want in tags_of(r["scene_tags_json"])
    if kind == "cell":  # one map square, or several joined into one pin ("a:b,c:d")
        extra, keys = ", p.gps_lat, p.gps_lon", set(key.split(",")[:MAX_JOINED])
        return extra, lambda r: r["gps_lat"] is not None and _cell_of(r["gps_lat"], r["gps_lon"], cell) in keys
    if kind == "year":
        return "", lambda r: r["taken_at"] is not None and _day(r["taken_at"]).startswith(f"{key}-")
    raise ValueError("an album is a place, a thing, a map cell or a year")


def in_folder(folder: str, where: str = "1=1") -> tuple[str, list[Any]]:
    """`where` limited to the photos inside `folder` and the folders below it (no limit for "")."""
    if not folder:
        return where, []
    return f"({where}) AND f.canonical_path LIKE ? ESCAPE '\\'", [_like_prefix(folder)]


def album(
    principal: Any, kind: str, key: str, offset: int = 0, limit: int = 200, cell: float = 2.0, folder: str = ""
) -> dict:
    """A smart album's photos; `folder` (a map of one folder): only those inside it."""
    cell = min(max(float(cell), 0.1), 30.0)  # as map_points: a square of 0 degrees is no square
    extra, keep = _filter(kind, key, cell)
    where, params = in_folder(folder)
    rows = [r for r in mine(principal, where, params, extra=extra) if keep(r)]
    return {"kind": kind, "key": key, **page(_lights(rows), principal, offset, limit)}


def map_points(principal: Any, cell: float = 2.0, folder: str = "") -> dict[str, Any]:
    """Where the photos were taken, grouped in squares of `cell` degrees: count, middle, place, cover;
    `folder`: only the photos inside it (a map of one folder), with the same rights as the whole map."""
    cell = min(max(float(cell), 0.1), 30.0)
    extra = ", p.gps_lat, p.gps_lon, p.location_label, (p.thumb_webp IS NOT NULL) AS has_thumb, p.dominant_hex"
    where, params = in_folder(folder, "p.gps_lat IS NOT NULL AND p.gps_lon IS NOT NULL")
    rows = mine(principal, where, params, extra=extra)
    rows.sort(key=lambda r: -_time(r))
    cells: dict[str, list[Any]] = {}
    for r in rows:
        if -90 <= r["gps_lat"] <= 90 and -180 <= r["gps_lon"] <= 180:
            cells.setdefault(_cell_of(r["gps_lat"], r["gps_lon"], cell), []).append(r)
    points = []
    for key, members in _ranked(cells, MAX_POINTS):
        parts = [place_parts(m["location_label"] or "") for m in members]
        named = [n for n, _c in parts if n]
        countries = [c for _n, c in parts if c]
        months = sorted({_day(_time(m))[:7] for m in members}, reverse=True)
        points.append(
            {
                "key": key,
                "lat": round(sum(m["gps_lat"] for m in members) / len(members), 4),
                "lon": round(sum(m["gps_lon"] for m in members) / len(members), 4),
                "count": len(members),
                "place": max(set(named), key=named.count) if named else "",
                # the country of the offline place names ("" when none has one: the list's "Other places")
                "country": max(set(countries), key=countries.count) if countries else "",
                # the months its photos were taken in, newest first, and the first month
                "months": months[:MAX_MONTHS],
                "first": months[-1],
                # the cover is the newest photo whose small picture the index has: none wakes a drive
                "cover": _cover(next((m for m in members if m["has_thumb"]), members[0])),
            }
        )
    return {"cell": cell, "total": len(rows), "points": with_edges(points), **({"folder": folder} if folder else {})}


_SEARCHED = ("p.caption_text", "p.auto_tags_text", "p.location_label", "f.file_name", "p.ocr_text", "p.scene_tags_json")


def _like(word: str) -> str:
    return "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def search_rows(principal: Any, q: str) -> tuple[list[str], list[Any]]:
    """The words of `q` (at most MAX_WORDS) and the person's photos whose caption, tags, place, name
    or text read in them hold every one of them."""
    from backend.services import photo_edits_beside

    words = [w for w in (q or "").split() if w][:MAX_WORDS]
    if not words:
        return [], []
    side = photo_edits_beside.search_clause(principal)  # the words of the photos' sidecars, when kept there
    ors = [f"{col} LIKE ? ESCAPE '\\'" for col in _SEARCHED] + ([side] if side else [])
    one = "(" + " OR ".join(ors) + ")"
    where = " AND ".join(one for _ in words)
    params = [_like(w) for w in words for _ in ors]
    return words, mine(principal, where, params)


def search(principal: Any, q: str, offset: int = 0, limit: int = 200) -> dict[str, Any]:
    """Photos whose caption, tags, place, name or text read in them hold every word of `q`."""
    words, rows = search_rows(principal, q)
    return {"q": " ".join(words), **page(_lights(rows), principal, offset, limit)}


def of_ids(principal: Any, ids: set[int], offset: int = 0, limit: int = 200) -> dict[str, Any]:
    """A page of the photos with these ids (e.g. one person's), by day; a RAW file of a pair
    counts as its JPEG or HEIC."""
    rows, swaps = _one_per_shot(principal, light(principal, leave=scope(principal)), True)
    ids = set(ids) | {swaps[i] for i in ids if i in swaps}
    return page([r for r in _lights(rows) if r[0] in ids], principal, offset, limit)


def of_paths(principal: Any, paths: list[str]) -> dict[str, Light]:
    """{path: light row} for the photos at these paths that the index knows and the person may open;
    a RAW file whose JPEG or HEIC is among them too is left out (the pair is one photo)."""
    out: dict[str, Light] = {}
    for i in range(0, len(paths), _CHUNK):
        part = paths[i : i + _CHUNK]
        rows = light(principal, "f.canonical_path IN (" + ",".join("?" for _ in part) + ")", part)
        out.update({r[1]: r for r in _lights(rows)})
    kept = set(photo_raw_pairs.without_paired_raws(out))
    return {p: r for p, r in out.items() if p in kept}


def _favourite_rows(principal: Any) -> list[Light]:
    """The person's favourites (the viewer's star, kept in their own list of at most a few hundred
    paths) that are photos in the index, in folders their library shows."""
    from backend.services import kib_favorites, photo_edits_beside

    wanted = kib_favorites.load(principal)[: kib_favorites.MAX] + photo_edits_beside.sidecar_favourites(principal)
    if not wanted:
        return []
    # a RAW file starred before it had a JPEG beside it: the pair shows (as its JPEG or HEIC)
    wanted = list(dict.fromkeys([*wanted, *(lead for _id, lead in lead_of(principal, wanted).values())]))
    return _lights(mine(principal, "f.canonical_path IN (" + ",".join("?" for _ in wanted) + ")", wanted))


def favourites(principal: Any, offset: int = 0, limit: int = 200) -> dict[str, Any]:
    """A page of the person's favourite photos by day, from the index alone (no drive wakes)."""
    return page(_favourite_rows(principal), principal, offset, limit)


def favourite_ids(principal: Any) -> set[int]:
    """The file ids of the person's favourite photos that their library shows (a pair as its lead)."""
    return {r[0] for r in _favourite_rows(principal)}


def favourite_count(principal: Any) -> int:
    """How many favourite photos the person's library shows (the sidebar's count)."""
    return len(_favourite_rows(principal))


def overview(principal: Any) -> dict[str, Any]:
    """How many photos the person has in the index, and whether there is an index at all."""
    engine = photo_index._engine()
    indexed = os.path.exists(engine.db_path)
    if not indexed:
        return {"index": False, "photos": 0}
    # reuse cached snapshot when _version() (COUNT(*), MAX(file_id)) is unchanged
    snap = _snapshot(principal, fresh=False)
    return {"index": True, "photos": len(snap["rows"] if snap is not None else mine(principal))}
