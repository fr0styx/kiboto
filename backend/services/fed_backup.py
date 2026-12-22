"""Friends' Kiboto F4 (ADR 0028): space on this box for a friend's encrypted backups (the box that gives).

A friend's box this box allows *Keep backups* (its trust, F2) may keep restic backups here, once an
administrator gives it space:

- **A folder of its own** on a pool, `<pool>/kiboto-friend-<8 hex>`, made with the existing shared-folder
  host operation (a dataset or subvolume where the pool makes them, never on the system disk) with the
  size as its folder limit where the filesystem keeps one; its REST server (fed_backup_server) refuses
  more than the size in every case (`--max-size`). It sits at the pool's top so the existing snapshot
  operation can take it on its own.
- **Its server**: append-only, private, reached only through the federation listener
  (/fed/v1/backup/<account>/..., fed_backup_proxy), with the account's own random password. restic
  encrypts on the friend's box; this box never holds its key and sees only sizes and times.
- **Its terms**, set here and sent to the friend's box over the link: the hours it is taken in
  (*Accept between*) and a speed (*At most N Mbit/s*); the friend's box keeps the lower of its own and
  these, and the listener holds to them as well. *Pause* stops the server.
- **Used and size**: read inside the server after it was written to (never by waking the drives for
  it); both boxes are told once at 80 % and once at 95 %.
- **The tidy window** (decision 4): once a month, or at 90 % full, when the friend's box asks, this box
  takes a snapshot of the folder (kept 30 days, held so it is not deleted by mistake) and opens a
  second server without append-only for that account alone, for at most two hours; the friend's box
  prunes with its own rules. Without a snapshot (a pool that keeps none) it is refused unless the
  administrator allowed tidying without one. *Put back as it was on ...* rolls the folder back to such a
  snapshot.
- **A first backup on a disk** (seeding): a restic repository the friend made on a USB disk at home is
  copied in, once, while the account holds none; afterwards only changes travel.
- **After unpairing** (decision 8): the friend's backup is kept 30 days, read only, then deleted; its
  owner is told. Block locks it at once (nothing opens it). The administrator may copy it to a disk for
  the friend, or delete it earlier. *Stop giving space* does the same for a friend still paired.

Records live in data/federation/backups_given.json (this machine's alone, never in a settings backup).
Nothing runs while Friends' Kiboto is off; nothing is given until an administrator gives it."""

from __future__ import annotations

import ipaddress
import os
import re
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from backend import secret_box
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.services import fed_backup_server as server
from backend.services import fed_pairing, peer_link
from backend.services.peer_link import LinkError

GIVEN_FILE = os.path.join(DATA_DIR, peer_link.FED_DIR, "backups_given.json")
NEED = "backups"  # the trust (F2) a friend's box needs here
FOLDER_PREFIX = "kiboto-friend-"
SNAP_TAG = "@friend-"
KEEP_SECS = 30 * 86400  # after unpairing, and the tidy window's snapshots
TIDY_SECS = 2 * 3600
TIDY_EVERY_SECS = 28 * 86400  # "once a month"
TIDY_FULL = 0.90
WARN_AT = (80, 95)
GB = 1024**3
MAX_GB = 1 << 20
MAX_MBIT = 100_000
DISK_ROOT = "/mnt/disks/"  # USB disks: seeding in, copying out
_SHORT = re.compile(r"^[a-f0-9]{8}$")
_ID = re.compile(r"^[a-f0-9]{16}$")

NOT_GIVEN = "{box} hasn't given this box space for its backups yet."
ENDED = "{box} no longer takes new backups from this box."

_traffic: dict[str, int] = {}  # account short -> bytes written through the listener since the last measure
_copies: dict[str, str] = {}  # account short -> the copy running for it ("seed" or "out")
_lock = threading.Lock()


def _spawn(target: Any, name: str, *args: Any) -> None:
    """Put-back and disk copies run beside the request (tests/conftest.py keeps them from starting for real)."""
    threading.Thread(target=target, args=args, daemon=True, name=name).start()


