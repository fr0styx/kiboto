"""An app's way back to the version before its last update (E3).

After an update the old containers stay, stopped and renamed, for the household's days (App Center →
Settings → Keep the old version: 1, 7 or 30; WAY_BACK_DAYS until chosen): go_back puts them
back (and sets the app to tell about new versions, so the next day does not update it again), and
when the days are over expire removes them. put_back and drop_old do the container work, also for
a whole-app update that fails half way (whole_app).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from typing import Any

from backend.fsutil import atomic_write_json, json_locked, locked_json
from backend.services.app_center_prefs import keep_days
from backend.services.app_update_journal import WAY_BACK_FILE, saved_ids, saved_records
from backend.services.way_back_names import KEPT

logger = logging.getLogger(__name__)

WAY_BACK_DAYS = 7
_KEPT = KEPT  # the kept copy's name (way_back_names)


_FAILS = (ValueError, OSError, RuntimeError, KeyError, TypeError)


def put_back(done: list[dict[str, Any]]) -> list[str]:
    """Puts the parts already updated back on their old containers (kept stopped and renamed),
    the last updated first. Returns the names that could not be put back."""
    from backend.services.container_mutator import docker_request
    from backend.services.docker_updates import mark_update_pending

    stuck: list[str] = []
    for res in reversed(done):
        name = str(res.get("target_name") or "")
        try:
            # the old container first: when it is gone (removed by hand, or by a cleanup before
            # 2.1.4), the new one stays, or the app would be left with no container at all
            st, _ = docker_request("GET", f"/containers/{res['old_id']}/json")
            if st != 200:
                raise RuntimeError("its old container is gone" if st == 404 else f"its old container answered {st}")
            st, _ = docker_request("DELETE", f"/containers/{res['new_id']}?v=false&force=true")
            if st not in (204, 404):
                raise RuntimeError(f"removing the replacement answered {st}")
            st, _ = docker_request("POST", f"/containers/{res['old_id']}/rename?name={name}")
            if st != 204:
                raise RuntimeError(f"rename answered {st}")
            st, _ = docker_request("POST", f"/containers/{res['old_id']}/start")
            if st not in (204, 304):
                raise RuntimeError(f"start answered {st}")
            mark_update_pending(name)
        except _FAILS as e:
            logger.error("[Apps] Could not put %s back on its old version: %s", name, e)
            stuck.append(name)
    from backend.services import app_update_journal

    # A failed part still needs its recovery note.
    app_update_journal.end(*[str(r.get("target_name") or "") for r in done if r.get("target_name") not in stuck])
    if stuck:
        app_update_journal.mark_recovery(*stuck, keep_data=True)
    return stuck


def drop_old(done: list[dict[str, Any]]) -> None:
    """The whole app runs its new versions: the old containers kept for going back can go."""
    from backend.services.container_mutator import docker_request

    for res in done:
        try:
            docker_request("DELETE", f"/containers/{res['old_id']}?v=false&force=true")
        except _FAILS as e:
            logger.warning("[Apps] Old container %s left behind: %s", res.get("backup_name"), e)


def _part(res: dict[str, Any]) -> dict[str, str]:
    return {k: str(res.get(k) or "") for k in ("target_name", "old_id", "new_id", "backup_name")}


def copy_ids(guard: Any, backup_id: str = "") -> set[tuple[str, str, str]]:
    """Identify the resources actually restored or deleted, independent of descriptive metadata."""
    if guard is None:
        return {("backup", "", backup_id)} if backup_id else set()  # older records
    if not isinstance(guard, dict):
        raise RuntimeError("Invalid data copy")
    kind = guard.get("kind")
    if kind == "snapshot":
        snaps = guard.get("snapshots")
        if not isinstance(snaps, list) or not snaps:
            raise RuntimeError("The snapshot is not identified")
        ids = set()
        for snap in snaps:
            if not isinstance(snap, dict) or not isinstance(snap.get("name"), str) or not snap["name"].strip():
                raise RuntimeError("The snapshot is not identified")
            ids.add(("snapshot", str(snap.get("pool_id") or "default"), snap["name"]))
        return ids
    if kind == "backup" and not guard.get("snapshots"):
        archive = guard.get("backup_id")
        if not isinstance(archive, str) or not archive.strip():
            raise RuntimeError("The backup is not identified")
        return {("backup", "", archive)}
    if kind == "none" and not guard.get("snapshots"):
        return set()
    raise RuntimeError("Invalid data copy")


def _shared_update(
    records: dict[str, Any],
    app: str,
    guard: dict[str, Any] | None,
    update_id: str,
    recovered_at: float | None,
    backup_id: str = "",
) -> bool:
    """Reject conflicting ownership, even if two snapshot sets overlap only in part."""
    incoming = copy_ids(guard, backup_id)
    if incoming:
        for name, record in records.items():
            if (
                name != app
                and isinstance(record, dict)
                and incoming.intersection(copy_ids(record.get("data_guard"), record.get("backup_id") or ""))
            ):
                raise RuntimeError("This copy belongs to a different app.")
    old = records.get(app)
    if old is None:
        return False
    if not isinstance(old, dict):
        raise RuntimeError("Could not check the saved way back.")
    old_id = old.get("update_id") or ""
    previous = copy_ids(old.get("data_guard"), old.get("backup_id") or "")
    if incoming & previous and (incoming != previous or old_id != update_id):
        raise RuntimeError("This copy belongs to a different update.")
    if update_id and old_id == update_id and previous != incoming:
        raise RuntimeError("This update already has a different copy.")
    if incoming & previous or (update_id and update_id == old_id):
        return True
    if recovered_at is not None and old.get("at", 0) >= recovered_at:
        raise RuntimeError("A newer update is already recorded.")
    return False


@contextmanager
def recovery(
    app: str, guard: dict[str, Any] | None, update_id: str, recovered_at: float, notes: dict[str, dict[str, Any]]
) -> Iterator[dict[str, Any] | None]:
    """Keep the saved record stable from preflight through Docker changes and publication."""
    with locked_json(WAY_BACK_FILE):
        records = saved_records(WAY_BACK_FILE)
        # Earlier single-container updates could publish under the supplied ID.
        # Only attach a record whose target and both container IDs match this note.
        aliases = [
            key
            for key, record in records.items()
            if key != app
            and isinstance(record, dict)
            and any(
                _here(str(part.get("old_id") or ""), {str(n.get("backup_id") or "")})
                for part in record.get("parts") or []
                for n in notes.values()
            )
        ]
        # A legacy publication without a transaction ID or copy can also be
        # encountered after a previous recovery migrated its key and then stopped.
        current = records.get(app)
        if not update_id and not copy_ids(guard) and isinstance(current, dict) and list(notes) == [app]:
            if any(
                _here(str(p.get("old_id") or ""), {str(notes[app].get("backup_id") or "")})
                for p in current.get("parts") or []
            ):
                aliases.append(app)
        if aliases:
            if len(aliases) != 1 or (app in records and aliases[0] != app) or list(notes) != [app]:
                raise RuntimeError("Conflicting saved originals.")
            alias = aliases[0]
            old = records[alias]
            note = notes[app]
            parts = old.get("parts") or []
            old_id = str(note.get("backup_id") or "")
            if (
                len(parts) != 1
                or (alias != app and not _here(alias, {old_id}))
                or parts[0].get("target_name") != app
                or (old.get("update_id") or "") != update_id
                or copy_ids(old.get("data_guard"), old.get("backup_id") or "") != copy_ids(guard)
            ):
                raise RuntimeError("Could not verify the saved original.")
            # Validate the replacement before migrating, even when it no longer exists.
            replacement = str(note.get("new_id") or "")
            saved_id = str(parts[0].get("new_id") or "")
            if not replacement or (replacement != saved_id and not _here(replacement, {saved_id})):
                raise RuntimeError("Conflicting saved replacement.")
            records[app] = records.pop(alias)
            _shared_update(records, app, guard, update_id, None)
            if alias != app:
                atomic_write_json(WAY_BACK_FILE, records)
            yield old
            return
        old = records.get(app)
        yield old if _shared_update(records, app, guard, update_id, recovered_at) else None


@json_locked(lambda *a, **k: WAY_BACK_FILE)
def forget_restored(app: str, saved: dict[str, Any], restored: set[str], *, keep_data: bool = False) -> None:
    """Under recovery's lock, detach live originals without deleting containers or shared data."""
    records = saved_records(WAY_BACK_FILE)
    if records.get(app) != saved:
        raise RuntimeError("The saved way back changed during recovery.")
    parts = [p for p in saved["parts"] if p["target_name"] not in restored]
    if parts:
        records[app]["parts"] = parts
        if keep_data:
            records[app]["keep_data"] = True
    else:
        del records[app]
    atomic_write_json(WAY_BACK_FILE, records)


