"""Watch state both ways between Kiboto's Videos and Jellyfin (mkt-i): for each person who uses
Jellyfin on the TV, "watched" and where they stopped are kept the same in both.

- When: every few minutes (the scheduler), and a minute after a video stops in Kiboto's player
  (its last saved place), so the TV picks up where the browser left off.
- Matched by path: a video in Jellyfin is the file at the same place on the NAS (its folders given
  to Jellyfin, read from its container), so only videos both see are kept in step.
- Newest change wins: what was last agreed is written down per person and video
  (media_progress.db, jellyfin_agreed). A side that changed since is copied to the other; when both
  changed, the newer change wins (Kiboto's time of the place or mark, Jellyfin's last played time;
  a change Jellyfin keeps no time for, such as "not played", counts as seen now).
- Never wakes a drive: a video whose drive sleeps waits for a round when it is awake. Kiboto writes
  a place by the file's fingerprint, so that is read only then; "watched" and "not watched" are
  marks by path. Only videos the person may open in Kiboto (and may watch with an age limit) are
  touched, never one inside an encrypted folder.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any
from urllib.parse import quote

from backend.config import logger
from backend.services import jellyfin_tv, watch_progress

SYNC_EVERY_S = 300
AFTER_STOP_S = 60.0
SAME_S = 2.0  # places this close are the same place
TICKS = 10_000_000  # Jellyfin counts in ticks of 100 ns
PAGE = 500
MAX_ITEMS = 50_000
KINDS = "Movie,Episode,Video,MusicVideo"
EMPTY = {"position": 0.0, "finished": False, "at": 0.0, "duration": 0.0}
_lock = threading.Lock()
_timers: dict[str, threading.Timer] = {}
_timers_lock = threading.Lock()
_LAST = {"at": 0.0}


def same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return bool(a["finished"]) == bool(b["finished"]) and (
        bool(a["finished"]) or abs(float(a["position"]) - float(b["position"])) < SAME_S
    )


def _state(position: float, finished: bool, at: float, duration: float = 0.0) -> dict[str, Any]:
    done = bool(finished)
    return {"position": 0.0 if done else max(float(position), 0.0), "finished": done, "at": at, "duration": duration}


def kiboto_states(username: str) -> dict[str, dict[str, Any]]:
    """The person's watch state in Kiboto by path, with the time of its last change (database only)."""
    out: dict[str, dict[str, Any]] = {}
    for p in watch_progress.places(username):  # newest first: the newest place of a path wins
        if p["path"] not in out:
            out[p["path"]] = _state(p["position"], p["finished"], float(p["updated"] or 0), float(p["duration"] or 0))
    for path, mark in watch_progress.marks_for(username).items():
        base = out.get(path) or dict(EMPTY)
        if mark.get("finished") is None or float(mark.get("updated") or 0) < base["at"]:
            continue  # only taken off Continue watching, or older than the place
        out[path] = _state(0.0, bool(mark["finished"]), float(mark["updated"]), base["duration"])
    return out


def jellyfin_items(client: jellyfin_tv.Client, jf_id: str, table: list[tuple[str, str]]) -> dict[str, dict[str, Any]]:
    """The person's videos in Jellyfin by their path on this NAS: {id, position, finished, at, duration}."""
    out: dict[str, dict[str, Any]] = {}
    start = 0
    while start < MAX_ITEMS:
        params = {
            "userId": jf_id,
            "Recursive": "true",
            "IncludeItemTypes": KINDS,
            "Fields": "Path",
            "EnableUserData": "true",
            "EnableImages": "false",
            "StartIndex": str(start),
            "Limit": str(PAGE),
        }
        answer = client.call("GET", "/Items", params=params) or {}
        items = answer.get("Items") if isinstance(answer, dict) else None
        if not isinstance(items, list):
            break
        for it in items:
            path = jellyfin_tv.to_nas(str((it or {}).get("Path") or ""), table) if isinstance(it, dict) else ""
            if not path or not it.get("Id"):
                continue
            ud = it.get("UserData") or {}
            pos = float(ud.get("PlaybackPositionTicks") or 0) / TICKS
            at = jellyfin_tv._when(ud.get("LastPlayedDate"))
            out[path] = {
                **_state(pos, bool(ud.get("Played")), at, float(it.get("RunTimeTicks") or 0) / TICKS),
                "id": str(it["Id"]),
            }
        start += len(items)
        if len(items) < PAGE or start >= int(answer.get("TotalRecordCount") or 0):
            break
    return out