class Refused(Exception):
    """The listener refuses a request for a friend's backup: an HTTP status and a short reason."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


# --- what is kept ------------------------------------------------------------------------------------
def _load() -> dict[str, dict[str, Any]]:
    data = read_json(GIVEN_FILE, {})
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if _ID.match(str(k)) and isinstance(v, dict)}


@json_locked(lambda *a, **k: GIVEN_FILE)
def _change(change: Any) -> Any:
    data = _load()
    out = change(data)
    os.makedirs(os.path.dirname(GIVEN_FILE), mode=0o700, exist_ok=True)
    atomic_write_json(GIVEN_FILE, data)
    return out


def _put(peer: str, **fields: Any) -> dict[str, Any]:
    def put(data: dict[str, dict[str, Any]]) -> dict[str, Any]:
        rec = data.get(peer)
        if rec is None:
            raise LinkError("not_given", "No space is given to that box here.")
        rec.update(fields)
        return dict(rec)

    return _change(put)


def given(peer: str) -> dict[str, Any] | None:
    return _load().get(peer)


def records() -> dict[str, dict[str, Any]]:
    """Every space given here, by the friend's box id, deleted ones included (as kept)."""
    return _load()


def short_of(peer: str, rec: dict[str, Any] | None = None) -> str:
    """The account's 8 hex signs (its folder, server and REST user): the first 8 of the friend's box id,
    or of the box it belonged to before a restore from the friend backup code moved it (F5, `short`)."""
    found = rec if rec is not None else (_load().get(str(peer or "")) or {})
    return str(found.get("short") or peer or "")[:8]


def by_user(user: str) -> tuple[str, dict[str, Any]]:
    """The friend's box and its record for a REST account (kbf<8 hex>); KeyError for none."""
    for peer, rec in _load().items():
        if server.user_of(short_of(peer, rec)) == user:
            return peer, rec
    raise KeyError(user)


def set_fields(peer: str, **fields: Any) -> dict[str, Any]:
    """Sets fields of a space given here (F5: the friend backup code's lookup and proof); LinkError
    "not_given" when there is none."""
    return _put(peer, **fields)


def move(old: str, new: str, name: str, fingerprint: str) -> dict[str, Any]:
    """A restore from the friend backup code (F5): the space given to `old` now belongs to `new`, the
    friend's new box. The account keeps its folder and REST user and gets a new password (the lost box's
    no longer signs in; its server is made anew with it); a lock, an end or a tidy window of the old box's
    is lifted. The record as kept."""

    def moved(data: dict[str, dict[str, Any]]) -> dict[str, Any]:
        rec = data.get(old)
        if rec is None or rec.get("deleted"):
            raise LinkError("not_given", "No space is given to that box here.")
        if new in data and not data[new].get("deleted"):
            raise LinkError("already", "That box has space here already.")
        data.pop(old)
        rec.update(short=short_of(old, rec), name=str(name or "")[:64], fingerprint=fingerprint)
        rec.update(locked=False, ends_at=None, why="", tidy_until=None, restored_at=time.time())
        rec["reached_from"] = reached_from(peer_link.link(new))  # never the lost box's address
        rec["password"] = secret_box.seal(secrets.token_urlsafe(32))
        data[new] = rec
        return dict(rec)

    rec = _change(moved)
    server.remove(short_of(new, rec))  # the next server is made with the new password
    if not rec.get("paused"):
        server.ensure(short_of(new, rec), rec["folder"], int(rec["quota"]), _password(rec))
    return rec


# --- checking what is asked ----------------------------------------------------------------------------
def _need_on() -> None:
    if not peer_link.friends_enabled():
        raise LinkError("off", "Turn on Friends' Kiboto first.")


def _friend(peer: str) -> dict[str, Any]:
    rec = peer_link.link(peer)
    if rec is None or rec.get("origin") != "friend":
        raise LinkError("not_found", "No friend's box with that id is paired here.")
    return rec


def _gb(value: Any) -> int:
    try:
        gb = int(value)
    except (TypeError, ValueError):
        gb = 0
    if not 1 <= gb <= MAX_GB:
        raise LinkError("bad_size", f"Give between 1 and {MAX_GB} GB.")
    return gb * GB


def window_of(value: Any) -> dict[str, int] | None:
    """{"from": h, "to": h} with whole hours, or None for any time (also when both are the same)."""
    if not isinstance(value, dict):
        return None
    try:
        start, end = int(value.get("from", "")), int(value.get("to", ""))
    except (TypeError, ValueError):
        raise LinkError("bad_window", "The hours are whole hours from 0 to 23.") from None
    if not (0 <= start <= 23 and 0 <= end <= 23):
        raise LinkError("bad_window", "The hours are whole hours from 0 to 23.")
    return None if start == end else {"from": start, "to": end}


def mbit_of(value: Any) -> int:
    try:
        mbit = int(value or 0)
    except (TypeError, ValueError):
        mbit = -1
    if not 0 <= mbit <= MAX_MBIT:
        raise LinkError("bad_speed", f"A speed is between 0 (no limit) and {MAX_MBIT} Mbit/s.")
    return mbit