def _check_retirement(app: str, old: dict[str, Any], records: dict[str, Any]) -> None:
    """A successor cannot retire another recovery's containers or data."""
    from backend.services import app_update_journal

    resources = copy_ids(old.get("data_guard"), old.get("backup_id") or "")
    ids = {str(p.get("old_id") or "") for p in old["parts"]}
    for note in app_update_journal.pending().values():
        if resources & copy_ids(note.get("guard")) or any(
            _here(str(note.get(k) or ""), ids) for k in ("backup_id", "new_id")
        ):
            raise RuntimeError("A pending update still needs the previous copy.")
    for name, other in records.items():
        if name != app and (
            resources & copy_ids(other.get("data_guard"), other.get("backup_id") or "")
            or any(_here(str(p.get(k) or ""), ids) for p in other["parts"] for k in ("old_id", "new_id"))
        ):
            raise RuntimeError("Another saved update still needs the previous copy.")


@json_locked(lambda *a, **k: WAY_BACK_FILE)
def check_successor(app: str) -> None:
    """Reject a chained update while its existing rollback is still required elsewhere."""
    records = saved_records(WAY_BACK_FILE)
    if app in records:
        _check_retirement(app, records[app], records)


@json_locked(lambda *a, **k: WAY_BACK_FILE)
def remember_way_back(
    app: str,
    done: list[dict[str, Any]],
    backup_id: str = "",
    now: float | None = None,
    guard: dict[str, Any] | None = None,
    update_id: str = "",
    recovered_at: float | None = None,
) -> None:
    """After an update: the old containers of `app` are kept for the household's days, and with them what
    kept its folders first (safe_update: snapshots, dropped when the days are over)."""
    parts = [_part(r) for r in done if r.get("old_id") and r.get("new_id")]
    if not parts:
        return
    at = time.time() if now is None else now
    records = saved_records(WAY_BACK_FILE)
    old = records.get(app)
    shared = _shared_update(records, app, guard, update_id, recovered_at, backup_id)
    if isinstance(old, dict) and not shared:
        _check_retirement(app, old, records)
    if shared and isinstance(old, dict):
        names = {part["target_name"] for part in parts}
        parts = [p for p in old.get("parts") or [] if isinstance(p, dict) and p.get("target_name") not in names] + parts
    records[app] = {"at": at, "until": at + keep_days() * 86400, "parts": parts, "backup_id": backup_id}
    if update_id:
        records[app]["update_id"] = update_id
    if guard and guard.get("kind") in ("snapshot", "backup"):
        records[app]["data_guard"] = guard
    atomic_write_json(WAY_BACK_FILE, records)
    if isinstance(old, dict) and not shared:  # retire the previous update only once its successor is saved
        now_ids = {p[k] for p in parts for k in ("old_id", "new_id")}
        drop_old([p for p in old.get("parts") or [] if isinstance(p, dict) and p.get("old_id") not in now_ids])
        _release_copy(old)
    from backend.services import app_update_journal

    if recovered_at is None:  # recovery ends the exact notes it inspected, together
        app_update_journal.end(*[p["target_name"] for p in parts])


