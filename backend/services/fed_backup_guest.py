"""Friends' Kiboto F4 (ADR 0028): this box's backups kept on a friend's box (the box that is given space).

A backup to a friend's box is an off-site backup like any other (offsite_backup, restic): restic
encrypts here with this box's own key, so the friend's box never reads it; the recovery kit holds that
key as for every backup. What a friend's box adds:

- **Its place and sign-in come from the friend**: `fbk.open` over the link answers the account's
  address on the friend's federation listener and its password (kept sealed with the backup, never
  shown) and the friend's terms.
- **Cooperative limits and hours**: this box's own hours and speed, and the friend's *Accept between*
  and *At most N Mbit/s*; the lower speed and the hours both allow apply (the friend's when they do
  not meet). restic stops at the hours' end and goes on in the next window (offsite_backup.run_due).
  On another network restic goes out only through the friend's tunnel here (F3).
- **Tidying**: the friend's server only adds, so old versions are dropped in its tidy window: once a
  month, or at 90 % full, this box asks for it (`fbk.tidy`) and prunes with its own rules
  (offsite_backup.prune_at), then says it is done.
- **Watching** (hourly): no backup in 3 days, the friend's box away 7 days, the weekly check (2 % of
  the data read back) failed, the newest version this box remembers missing there (a rollback), the
  space nearly full. Each once, until it clears.
- **A first backup on a disk**: the first copy goes to a USB disk here, carried to the friend, taken in
  there; then the backup moves to the friend's address and sends only changes.
- **The end**: when the friend stops giving space or the boxes unpair, the backup there is kept 30 days;
  this box says so and stops sending.

Records: data/federation/backups_to.json (this machine's alone)."""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.services import fed_pairing, offsite_backup, peer_link
from backend.services.peer_link import LinkError

TO_FILE = os.path.join(DATA_DIR, peer_link.FED_DIR, "backups_to.json")
REPO_PREFIX = "friend-"
SEED_PREFIX = "kiboto-friend-seed-"
CHECK_PERCENT = 2
CHECK_EVERY_SECS = 7 * 86400
NO_BACKUP_SECS = 3 * 86400
AWAY_SECS = 7 * 86400
TIDY_EVERY_SECS = 28 * 86400
TIDY_FULL = 0.90
SPACE_WARN = 0.80
KEEP_SECS = 30 * 86400
ALERTS = ("no_backup", "away", "check_failed", "rollback", "space", "ended")
_ID = re.compile(r"^[a-f0-9]{16}$")
_busy: set[str] = set()
_lock = threading.Lock()
# run after this box pruned in a friend's tidy window, with the friend's box id and the window's address
# (F5: the friend backup code's old keys are removed there, since the server only adds otherwise)
AFTER_TIDY: list[Any] = []


def _spawn(target: Any, name: str, *args: Any) -> None:
    """The weekly check runs beside the hourly look (tests/conftest.py keeps it from starting for real)."""
    threading.Thread(target=target, args=args, daemon=True, name=name).start()


# --- what is kept ------------------------------------------------------------------------------------
def _load() -> dict[str, dict[str, Any]]:
    data = read_json(TO_FILE, {})
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if _ID.match(str(k)) and isinstance(v, dict)}


@json_locked(lambda *a, **k: TO_FILE)
def _change(change: Any) -> Any:
    data = _load()
    out = change(data)
    os.makedirs(os.path.dirname(TO_FILE), mode=0o700, exist_ok=True)
    atomic_write_json(TO_FILE, data)
    return out


def _put(peer: str, **fields: Any) -> dict[str, Any]:
    def put(data: dict[str, dict[str, Any]]) -> dict[str, Any]:
        rec = data.setdefault(peer, {})
        rec.update(fields)
        return dict(rec)

    return _change(put)


def record(peer: str) -> dict[str, Any] | None:
    """This box's record of its backup to that friend's box (a copy), None when there is none."""
    rec = _load().get(peer)
    return dict(rec) if rec is not None else None