def _pal() -> Any:
    from backend.hardware.pal_storage import get_storage_platform

    return get_storage_platform()


def pools() -> list[dict[str, Any]]:
    """The pools a friend's space may go on: mounted, writable, with whether they keep snapshots."""
    out = []
    for p in _pal().list_pools():
        if p.read_only or p.locked or not p.mountpoint:
            continue
        out.append(
            {
                "id": p.id,
                "name": p.name,
                "fs_type": p.fs_type,
                "free_bytes": int(p.free_bytes or 0),
                "snapshots": p.fs_type in ("zfs", "btrfs"),
            }
        )
    return out


# --- giving, changing, pausing, ending --------------------------------------------------------------
def give(
    peer: str,
    gb: Any,
    pool_id: str = "",
    window: Any = None,
    mbit: Any = 0,
    untidy_ok: bool = False,
    actor: str = "",
) -> dict[str, Any]:
    """Gives a friend's box space here, or changes what it was given (size, hours, speed, tidying
    without a snapshot). The pool is chosen once. The record as the page shows it."""
    _need_on()
    link = _friend(peer)
    if not peer_link.allowed(link, NEED):
        raise LinkError(
            "no_trust", "First allow {box} to keep its encrypted backups here.".format(box=link.get("name"))
        )
    quota, hours, speed = _gb(gb), window_of(window), mbit_of(mbit)
    rec = given(peer)
    if rec is None or rec.get("deleted"):
        rec = _make(peer, link, quota, pool_id, hours, speed, bool(untidy_ok))
        peer_link.audit("federation.backup_given", f"{link.get('name')}: {quota // GB} GB", actor)
        return shown(peer, rec)
    if quota != int(rec.get("quota") or 0):
        try:
            _pal().set_share_limit(rec["folder"], quota)
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[Federation] the friend's folder limit was not changed: %s", e)
    rec = _put(
        peer,
        quota=quota,
        window=hours,
        mbit=speed,
        untidy_ok=bool(untidy_ok),
        ends_at=None,
        why="",
        reached_from=reached_from(link),
    )
    if not rec.get("paused"):
        server.ensure(short_of(peer), rec["folder"], quota, _password(rec))
    peer_link.audit("federation.backup_changed", f"{link.get('name')}: {quota // GB} GB", actor)
    return shown(peer, rec)


def _make(
    peer: str, link: dict[str, Any], quota: int, pool_id: str, hours: dict[str, int] | None, speed: int, untidy: bool
) -> dict[str, Any]:
    short = short_of(peer)
    if any(short_of(p, r) == short and p != peer for p, r in _load().items()):
        raise LinkError("too_many", "Another friend's box has space with the same short name here.")
    found = {p["id"]: p for p in pools()}
    if pool_id not in found:
        raise LinkError("bad_pool", "Choose one of this box's pools.")
    pal = _pal()
    folder = os.path.join(pal.get_pool_path(pool_id), FOLDER_PREFIX + short)
    made = pal.make_share_folder(folder, quota) or {}
    password = secrets.token_urlsafe(32)
    rec = {
        "name": str(link.get("name") or "")[:64],
        "fingerprint": peer_link.fingerprint(str(link.get("box_pub") or "")) if link.get("box_pub") else "",
        "pool": pool_id,
        "snapshots": bool(found[pool_id]["snapshots"]),
        "folder": folder,
        "made": str(made.get("made") or ""),
        "limit_kept": bool((made.get("quota") or {}).get("enforced")),
        "quota": quota,
        "window": hours,
        "mbit": speed,
        "untidy_ok": untidy,
        "paused": False,
        "password": secret_box.seal(password),
        "created_at": time.time(),
        "used": 0,
        "used_at": None,
        "warned": 0,
        "reached_from": reached_from(link),
    }
    _change(lambda data: data.__setitem__(peer, rec))
    server.ensure(short, folder, quota, password)
    return rec


def _password(rec: dict[str, Any]) -> str:
    return secret_box.unseal(str(rec.get("password") or ""))


def pause(peer: str, on: bool, actor: str = "") -> dict[str, Any]:
    """Pause: the server stops, so nothing reaches the account; Resume starts it again."""
    rec = given(peer) or {}
    if not rec or rec.get("deleted"):
        raise LinkError("not_given", "No space is given to that box here.")
    if not on:
        _need_on()
    rec = _put(peer, paused=bool(on))
    short = short_of(peer)
    if on:
        server.stop(short)
        server.remove(short, tidy=True)
    elif not rec.get("ends_at"):
        server.ensure(short, rec["folder"], int(rec["quota"]), _password(rec))
    peer_link.audit("federation.backup_paused" if on else "federation.backup_resumed", str(rec.get("name")), actor)
    return shown(peer, rec)