def agreed(username: str) -> dict[str, dict[str, Any]]:
    conn = watch_progress.connect()
    try:
        rows = conn.execute("SELECT * FROM jellyfin_agreed WHERE user=?", (username.lower(),)).fetchall()
    finally:
        conn.close()
    return {r["path"]: _state(r["position"], bool(r["finished"]), r["at"]) for r in rows}


def _agree(username: str, rows: list[tuple[str, dict[str, Any]]], now: float) -> None:
    if not rows:
        return
    conn = watch_progress.connect()
    try:
        conn.executemany(
            """INSERT INTO jellyfin_agreed (user, path, position, finished, at) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT (user, path) DO UPDATE SET position=excluded.position, finished=excluded.finished,
               at=excluded.at""",
            [(username.lower(), path, s["position"], int(s["finished"]), now) for path, s in rows],
        )
        conn.commit()
    finally:
        conn.close()


def decide(k: dict[str, Any], j: dict[str, Any], before: dict[str, Any] | None, now: float) -> str:
    """ "agree" (both the same), "to_jellyfin", "to_kiboto" or "keep" (nothing to do)."""
    if same(k, j):
        return "keep" if before is not None and same(before, k) else "agree"
    base = before if before is not None else EMPTY  # nothing agreed yet: a side never played did not change
    k_changed = not same(k, base)
    j_changed = not same(j, base)
    if k_changed and not j_changed:
        return "to_jellyfin"
    if j_changed and not k_changed:
        return "to_kiboto"
    # both changed (or nothing agreed yet): the newer change wins; one Jellyfin has no time for is new now
    return "to_jellyfin" if k["at"] > (j["at"] or now) else "to_kiboto"


def _to_kiboto(username: str, path: str, j: dict[str, Any], k: dict[str, Any]) -> None:
    if j["finished"]:
        watch_progress.mark(username, [path], "watched")
    elif j["position"] >= watch_progress.MIN_POSITION_S:
        watch_progress.put(username, path, j["position"], j["duration"] or k["duration"], finished=False)
    else:
        watch_progress.mark(username, [path], "unwatched")


def _to_jellyfin(client: jellyfin_tv.Client, jf_id: str, j: dict[str, Any], k: dict[str, Any]) -> None:
    body: dict[str, Any] = {
        "PlaybackPositionTicks": int(round(k["position"] * TICKS)),
        "Played": bool(k["finished"]),
    }
    if k["at"]:
        body["LastPlayedDate"] = jellyfin_tv.iso(k["at"])
    item, who = quote(j["id"], safe=""), quote(jf_id, safe="")
    client.first(
        "POST",
        [f"/UserItems/{item}/UserData", f"/Users/{who}/Items/{item}/UserData"],
        params={"userId": jf_id},
        body=body,
    )


def _gate(username: str, user: dict[str, Any]) -> Any:
    """Whether a video may be touched for this person: one they may open (and watch, with an age
    limit), not inside an encrypted folder, on a drive that is awake."""
    from backend.encrypted_places import inside_encrypted
    from backend.services import video_library, video_ratings
    from backend.services.path_access import indexed_path_checker

    readable = indexed_path_checker(jellyfin_tv.principal_of(user))
    rated = video_ratings.path_check(username)
    awake: dict[str, bool] = {}

    def ok(path: str) -> bool:
        if inside_encrypted(path) or not readable(path) or (rated is not None and not rated(path)):
            return False
        folder = os.path.dirname(path)
        if folder not in awake:
            awake[folder] = not video_library.asleep(folder)
        return awake[folder]

    return ok