def forget(peer: str) -> None:
    """Drops the record of a backup to that friend's box (F5: a connect that did not open it)."""
    _change(lambda data: data.pop(peer, None))


def set_fields(peer: str, **fields: Any) -> dict[str, Any]:
    """Sets fields of the record of a backup to a friend's box (F5: the friend backup code's key)."""
    return _put(peer, **fields)


def repo_id(peer: str) -> str:
    return REPO_PREFIX + str(peer)[:8]


def _repo(peer: str) -> dict[str, Any] | None:
    try:
        return offsite_backup.get_repo(repo_id(peer))
    except KeyError:
        return None


# --- the friend's terms and this box's own ------------------------------------------------------------
def _hours(window: dict[str, int] | None) -> set[int]:
    if not window:
        return set(range(24))
    start, end = int(window["from"]) % 24, int(window["to"]) % 24
    return {h % 24 for h in range(start, start + ((end - start) % 24 or 24))}


def meet(mine: dict[str, int] | None, theirs: dict[str, int] | None) -> dict[str, int] | None:
    """The hours both allow, as one window (the longest run of them); the friend's when they do not
    meet; None for any time."""
    both = _hours(mine) & _hours(theirs)
    if len(both) == 24:
        return None
    if not both:
        return theirs
    best: tuple[int, int] = (0, 0)
    for start in both:
        if (start - 1) % 24 in both:
            continue
        length = 0
        while (start + length) % 24 in both and length < 24:
            length += 1
        best = max(best, (length, -start))
    start, length = -best[1], best[0]
    return {"from": start, "to": (start + length) % 24}


def lower(mine: int, theirs: int) -> int:
    """The lower of two speeds in Mbit/s (0: no limit)."""
    given = [int(x) for x in (mine, theirs) if int(x or 0) > 0]
    return min(given) if given else 0


def kib(mbit: int) -> int:
    """Mbit/s as restic's KiB/s."""
    return int(mbit) * 125_000 // 1024


def place(link: dict[str, Any], path: str) -> str:
    """The restic address of an account on a friend's box: its listener and the path it answered."""
    return _address("", link, path)


def _address(peer: str, link: dict[str, Any], path: str) -> str:
    base = str(link.get("url") or "").rstrip("/")
    if not base.startswith("http://") or not path.startswith("/fed/v1/"):
        raise LinkError("refused", "The friend's box answered with an address this box does not use.")
    return f"rest:{base}{path}"


def _proxy(link: dict[str, Any]) -> str | None:
    """The friend's tunnel here, when the boxes are on different networks (F3); None otherwise."""
    if str(link.get("transport") or "") != "headscale":
        return None
    from backend.services import fed_tunnel

    return fed_tunnel.proxy(str(link.get("fed_tunnel") or ""))


def _apply(peer: str, rec: dict[str, Any], terms: dict[str, Any], link: dict[str, Any]) -> None:
    """The hours, speed and way out the backup runs with now (the friend's terms may have changed)."""
    window = meet(rec.get("window"), terms.get("window"))
    mbit = lower(int(rec.get("mbit") or 0), int(terms.get("mbit") or 0))
    limits = {"up_kib": kib(mbit), "down_kib": kib(mbit)} if mbit else None
    proxy = None if rec.get("seeding") else _proxy(link)
    offsite_backup.set_friend_fields(
        repo_id(peer), friend=peer, window=window, limits=limits, http_proxy=proxy, check_percent=CHECK_PERCENT
    )