def end(peer: str, why: str = "stopped", actor: str = "") -> dict[str, Any]:
    """Takes no new backups from that box: what it keeps here stays 30 days, read only (blocked: nothing
    opens it), then it is deleted. The friend's box is told when it can be reached."""
    rec = given(peer)
    if rec is None or rec.get("deleted"):
        raise LinkError("not_given", "No space is given to that box here.")
    until = rec.get("ends_at") or time.time() + KEEP_SECS
    rec = _put(peer, ends_at=until, why=why, locked=why == "blocked" or bool(rec.get("locked")), tidy_until=None)
    server.remove(short_of(peer), tidy=True)
    if why == "stopped":
        try:
            peer_link.call(peer, "fbk.ended", {"until": until})
        except LinkError as e:
            logger.info("[Federation] %s was not told its backup space ends: %s", rec.get("name"), e.key)
        peer_link.audit("federation.backup_ended", f"{rec.get('name')}: kept 30 days", actor)
    _tell("backup_friend_given_kept", "info", box=str(rec.get("name") or ""), until=_date(until))
    return shown(peer, rec)


def delete_now(peer: str, actor: str = "") -> None:
    """Deletes a friend's backup that is kept after its end (not before: End it first)."""
    rec = given(peer)
    if rec is None or rec.get("deleted"):
        raise LinkError("not_given", "No space is given to that box here.")
    if not rec.get("ends_at"):
        raise LinkError("still_given", "Stop giving that box space first.")
    _delete(peer, rec, actor)
    if not (given(peer) or {}).get("deleted"):  # never "done" while the backup is still there
        raise LinkError("backup_server", "The friend's backup could not be deleted. Try again.")


def _delete(peer: str, rec: dict[str, Any], actor: str) -> None:
    short = short_of(peer)
    if server.address(short) == "":
        server.ensure(short, rec["folder"], int(rec["quota"]), _password(rec))
    gone = server.wipe(short)
    server.remove(short, tidy=True)
    server.remove(short, volume=True)
    _put(peer, deleted=time.time() if gone else None, paused=True, used=0 if gone else rec.get("used"))
    if gone:
        peer_link.audit("federation.backup_deleted", str(rec.get("name") or ""), actor)


def on_unpair(peer: str) -> None:
    """fed_pairing.ON_UNPAIR: a friend unpaired or blocked here. Kept 30 days; blocked: locked at once."""
    rec = given(peer)
    if rec is None or rec.get("deleted"):
        return
    blocked = bool(rec.get("fingerprint")) and rec["fingerprint"] in peer_link.blocked()
    end(peer, "blocked" if blocked else "unpaired")
    if blocked:
        server.stop(short_of(peer))


# --- the listener's questions -------------------------------------------------------------------------
READS = ("GET", "HEAD")


def plain_address(host: Any) -> str:
    """An address in one spelling ("" for anything else): an IPv4 address that the listener's dual-stack
    socket writes as ::ffff:a.b.c.d is a.b.c.d."""
    try:
        ip = ipaddress.ip_address(str(host or "").split("%")[0])
    except ValueError:
        return ""
    return str(getattr(ip, "ipv4_mapped", None) or ip)


def paired_from(link: dict[str, Any] | None) -> str:
    """The tailnet address a friend's box is linked at (the one it paired from, or the host's address
    from its invite); "" when there is none."""
    return plain_address(urlsplit(str((link or {}).get("url") or "")).hostname or "")


def reached_from(link: dict[str, Any] | None) -> list[str]:
    """What a space keeps of where its friend's box sends from, for after unpairing (decision 8: it may
    still fetch its backup for 30 days): its tailnet address, for a friend on the same tailnet only.
    Across two Headscale servers its node or tunnel goes when it is unpaired, and that address may later
    be another's."""
    if not link or link.get("fed_tag") or link.get("fed_tunnel"):
        return []
    found = paired_from(link)
    return [found] if found else []