def _release_copy(record: dict[str, Any]) -> None:
    if not record.get("keep_data"):
        _drop_guard(record.get("data_guard"))


def _drop_guard(guard: Any) -> None:
    from backend.services.app_data_guard import drop_guard

    if isinstance(guard, dict):
        drop_guard(guard)


def kept_old_ids() -> set[str]:
    """The ids of the old containers kept for going back: Docker cleanup leaves them (OS10-APPSVM-3)."""
    return saved_ids(WAY_BACK_FILE)


@contextmanager
def prune_candidate(name: str, cid: str) -> Iterator[bool]:
    """Recheck a possibly stale Docker listing against publication and reserve until deletion."""
    from backend.services import app_update_journal

    with ExitStack() as scope:
        with locked_json(WAY_BACK_FILE):
            allowed = not _here(cid, kept_old_ids())
            if allowed:
                try:
                    scope.enter_context(app_update_journal.transaction(name, [cid]))
                except RuntimeError:
                    allowed = False
        yield allowed


def _containers_here() -> set[str] | None:
    """The ids of every container Docker has, or None when Docker does not answer."""
    from backend.services.container_mutator import docker_request

    try:
        st, listed = docker_request("GET", "/containers/json?all=true")
    except _FAILS as e:
        logger.debug("[Apps] Could not list containers to check the ways back: %s", e)
        return None
    if st != 200 or not isinstance(listed, list):
        return None
    return {str(c.get("Id") or "") for c in listed if isinstance(c, dict)} - {""}