def _open(peer: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Asks the friend's box for the account (fbk.open): (its answer, the link)."""
    link = peer_link.link(peer)
    if link is None or link.get("origin") != "friend":
        raise LinkError("not_found", "No friend's box with that id is paired here.")
    said = peer_link.call(peer, "fbk.open", {})
    if not isinstance(said, dict) or said.get("error"):
        raise LinkError(str((said or {}).get("reason") or "refused"), str((said or {}).get("error") or "Refused."))
    return said, link


def _disk_folder(path: str, peer: str) -> str:
    real = os.path.realpath(str(path or ""))
    if not real.startswith("/mnt/disks/") or not os.path.isdir(real):
        raise LinkError("bad_disk", "Choose a USB disk for the first copy.")
    return os.path.join(real, SEED_PREFIX + peer[:8])


# --- starting, changing, stopping --------------------------------------------------------------------
def start(
    peer: str,
    paths: list[str],
    apps: bool = False,
    window: dict[str, int] | None = None,
    mbit: int = 0,
    keep: dict[str, int] | None = None,
    seed_disk: str = "",
    actor: str = "",
) -> dict[str, Any]:
    """Starts (or changes) backing up to a friend's box. With `seed_disk` the first copy goes to that
    USB disk; it is taken in on the friend's box and then the backup moves there."""
    if not peer_link.friends_enabled():
        raise LinkError("off", "Turn on Friends' Kiboto first.")
    said, link = _open(peer)
    old = _repo(peer)
    if old and (_load().get(peer) or {}).get("seeding"):
        seeding, location = True, str(old["location"])  # still waiting for the disk to be taken in
    elif seed_disk and old is None:
        seeding, location = True, _disk_folder(seed_disk, peer)
    else:
        seeding, location = False, _address(peer, link, str(said.get("path") or ""))
    hour = int((window or {}).get("from", 2)) if window else 2
    rest_user = "" if seeding else str(said.get("user") or "")
    rest_password = "" if seeding else str(said.get("password") or "")
    try:
        offsite_backup.save_repo(
            repo_id(peer),
            f"{link.get('name') or 'Friend'}'s Kiboto",
            location,
            paths,
            keep=keep,
            hour=hour,
            rest_user=rest_user,
            rest_password=rest_password,
            apps=apps,
        )
    except ValueError as e:
        raise LinkError("bad_backup", str(e)) from None
    rec = _put(
        peer,
        name=str(link.get("name") or "")[:64],
        window=window,
        mbit=int(mbit or 0),
        terms=_terms(said),
        seen_at=time.time(),
        seeding=seeding,
    )
    if not old:
        _put(peer, created_at=time.time(), alerts={}, ended_until=None)
    _apply(peer, rec, rec["terms"], link)
    peer_link.audit(
        "federation.backup_to", f"{link.get('name')}: {'first copy on a disk' if seeding else 'started'}", actor
    )
    return shown(peer)


def _terms(said: dict[str, Any]) -> dict[str, Any]:
    keys = ("quota", "used", "used_at", "window", "mbit", "paused", "last_tidy", "snapshots", "ends_at", "seeded_at")
    return {k: said.get(k) for k in keys}


def adopt(peer: str, said: dict[str, Any]) -> dict[str, Any]:
    """A backup on a friend's box found again with the friend backup code (F5, a new box): kept here
    like one this box started, its terms as the friend's box answered, without a schedule until its
    owner sets one (Change)."""
    link = peer_link.link(peer) or {}
    rec = _put(peer, name=str(link.get("name") or "")[:64], terms=_terms(said), seen_at=time.time(), seeding=False)
    if not rec.get("created_at"):
        rec = _put(peer, created_at=time.time(), alerts={}, ended_until=None)
    _apply(peer, rec, rec["terms"], link)
    return shown(peer)


def seeded(peer: str, actor: str = "") -> dict[str, Any]:
    """The friend's box took in the first copy: the backup moves to the friend's address."""
    rec = _load().get(peer) or {}
    if not rec.get("seeding"):
        raise LinkError("not_seeding", "This backup is not waiting for a disk.")
    said, link = _open(peer)
    if not said.get("seeded_at"):
        raise LinkError("not_taken_in", "{box} has not taken in the disk yet.".format(box=link.get("name")))
    location = _address(peer, link, str(said.get("path") or ""))
    offsite_backup.move_repo(repo_id(peer), location, str(said.get("user") or ""), str(said.get("password") or ""))
    rec = _put(peer, seeding=False, terms=_terms(said), seen_at=time.time())
    _apply(peer, rec, rec["terms"], link)
    peer_link.audit("federation.backup_to", f"{link.get('name')}: the first copy was taken in", actor)
    return shown(peer)


def stop(peer: str, actor: str = "") -> None:
    """Stops backing up to that box. What it keeps there stays until its owner ends the space; the key
    stays here (the recovery kit opens it)."""
    offsite_backup.cancel(repo_id(peer))
    offsite_backup.delete_repo(repo_id(peer))
    name = str((_load().get(peer) or {}).get("name") or "")
    _change(lambda data: data.pop(peer, None))
    peer_link.audit("federation.backup_to_stopped", name, actor)


# --- tidying ----------------------------------------------------------------------------------------------
def tidy(peer: str, now: float | None = None) -> bool:
    """Asks the friend's box for its tidy window and prunes there with this backup's own rules. True when
    it pruned; LinkError when the friend's box refused (not due, no snapshot)."""
    now = time.time() if now is None else now
    repo = _repo(peer)
    link = peer_link.link(peer)
    if repo is None or link is None:
        raise LinkError("not_found", "No backup to that box here.")
    with _lock:
        if peer in _busy:
            raise LinkError("busy", "That backup is busy.")
        _busy.add(peer)
    try:
        said = peer_link.call(peer, "fbk.tidy", {})
        if not isinstance(said, dict) or not str(said.get("path") or "").startswith("/fed/v1/tidy/"):
            raise LinkError("refused", "The friend's box did not open its tidy window.")
        try:
            done = offsite_backup.prune_at(repo_id(peer), _address(peer, link, said["path"]))
            for hook in list(AFTER_TIDY):
                hook(peer, _address(peer, link, said["path"]))
        except offsite_backup.ResticError as e:
            raise LinkError("tidy_failed", f"The tidy did not finish: {e}") from None
        finally:
            try:
                peer_link.call(peer, "fbk.tidy_done", {})
            except LinkError as e:
                logger.info("[Federation] the friend's box was not told the tidy ended: %s", e.key)
        _put(peer, last_tidy=now, tidy_result="ok" if done else "held")
        return done
    finally:
        _busy.discard(peer)


def _tidy_due(rec: dict[str, Any], now: float) -> bool:
    terms = rec.get("terms") or {}
    quota, used = int(terms.get("quota") or 0), int(terms.get("used") or 0)
    full = bool(quota) and used >= TIDY_FULL * quota
    return full or now - float(rec.get("last_tidy") or rec.get("created_at") or now) >= TIDY_EVERY_SECS


# --- watching ---------------------------------------------------------------------------------------------
def alerts(rec: dict[str, Any], repo: dict[str, Any] | None, now: float) -> list[str]:
    """What is wrong with a backup to a friend's box now (ALERTS)."""
    out: list[str] = []
    if rec.get("ended_until"):
        return ["ended"]
    last = float((repo or {}).get("last_backup") or 0) or float(rec.get("created_at") or now)
    if repo is not None and not rec.get("seeding") and now - last > NO_BACKUP_SECS:
        out.append("no_backup")
    if now - float(rec.get("seen_at") or now) > AWAY_SECS:
        out.append("away")
    if (repo or {}).get("check_failed"):
        out.append("check_failed")
    if rec.get("rollback"):
        out.append("rollback")
    terms = rec.get("terms") or {}
    if int(terms.get("quota") or 0) and int(terms.get("used") or 0) >= SPACE_WARN * int(terms["quota"]):
        out.append("space")
    return out


WORDS = {
    "no_backup": ("A backup to a friend's box is late", "No backup reached {box} in 3 days."),
    "away": ("A friend's box is away", "{box} has not answered for 7 days. Your backups there wait."),
    "check_failed": ("A backup on a friend's box failed its check", "The weekly check of your backup on {box} failed."),
    "rollback": (
        "A backup on a friend's box went back",
        "The newest version this box sent to {box} is not there any more. Its backup may have been put back.",
    ),
    "space": ("A friend's backup space is nearly full", "Your backup on {box} uses most of the space it was given."),
    "ended": ("A friend's box no longer keeps your backup", "{box} keeps your backup until {until}, then deletes it."),
}


def _tell(kind: str, box: str, until: str = "") -> None:
    from backend.services.notifications import send_notification
    from backend.state import event_text

    title, msg = WORDS[kind]
    params = {"box": box, "until": until}
    try:
        send_notification(
            title,
            msg.format(**params),
            level="info" if kind == "ended" else "warning",
            event_type="backup",
            dedup_key=f"friend_backup:{kind}:{box}",
            text={**event_text(f"backup_friend_{kind}", **params), "kind": f"backup_friend_{kind}", "link": "backup"},
        )
    except (OSError, RuntimeError, ValueError):
        logger.debug("[Federation] the notification was not sent", exc_info=True)


def _watch(peer: str, rec: dict[str, Any], now: float) -> None:
    found = alerts(rec, _repo(peer), now)
    kept = dict(rec.get("alerts") or {})
    name = str(rec.get("name") or "")
    until = time.strftime("%Y-%m-%d", time.localtime(float(rec.get("ended_until") or now)))
    for kind in found:
        if kind not in kept:
            kept[kind] = now
            _tell(kind, name, until)
    kept = {k: v for k, v in kept.items() if k in found}
    _put(peer, alerts=kept)


def _check(peer: str, now: float) -> None:
    """The weekly check (2 % read back) and the rollback watch, in the background."""
    rid = repo_id(peer)
    try:
        offsite_backup.check_now(rid, CHECK_PERCENT)
    except (offsite_backup.ResticError, offsite_backup.BusyError, KeyError) as e:
        logger.info("[Federation] the weekly check of a backup on a friend's box: %s", e)
    rec = _load().get(peer) or {}
    try:
        ids = [s["full_id"] for s in offsite_backup.snapshots(rid)]
    except (offsite_backup.ResticError, KeyError, ValueError):
        ids = []
    if ids:
        remembered = str(rec.get("newest") or "")
        _put(peer, newest=ids[0], rollback=bool(remembered) and remembered not in ids, checked_at=now)
    else:
        _put(peer, checked_at=now)


def look_one(peer: str, rec: dict[str, Any], now: float) -> None:
    link = peer_link.link(peer)
    ended_until = float(rec.get("ended_until") or 0)
    if _repo(peer) is None or (ended_until and now > ended_until):
        _change(lambda data: data.pop(peer, None))  # stopped on the Backups page, or deleted there
        return
    if link is None or ended_until:
        _watch(peer, rec, now)
        return
    try:
        said = peer_link.call(peer, "fbk.state", {})
        if isinstance(said, dict) and said.get("given"):
            rec = _put(peer, terms=_terms(said), seen_at=now)
            if said.get("ends_at") and not rec.get("ended_until"):
                rec = ended(peer, float(said["ends_at"]))
            elif rec.get("seeding") and said.get("seeded_at"):
                seeded(peer)
                rec = _load().get(peer) or rec
        _apply(peer, rec, rec.get("terms") or {}, link)
    except LinkError as e:
        logger.info("[Federation] a friend's box did not say how its backup space is: %s", e.key)
    if not rec.get("seeding") and not rec.get("ended_until"):
        if now - float(rec.get("checked_at") or rec.get("created_at") or now) >= CHECK_EVERY_SECS:
            _spawn(_check, "fed-backup-check", peer, now)
        elif _tidy_due(rec, now):
            try:
                tidy(peer, now)
            except LinkError as e:
                _put(peer, last_tidy_try=now, tidy_result=e.key)
    _watch(peer, _load().get(peer) or rec, now)


def hourly(now: float | None = None) -> int:
    """The scheduler's look at each backup to a friend's box. Nothing while Friends' Kiboto is off."""
    data = _load()
    if not data or not peer_link.friends_enabled():
        return 0
    now = time.time() if now is None else now
    for peer, rec in data.items():
        try:
            look_one(peer, rec, now)
        except (LinkError, OSError, RuntimeError, ValueError) as e:
            logger.warning("[Federation] the look at a backup to a friend's box failed: %s", e)
    return len(data)


# --- the end -----------------------------------------------------------------------------------------------
def ended(peer: str, until: float) -> dict[str, Any]:
    """The friend's box keeps the backup until `until` and takes no more: this box stops sending."""
    rid = repo_id(peer)
    offsite_backup.cancel(rid)
    try:
        repo = offsite_backup.get_repo(rid)
        offsite_backup.save_repo(
            rid,
            repo["name"],
            repo["location"],
            repo.get("paths") or [],
            keep=repo.get("keep"),
            hour=None,
            apps=repo.get("apps"),
        )
    except (KeyError, ValueError) as e:  # no such backup here any more: only the end is kept
        logger.info("[Federation] a friend's space ended for a backup this box no longer has: %s", e)
    return _put(peer, ended_until=until)


def _op_ended(peer: str, args: dict[str, Any], _link: dict[str, Any]) -> dict[str, Any]:
    """The friend's box stopped giving space (fed_backup.end)."""
    if peer not in _load():
        return {"ok": True}
    try:
        until = float(args.get("until") or 0)
    except (TypeError, ValueError):
        until = 0.0
    ended(peer, min(max(until, time.time()), time.time() + KEEP_SECS))
    return {"ok": True}


peer_link.OPS["fbk.ended"] = (_op_ended, "known")


def on_unpair(peer: str) -> None:
    """fed_pairing.ON_UNPAIR: the friend's box keeps the backup 30 days (decision 8)."""
    if peer in _load():
        ended(peer, time.time() + KEEP_SECS)


# --- what the page shows -----------------------------------------------------------------------------------
def shown(peer: str) -> dict[str, Any]:
    rec = _load().get(peer) or {}
    repo = _repo(peer) or {}
    terms = rec.get("terms") or {}
    return {
        "peer": peer,
        "name": rec.get("name") or "",
        "repo": repo_id(peer) if repo else "",
        "paths": repo.get("paths") or [],
        "apps": bool(repo.get("apps")),
        "keep": repo.get("keep") or {},
        "last_backup": repo.get("last_backup"),
        "last_result": str(repo.get("last_result") or "")[:200],
        "running": offsite_backup.busy(repo_id(peer)) if repo else False,
        "window": rec.get("window"),
        "mbit": int(rec.get("mbit") or 0),
        "runs_window": repo.get("window"),
        "runs_mbit": lower(int(rec.get("mbit") or 0), int(terms.get("mbit") or 0)),
        "terms": terms,
        "seeding": bool(rec.get("seeding")),
        "seed_folder": str(repo.get("location") or "") if rec.get("seeding") else "",
        "alerts": sorted((rec.get("alerts") or {}).keys()),
        "last_tidy": rec.get("last_tidy"),
        "tidy_result": rec.get("tidy_result") or "",
        "checked_at": rec.get("checked_at"),
        "ended_until": rec.get("ended_until"),
        "seen_at": rec.get("seen_at"),
    }


def status() -> list[dict[str, Any]]:
    return [shown(p) for p in sorted(_load())]


if on_unpair not in fed_pairing.ON_UNPAIR:
    fed_pairing.ON_UNPAIR.append(on_unpair)