def route(user: str, method: str, tidy: bool = False, now: float | None = None) -> tuple[str, int, str]:
    """Where a request for a friend's backup goes: (the server's address, the speed limit in Mbit/s,
    the account's short). Refused (status, reason) when it may not."""
    from backend.services.offsite_backup import in_window

    if not peer_link.friends_enabled():
        raise Refused(409, "off")
    try:
        peer, rec = by_user(user)
    except KeyError:
        raise Refused(404, "no_account") from None
    now = time.time() if now is None else now
    if rec.get("deleted") or rec.get("locked"):
        raise Refused(403, "locked")
    if rec.get("paused"):
        raise Refused(503, "paused")
    if tidy and not float(rec.get("tidy_until") or 0) > now:
        raise Refused(403, "tidy_closed")
    if method.upper() not in READS and not tidy:
        link = peer_link.link(peer)
        if rec.get("ends_at") or link is None or not peer_link.allowed(link, NEED):
            raise Refused(403, "read_only")
        if not in_window(rec.get("window"), now):
            raise Refused(503, "outside_hours")
    short = short_of(peer)
    ip = server.address(short, tidy)
    if not ip:
        raise Refused(503, "not_running")
    return ip, int(rec.get("mbit") or 0), short


def count(short: str, sent: int) -> None:
    """Bytes a friend's box wrote through the listener: its folder is measured at the next look."""
    with _lock:
        _traffic[short] = _traffic.get(short, 0) + max(int(sent), 0)


# --- the tidy window ---------------------------------------------------------------------------------
def _snap_name(rec: dict[str, Any], now: float) -> str:
    return os.path.basename(rec["folder"]) + SNAP_TAG + time.strftime("%Y%m%d-%H%M", time.gmtime(now))


def _snapshot(rec: dict[str, Any], now: float) -> str:
    """A snapshot of the friend's folder, held 30 days; "" when the pool can't take one."""
    if not rec.get("snapshots"):
        return ""
    name = _snap_name(rec, now)
    try:
        res = _pal().create_snapshot(
            rec["pool"],
            os.path.basename(rec["folder"]),
            name,
            readonly=True,
            worm_mode="governance",
            retention_days=KEEP_SECS // 86400,
        )
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Federation] no snapshot of a friend's backup: %s", e)
        return ""
    return name if isinstance(res, dict) and res.get("status") in ("created", "ok") else ""


def tidy_open(peer: str, now: float | None = None) -> dict[str, Any]:
    """Opens the tidy window for that box (when due: a month after the last, or at 90 % full) after a
    snapshot of its folder. {"path", "until"}; LinkError "not_due" or "no_snapshot" when refused."""
    now = time.time() if now is None else now
    rec = given(peer)
    if rec is None or rec.get("deleted") or rec.get("ends_at") or rec.get("paused"):
        raise LinkError("not_given", NOT_GIVEN.format(box=peer_link.my_name()))
    user = server.user_of(short_of(peer))
    if float(rec.get("tidy_until") or 0) > now:
        return {"path": f"/fed/v1/tidy/{user}/", "until": rec["tidy_until"]}
    full = int(rec.get("quota") or 0) and int(rec.get("used") or 0) >= TIDY_FULL * int(rec["quota"])
    since = now - float(rec.get("last_tidy") or 0)
    if since < TIDY_EVERY_SECS and not full:
        when = float(rec.get("last_tidy") or 0) + TIDY_EVERY_SECS
        raise LinkError("not_due", f"The next tidy here is from {_date(when)}.")
    snap = _snapshot(rec, now)
    if not snap and not rec.get("untidy_ok"):
        raise LinkError("no_snapshot", "This box can't keep a snapshot of the backup first, so it does not open it.")
    server.ensure(short_of(peer), rec["folder"], int(rec["quota"]), _password(rec), tidy=True)
    until = now + TIDY_SECS
    _put(peer, tidy_until=until, last_tidy=now, tidy_snap=snap)
    peer_link.audit("federation.backup_tidy", f"{rec.get('name')}: open 2 hours, snapshot {snap or 'none'}", "")
    return {"path": f"/fed/v1/tidy/{user}/", "until": until}


def tidy_close(peer: str) -> None:
    rec = given(peer)
    server.remove(short_of(peer), tidy=True)
    if rec is not None and rec.get("tidy_until"):
        _put(peer, tidy_until=None)
        count(short_of(peer), 1)  # measured again at the next look: the prune freed space


def snapshots(peer: str) -> list[dict[str, Any]]:
    """The snapshots of that box's folder this box keeps: {name, at, until}, newest first."""
    rec = given(peer)
    if rec is None or not rec.get("snapshots"):
        return []
    head = os.path.basename(rec["folder"]) + SNAP_TAG
    found = [s for s in _pal().list_snapshots(rec["pool"]) if str(s.get("name") or "").startswith(head)]
    out = [{"name": s["name"], "at": s.get("created_at"), "until": s.get("retention_until")} for s in found]
    return sorted(out, key=lambda s: str(s["name"]), reverse=True)