def sync_person(
    client: jellyfin_tv.Client, table: list[tuple[str, str]], username: str, user: dict[str, Any], now: float
) -> dict[str, int]:
    """One person's watch state kept the same both ways. Returns how many went each way, and how many
    wait for their drive or could not be written."""
    jf_id = str(jellyfin_tv.person(username).get("jf_id") or "")
    counts = {"to_kiboto": 0, "to_jellyfin": 0, "waiting": 0}
    if not jf_id:
        return counts
    theirs = jellyfin_items(client, jf_id, table)
    ours, before = kiboto_states(username), agreed(username)
    gate = _gate(username, user)
    done: list[tuple[str, dict[str, Any]]] = []
    for path, j in theirs.items():
        k = ours.get(path) or dict(EMPTY)
        way = decide(k, j, before.get(path), now)
        if way == "keep" or (way == "agree" and path not in before and same(k, EMPTY)):
            continue  # never played on either side: nothing to write down
        if not gate(path):
            counts["waiting"] += way != "agree"
            continue
        try:
            if way == "to_kiboto":
                _to_kiboto(username, path, j, k)
            elif way == "to_jellyfin":
                _to_jellyfin(client, jf_id, j, k)
        except (OSError, ValueError, jellyfin_tv.JellyfinError) as e:
            logger.info("[TV] A watch state for %s waits for the next round: %s", username, e)
            counts["waiting"] += 1
            continue
        if way in counts:
            counts[way] += 1
        done.append((path, j if way == "to_kiboto" else k))
    _agree(username, done, now)
    return counts


def sync_all(now: float | None = None, only: str = "") -> dict[str, int]:
    """Every person who uses Jellyfin on the TV (or only `only`): their account in line, then their
    watch state. Nothing while Kiboto is not connected; Jellyfin not answering waits for the next round."""
    now = now or time.time()
    total = {"people": 0, "to_kiboto": 0, "to_jellyfin": 0, "waiting": 0}
    if not jellyfin_tv.connected():
        return total
    with _lock:
        try:
            using = jellyfin_tv.keep_everyone()
            client, c = jellyfin_tv.signed_in()
        except jellyfin_tv.JellyfinError as e:
            logger.info("[TV] Jellyfin's watch state waits for the next round: %s", e)
            return total
        users, table = jellyfin_tv._users(), jellyfin_tv.mounts(c)
        for username in using:
            if only and username != only.lower():
                continue
            try:
                counts = sync_person(client, table, username, users.get(username) or {}, now)
            except jellyfin_tv.JellyfinError as e:
                logger.info("[TV] %s's watch state waits for the next round: %s", username, e)
                continue
            total["people"] += 1
            for k, v in counts.items():
                total[k] += v
        jellyfin_tv._update({"synced_at": now})
    return total


def due(now: float) -> bool:
    """Every few minutes, while Kiboto is connected to Jellyfin (read from the data folder only)."""
    if now - _LAST["at"] < SYNC_EVERY_S or not jellyfin_tv.connected():
        return False
    _LAST["at"] = now
    return True


def soon(username: str) -> None:
    """A minute after the person's last saved place (the video stopped), their watch state goes to
    Jellyfin; each new place starts the minute again. Nothing for someone not using it."""
    name = (username or "").lower()
    rec = jellyfin_tv.person(name) if name else {}
    if not name or not jellyfin_tv.connected() or not (rec.get("on") or rec.get("qc")):
        return
    with _timers_lock:
        old = _timers.pop(name, None)
        if old is not None:
            old.cancel()
        timer = threading.Timer(AFTER_STOP_S, _after_stop, args=(name,))
        timer.daemon = True
        _timers[name] = timer
        timer.start()


def _after_stop(username: str) -> None:
    with _timers_lock:
        _timers.pop(username, None)
    try:
        sync_all(only=username)
    except (OSError, ValueError, RuntimeError) as e:
        logger.info("[TV] %s's watch state waits for the next round: %s", username, e)