def _here(old_id: str, ids: set[str]) -> bool:
    return len(old_id) >= 12 and any(i.startswith(old_id) or old_id.startswith(i) for i in ids if len(i) >= 12)


def _pending(app: str, record: dict[str, Any]) -> bool:
    """A stopped original or its data copy may still be needed to finish recovery."""
    from backend.services import app_update_journal

    parts = record.get("parts") or []
    names = {app, *(p.get("target_name") for p in parts)}
    old_ids = {str(p.get("old_id") or "") for p in parts}
    for name, note in app_update_journal.pending().items():
        if names.intersection((name, note.get("app"), note.get("target_name"))):
            return True
        if any(_here(str(note.get(k) or ""), old_ids) for k in ("backup_id", "new_id")):
            return True
        if copy_ids(note.get("guard")) & copy_ids(record.get("data_guard"), record.get("backup_id") or ""):
            return True
    return False


@json_locked(lambda *a, **k: WAY_BACK_FILE)
def _forget(apps: dict[str, dict[str, Any]]) -> None:
    """Ways back whose old containers are gone: nothing is left to go back to."""
    records = saved_records(WAY_BACK_FILE)
    changed = False
    for app, inspected in apps.items():
        if records.get(app) != inspected or _pending(app, inspected):
            continue
        record = records.pop(app, None)
        if isinstance(record, dict):
            changed = True
            logger.warning("[Apps] %s can no longer go back: its old containers are gone", app)
            drop_old(record.get("parts") or [])
            _release_copy(record)
    if changed:
        atomic_write_json(WAY_BACK_FILE, records)


def way_back(now: float | None = None) -> dict[str, dict[str, Any]]:
    """The apps that can go back to the version before, with until when and the copy made first.
    One whose old containers are gone is left out and forgotten (OS10-APPSVM-3)."""
    at = time.time() if now is None else now
    try:
        with locked_json(WAY_BACK_FILE):
            records = saved_records(WAY_BACK_FILE)
    except RuntimeError as e:
        logger.warning("[Apps] Could not read the saved ways back: %s", e)
        return {}
    live = {a: r for a, r in records.items() if isinstance(r, dict) and r.get("until", 0) > at}
    ids = _containers_here() if live else None
    if ids is not None:
        gone = [
            a for a, r in live.items() if any(not _here(str(p.get("old_id") or ""), ids) for p in r.get("parts") or [])
        ]
        if gone:
            try:
                _forget({app: live[app] for app in gone})
            except RuntimeError as e:
                logger.warning("[Apps] Could not update the saved ways back: %s", e)
            live = {a: r for a, r in live.items() if a not in gone}
    return {
        app: {
            "until": r.get("until", 0),
            "backup_id": r.get("backup_id", ""),
            "parts": [p["target_name"] for p in r.get("parts", [])],
            # the old containers kept (their names and ids): the Apps window shows them under the app
            "kept": [str(p.get("backup_name") or "") for p in r.get("parts", []) if p.get("backup_name")],
            "kept_ids": [str(p.get("old_id") or "") for p in r.get("parts", []) if p.get("old_id")],
            # how its folders were kept before the update: "snapshot", "backup" or "" (from before)
            "data": str((r.get("data_guard") or {}).get("kind") or ("backup" if r.get("backup_id") else "")),
        }
        for app, r in live.items()
    }