def put_back(peer: str, snap: str, actor: str = "") -> dict[str, Any]:
    """Puts the friend's folder back as it was in one of its snapshots (a prune that went wrong), in a
    job: the servers stop, the folder is rolled back, the server starts again."""
    rec = given(peer)
    if rec is None or rec.get("deleted"):
        raise LinkError("not_given", "No space is given to that box here.")
    if snap not in {s["name"] for s in snapshots(peer)}:
        raise LinkError("no_snapshot", "No such snapshot of that box's backup.")
    from backend.services.jobs import job_manager

    job = job_manager.register(
        "backup",
        f"Put back {rec.get('name')}'s backup",
        owner=actor or None,
        title_id="jobs.t.fedbk_putback",
        title_params={"box": rec.get("name")},
    )
    short = short_of(peer)

    def run() -> None:
        from backend.services import snapshot_service

        server.stop(short)
        server.remove(short, tidy=True)
        try:
            snapshot_service.rollback(snap, pool_id=rec["pool"])
        except (OSError, RuntimeError, ValueError) as e:
            job_manager.finish(job.id, "error", str(e)[:300])
            return
        finally:
            if not rec.get("paused") and not rec.get("ends_at"):
                server.ensure(short, rec["folder"], int(rec["quota"]), _password(rec))
        count(short, 1)
        job_manager.finish(job.id)

    _spawn(run, "fed-backup-put-back")
    peer_link.audit("federation.backup_put_back", f"{rec.get('name')}: {snap}", actor)
    return {"job_id": job.id}


# --- disks: a first backup in, a kept backup out ---------------------------------------------------------
def _disk_folder(path: str) -> str:
    real = os.path.realpath(str(path or ""))
    if not real.startswith(DISK_ROOT) or real == DISK_ROOT.rstrip("/") or not os.path.isdir(real):
        raise LinkError("bad_disk", "Choose a folder on a USB disk.")
    return real


def _follow(short: str, kind: str, copy: str, job_id: str, done: Any) -> None:
    from backend.services.jobs import job_manager

    try:
        while True:
            state = server.copy_state(copy)
            if state != "running":
                break
            time.sleep(10)
        if state == "done":
            done()
            job_manager.finish(job_id)
        else:
            job_manager.finish(job_id, "error", "The copy did not finish.")
    except LinkError as e:
        job_manager.finish(job_id, "error", str(e))
    finally:
        _copies.pop(short, None)


def _copy_job(peer: str, kind: str, source: str, target: str, into: str, actor: str, done: Any) -> dict[str, Any]:
    from backend.services.jobs import job_manager

    short = short_of(peer)
    with _lock:
        if short in _copies:
            raise LinkError("busy", "A copy of that box's backup is running already.")
        _copies[short] = kind
    try:
        copy = server.start_copy(short, source, target, into)
    except LinkError:
        _copies.pop(short, None)
        raise
    name = str((given(peer) or {}).get("name") or "")
    job = job_manager.register(
        "backup",
        f"Copy {name}'s backup",
        owner=actor or None,
        title_id=f"jobs.t.fedbk_{kind}",
        title_params={"box": name},
    )
    _spawn(_follow, f"fed-backup-{kind}", short, kind, copy, job.id, done)
    return {"job_id": job.id}


def take_in(peer: str, path: str, actor: str = "") -> dict[str, Any]:
    """Copies a first backup the friend made on a USB disk at home into its account (only while the
    account holds none); afterwards its box sends only changes."""
    rec = given(peer)
    if rec is None or rec.get("deleted") or rec.get("ends_at"):
        raise LinkError("not_given", "No space is given to that box here.")
    source = _disk_folder(path)
    if not (os.path.isfile(os.path.join(source, "config")) and os.path.isdir(os.path.join(source, "keys"))):
        raise LinkError("not_a_backup", "That folder does not hold a backup made by Kiboto (restic).")
    short = short_of(peer)
    server.ensure(short, rec["folder"], int(rec["quota"]), _password(rec))
    if server.has_repository(short) is not False:
        raise LinkError("has_backup", "That box keeps a backup here already: a disk is taken in only before the first.")
    server.wipe(short)

    def done() -> None:
        _put(peer, seeded_at=time.time())
        count(short, 1)
        peer_link.audit("federation.backup_seeded", str(rec.get("name") or ""), actor)

    return _copy_job(peer, "seed", source, rec["folder"], server.user_of(short), actor, done)


def copy_out(peer: str, path: str, actor: str = "") -> dict[str, Any]:
    """Copies the friend's backup (still encrypted) to a folder on a USB disk, to hand over."""
    rec = given(peer)
    if rec is None or rec.get("deleted"):
        raise LinkError("not_given", "No space is given to that box here.")
    target = _disk_folder(path)
    short = short_of(peer)
    into = f"kiboto-friend-backup-{short}-{time.strftime('%Y%m%d', time.gmtime())}"
    if os.path.exists(os.path.join(target, into)):
        raise LinkError("exists", "That disk has a copy of this backup from today already.")
    source = os.path.join(rec["folder"], server.user_of(short))

    def done() -> None:
        peer_link.audit("federation.backup_copied", f"{rec.get('name')}: to {target}", actor)

    return _copy_job(peer, "out", source, target, into, actor, done)


# --- the link ----------------------------------------------------------------------------------------
def terms(rec: dict[str, Any]) -> dict[str, Any]:
    """What a friend's box is told of its space here: size, used, hours, speed, state. No password."""
    return {
        "quota": int(rec.get("quota") or 0),
        "used": int(rec.get("used") or 0),
        "used_at": rec.get("used_at"),
        "window": rec.get("window"),
        "mbit": int(rec.get("mbit") or 0),
        "paused": bool(rec.get("paused")),
        "tidy_until": rec.get("tidy_until"),
        "last_tidy": rec.get("last_tidy"),
        "snapshots": bool(rec.get("snapshots")),
        "untidy_ok": bool(rec.get("untidy_ok")),
        "ends_at": rec.get("ends_at"),
        "seeded_at": rec.get("seeded_at"),
    }


def _op_open(peer: str, _args: dict[str, Any], _link: dict[str, Any]) -> dict[str, Any]:
    """The friend's box starts backing up here: its account's place and password, and the terms."""
    rec = given(peer)
    if rec is None or rec.get("deleted"):
        return {"error": NOT_GIVEN.format(box=peer_link.my_name()), "reason": "not_given"}
    if rec.get("ends_at"):
        return {"error": ENDED.format(box=peer_link.my_name()), "reason": "ended"}
    user = server.user_of(short_of(peer))
    return {"path": f"/fed/v1/backup/{user}/", "user": user, "password": _password(rec), **terms(rec)}


def _op_state(peer: str, _args: dict[str, Any], _link: dict[str, Any]) -> dict[str, Any]:
    rec = given(peer)
    if rec is None or rec.get("deleted"):
        return {"given": False}
    return {"given": True, **terms(rec)}


def _op_tidy(peer: str, _args: dict[str, Any], _link: dict[str, Any]) -> dict[str, Any]:
    return tidy_open(peer)


def _op_tidy_done(peer: str, _args: dict[str, Any], _link: dict[str, Any]) -> dict[str, Any]:
    tidy_close(peer)
    return {"ok": True}


peer_link.OPS.update(
    {
        "fbk.open": (_op_open, NEED),
        "fbk.state": (_op_state, NEED),
        "fbk.tidy": (_op_tidy, NEED),
        "fbk.tidy_done": (_op_tidy_done, NEED),
    }
)


# --- the hourly look ---------------------------------------------------------------------------------
def _date(at: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(at))


def _tell(kind: str, level: str, **params: Any) -> None:
    from backend.services.notifications import send_notification
    from backend.state import event_text

    words = {
        "backup_friend_given_kept": ("A friend's backup is kept 30 days", "{box}'s backup is kept here until {until}."),
        "backup_friend_given_full": (
            "A friend's backup space is nearly full",
            "{box} uses {pct} % of the space given.",
        ),
    }[kind]
    try:
        send_notification(
            words[0],
            words[1].format(**params),
            level=level,
            event_type="backup",
            dedup_key=f"{kind}:{params.get('box')}:{params.get('pct', params.get('until', ''))}",
            text={**event_text(kind, **params), "kind": kind, "link": "backup"},
        )
    except (OSError, RuntimeError, ValueError):
        logger.debug("[Federation] the notification was not sent", exc_info=True)


def measure(peer: str, rec: dict[str, Any]) -> dict[str, Any]:
    """Reads what the account holds now and warns once at 80 % and once at 95 % of the size."""
    used = server.used_bytes(short_of(peer))
    if used is None:
        return rec
    quota = int(rec.get("quota") or 0)
    pct = int(used * 100 / quota) if quota else 0
    crossed = max([w for w in WARN_AT if pct >= w], default=0)
    fields: dict[str, Any] = {"used": used, "used_at": time.time(), "warned": crossed}
    if crossed > int(rec.get("warned") or 0):
        _tell("backup_friend_given_full", "warning", box=str(rec.get("name") or ""), pct=crossed)
    return _put(peer, **fields)