@json_locked(lambda *a, **k: WAY_BACK_FILE)
def go_back(app: str, now: float | None = None, with_data: bool = False) -> dict[str, Any]:
    """Puts `app` back on the containers it ran before its last update. The app is set to tell about
    new versions, not to install them, so the next daily look does not update it again. With
    with_data its folders also go back to how they were before the update (what changed since is
    in the Recycle Bin or kept beside them)."""
    from backend.services.docker_updates import set_container_update_policy

    at = time.time() if now is None else now
    records = saved_records(WAY_BACK_FILE)
    record = records.get(app)
    if not isinstance(record, dict) or record.get("until", 0) <= at:
        raise ValueError(f"{app} has no version before its last update to go back to.")
    parts = record.get("parts") or []
    # A stack and a later single-container update can form a chain A -> B -> C.
    # Only the latest link may go back first. Deleting B would strand C.
    claimed = {p[k] for p in parts for k in ("old_id", "new_id")}
    for key, other in records.items():
        if key != app and any(p["old_id"] in claimed or _here(p["old_id"], claimed) for p in other["parts"]):
            raise ValueError("Another saved update needs this container. Go back on that update first.")
    if _pending(app, record):
        raise ValueError(f"An update of {app} is running or needs recovery.")
    from backend.services import app_update_journal

    with ExitStack() as scope:
        try:
            claims = [p[k] for p in parts for k in ("target_name", "old_id", "new_id")]
            owner = scope.enter_context(app_update_journal.transaction(app, claims))
        except RuntimeError as exc:
            raise ValueError(str(exc)) from exc
        guard = record.get("data_guard") or (
            {"kind": "backup", "backup_id": record["backup_id"]} if record.get("backup_id") else None
        )
        if not record.get("update_id"):
            record["update_id"] = owner
            atomic_write_json(WAY_BACK_FILE, records)
        restoring = app_update_journal.begin_restore(app, record, guard, with_data)
        stuck = put_back(parts)
        for p in parts:
            if p["target_name"] not in stuck:
                set_container_update_policy(p["target_name"], "notify")
        data_back = None
        if stuck:
            if with_data and guard:
                from backend.services import app_data_guard

                app_data_guard.settle(app, guard, False)
            # Keep both the copy and the notes for the next recovery pass. Never rewind
            # shared folders underneath a replacement that may still be running.
            return {
                "app": app,
                "stuck": stuck,
                "backup_id": record.get("backup_id", ""),
                **({"data_back": False} if with_data else {}),
            }
        if with_data and guard:
            from backend.services.app_data_guard import restore_data, settle

            data_back = restore_data(guard, [p["target_name"] for p in parts if p["target_name"] not in stuck])
            if not data_back:
                settle(app, guard, False)
        records.pop(app, None)
        atomic_write_json(WAY_BACK_FILE, records)
        app_update_journal.end(*restoring, recovered=restoring)
        if data_back is not False and not app_update_journal.pending().keys() & restoring.keys():
            _release_copy(record)
        out: dict[str, Any] = {"app": app, "stuck": stuck, "backup_id": record.get("backup_id", "")}
        if with_data:
            out["data_back"] = bool(data_back)
        return out


@json_locked(lambda *a, **k: WAY_BACK_FILE)
def expire(now: float | None = None) -> list[str]:
    """The ways back past their days: their old containers go. Returns the apps."""
    at = time.time() if now is None else now
    records = saved_records(WAY_BACK_FILE)
    gone = [
        app
        for app, r in records.items()
        if not isinstance(r, dict) or (r.get("until", 0) <= at and not _pending(app, r))
    ]
    for app in gone:
        record = records.pop(app)
        if isinstance(record, dict):
            drop_old(record.get("parts") or [])
            _release_copy(record)
    if gone:
        atomic_write_json(WAY_BACK_FILE, records)
    _drop_stray_copies(records, at)
    return gone


def _drop_stray_copies(records: dict[str, Any], at: float) -> list[str]:
    """Kept copies no way back remembers (made before E3, or a record lost) stay for ever: once
    older than the household's days, stopped, and their app is there, they go as a remembered one would."""
    from backend.services.container_mutator import docker_request

    kept = {
        str(p.get(k) or "")
        for r in records.values()
        if isinstance(r, dict)
        for p in r.get("parts") or []
        if isinstance(p, dict)
        for k in ("old_id", "backup_name")
    }
    try:
        st, rows = docker_request("GET", "/containers/json?all=1")
    except _FAILS:
        return []
    if st != 200 or not isinstance(rows, list):
        return []
    from backend.services import app_update_journal

    for note in app_update_journal.pending().values():
        kept.update(str(note.get(k) or "") for k in ("backup_id", "new_id", "backup_name"))
    names = {str((r.get("Names") or [""])[0]).lstrip("/") for r in rows if isinstance(r, dict)}
    days = keep_days()
    dropped: list[str] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        name = str((r.get("Names") or [""])[0]).lstrip("/")
        m = _KEPT.match(name)
        if not m or r.get("State") == "running" or int(m.group("ts")) + days * 86400 > at:
            continue
        cid = str(r.get("Id") or "")
        if m.group("base") not in names or name in kept or any(cid.startswith(k) for k in kept if k):
            continue
        try:
            docker_request("DELETE", f"/containers/{cid}?v=false&force=true")
            dropped.append(name)
        except _FAILS as e:
            logger.warning("[Apps] Old kept copy %s left behind: %s", name, e)
    if dropped:
        logger.info("[Apps] Old kept copies removed: %s", ", ".join(dropped))
    return dropped