def _drop_old_snapshots(peer: str, rec: dict[str, Any], now: float) -> int:
    done = 0
    for snap in snapshots(peer):
        until = float(snap.get("until") or 0) or float(snap.get("at") or now) + KEEP_SECS
        if until > now:
            continue
        try:
            res = _pal().delete_snapshot(rec["pool"], snap["name"])
            done += 1 if isinstance(res, dict) and res.get("status") == "deleted" else 0
        except (OSError, RuntimeError, ValueError) as e:
            logger.info("[Federation] an old snapshot of a friend's backup stays: %s", e)
    return done


def look_one(peer: str, rec: dict[str, Any], now: float, running: set[tuple[str, bool]]) -> None:
    short = short_of(peer)
    if rec.get("deleted"):
        if not rec.get("snapshots") or (_drop_old_snapshots(peer, rec, now) == 0 and not snapshots(peer)):
            _change(lambda data: data.pop(peer, None))  # its last snapshot is gone too
        return
    if rec.get("tidy_until") and now >= float(rec["tidy_until"]):
        tidy_close(peer)
    if rec.get("ends_at") and now >= float(rec["ends_at"]):
        _delete(peer, rec, "")
        return
    link = peer_link.link(peer)
    if link is not None and rec.get("reached_from") != reached_from(link):
        rec = _put(peer, reached_from=reached_from(link))
    with _lock:
        wrote = _traffic.pop(short, 0)
    if wrote or not rec.get("used_at"):
        rec = measure(peer, rec)
    if rec.get("snapshots"):
        _drop_old_snapshots(peer, rec, now)
    if not rec.get("paused") and not rec.get("locked") and (short, False) not in running:
        server.ensure(short, rec["folder"], int(rec["quota"]), _password(rec))


def hourly(now: float | None = None) -> int:
    """The scheduler's look: tidy windows close, ended spaces are deleted after their 30 days, folders
    written to are measured, old snapshots go, servers that should run run. Nothing while Friends'
    Kiboto is off. How many spaces were looked at."""
    data = _load()
    if not data or not peer_link.friends_enabled():
        return 0
    now = time.time() if now is None else now
    running = {(s["short"], s["tidy"]) for s in server.servers() if s["running"]}
    for peer, rec in data.items():
        try:
            look_one(peer, rec, now, running)
        except (LinkError, OSError, RuntimeError, ValueError) as e:
            logger.warning("[Federation] the look at a friend's backup space failed: %s", e)
    return len(data)


def follow_switch(on: bool) -> int:
    """Friends' Kiboto turned off: every server stops (the listener is gone too); on: they start again."""
    done = 0
    data = _load()
    if on and data:
        try:
            server.join_network()  # Kiboto's container may be new
        except LinkError as e:
            logger.warning("[Federation] the friends' backup network: %s", e)
    for peer, rec in data.items():
        short = short_of(peer)
        try:
            if not on:
                server.stop(short)
                server.remove(short, tidy=True)
            elif not (rec.get("paused") or rec.get("deleted") or rec.get("locked")):
                server.ensure(short, rec["folder"], int(rec["quota"]), _password(rec))
            done += 1
        except LinkError as e:
            logger.warning("[Federation] a friend's backup space did not follow the switch: %s", e)
    return done


# --- what the page shows -----------------------------------------------------------------------------
def shown(peer: str, rec: dict[str, Any]) -> dict[str, Any]:
    return {
        "peer": peer,
        "name": rec.get("name") or "",
        "pool": rec.get("pool") or "",
        "folder": os.path.basename(str(rec.get("folder") or "")),
        "limit_kept": bool(rec.get("limit_kept")),
        "copying": _copies.get(short_of(peer), ""),
        "seeded_at": rec.get("seeded_at"),
        "created_at": rec.get("created_at"),
        "why": rec.get("why") or "",
        "locked": bool(rec.get("locked")),
        "deleted": bool(rec.get("deleted")),
        **terms(rec),
    }


def status() -> list[dict[str, Any]]:
    """Each friend's box given space here (not one whose backup was deleted)."""
    return [shown(p, r) for p, r in sorted(_load().items()) if not r.get("deleted")]


if on_unpair not in fed_pairing.ON_UNPAIR:
    fed_pairing.ON_UNPAIR.append(on_unpair)
