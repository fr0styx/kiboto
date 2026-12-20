"""A whole-box restore that brings the apps back (ADR 0008).

The order is fixed: the settings (Kiboto restarts), then the files with the apps' folders first,
then the apps. A small file in the data folder (`box_restore.json`) says where the restore stands,
so a page reload or a second admin sees the same step, and so the restart after the settings does
not start apps on empty folders (apps_back.start_all waits while it says so).

The files step puts the apps' folders back over what is there only when nothing in them is older
than the restored settings (folders made since, by an app that started too early); otherwise the
page asks first. The apps step reads the list of apps stored with the settings copy of the backup
version (backup_apps.py) and applies each app's Compose file again, pulling the image at the digest
it ran before. When that digest is gone from its registry, the app waits: the person is asked
before the tag's current image is used on the old data.
"""

import json
import os
import re
import threading
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json
from backend.services import box_restore_flag as flag
from backend.services.box_restore_guard import recovery_step

STATES = flag.STATES
HOLDING = flag.HOLDING
SCAN_LIMIT = 20000  # entries looked at in an apps' folder before it counts as holding older files
_SNAPSHOT = re.compile(r"[0-9a-f]{6,64}|latest")


class AskFirst(Exception):
    """The apps' folders hold files from before the restore: replace them only on a person's yes."""

    def __init__(self, folders: list[str]):
        super().__init__(
            "Some app folders already hold files older than the restored settings. "
            "Choose whether the backed-up files replace them."
        )
        self.folders = folders


# ---- where the restore stands ----


def _read() -> dict[str, Any]:
    return flag.read()


def _write(data: dict[str, Any]) -> None:
    flag.write(data)


def state() -> dict[str, Any]:
    """{state: none | files_pending | apps_pending | apps_running | done, repo, ...}. `repo` is the
    backup of the restore as it is known now: the restored settings bring it back under its old id."""
    flag.settle_stale()
    data = _read()
    if not data:
        return {"state": "none"}
    from backend.services import offsite_backup as ob

    repo = next((r["id"] for r in ob.list_repos() if r.get("location") == data.get("location")), None)
    return {**data, "repo": repo}


def begin(location: str, settings: str, files_id: str = "") -> None:
    """The settings came back from this backup: until its files are back, apps wait."""
    _write(
        {
            "state": "files_pending",
            "location": location,
            "settings": settings,
            "files_id": files_id,
            "settings_at": time.time(),
        }
    )


def mark(new_state: str, **fields: Any) -> None:
    _write({**_read(), **fields, "state": new_state})


def clear() -> bool:
    with recovery_step():
        if not flag.remove():
            return False
    logger.info("[Restore] The whole-box restore was closed")
    return True


def holds_apps() -> bool:
    return flag.holds_apps()


def restore_token() -> tuple[Any, ...] | None:
    """Identify the held recovery, even if settings from the same backup are applied again."""
    flow = _read()
    if flow.get("state") not in HOLDING:
        return None
    return (flow.get("location"), flow.get("settings_at"), flow.get("settings"), flow.get("files_id"))


def pin_files(files_id: str) -> None:
    flow = _read()
    if flow.get("state") in HOLDING and not flow.get("files_id"):
        mark(flow["state"], files_id=files_id)


def files_done(token: tuple[Any, ...] | None) -> None:
    if token is not None and token == restore_token() and _read().get("state") == "files_pending":
        mark("apps_pending", files_at=time.time())


# ---- the files step ----


def _inside(path: str, roots: list[str]) -> bool:
    p = os.path.normpath(path or "")
    return any(p == os.path.normpath(r) or p.startswith(os.path.normpath(r).rstrip("/") + "/") for r in roots if r)


def _apps_root() -> str:
    from backend.services.app_catalog import default_storage_root

    return default_storage_root()


def _apps_roots() -> list[str]:
    """Every place apps were put: Kiboto's own first, then each pool picked for new apps."""
    from backend.services.apps_new_place import app_places

    return app_places(_apps_root())


def pools_away(paths: list[str]) -> str:
    """Why these folders can't be put back now: one is on a pool picked for apps that is not here (its
    files would land on the empty folder the pool is mounted on). "" when every pool is here."""
    from backend.services.apps_new_place import away_reason

    return next((why for why in map(away_reason, paths) if why), "")


def holds_older(path: str, since: float, limit: int = SCAN_LIMIT) -> bool:
    """Whether anything under `path` is older than `since`; a folder too big to look through counts."""
    seen = 0
    for top, dirs, files in os.walk(path):
        for name in dirs + files:
            seen += 1
            if seen > limit:
                return True
            try:
                if os.lstat(os.path.join(top, name)).st_mtime < since:
                    return True
            except OSError:
                continue
    return False


def overwrite_modes(paths: list[str], answer: bool | None = None) -> dict[str, str]:
    """restic's --overwrite for each folder of a files restore. Shared folders: never. The apps'
    folders during a whole-box restore: always, unless they hold older files and nobody said yes.
    The answer is kept, so a files restore that stopped half way runs again without asking."""
    data = _read()
    modes = dict.fromkeys(paths, "never")
    if data.get("state") not in HOLDING:
        return modes
    apps = [p for p in paths if _inside(p, _apps_roots())]
    if not apps:
        return modes
    decided = data.get("apps_overwrite")
    if answer is not None:
        decided = "always" if answer else "never"
    if decided not in ("always", "never"):
        older = [p for p in apps if holds_older(p, float(data.get("settings_at") or 0))]
        if older:
            raise AskFirst(older)
        decided = "always"
    mark(str(data["state"]), apps_overwrite=decided)
    modes.update(dict.fromkeys(apps, decided))
    for p in set(apps) & set(data.get("apps_replaced") or []):  # replaced once already (box_restore_swap)
        modes[p] = "never"
    return modes


def apps_first(paths: list[str]) -> list[str]:
    """During a whole-box restore, the apps' folders before the shared folders."""
    if not holds_apps():
        return list(paths)
    roots = _apps_roots()
    return sorted(paths, key=lambda p: (not _inside(p, roots), paths.index(p)))


# ---- the apps step ----


def pick_version(
    repo: dict[str, Any], versions: list[dict[str, Any]], snapshot_id: str, *, inspect_only: bool = False
) -> dict[str, Any]:
    """Stay on the version whose settings came back, including after a restart or another backup."""
    if not _SNAPSHOT.fullmatch(snapshot_id or ""):
        raise ValueError("Pick a backup version.")
    flow = _read()
    # Explicit, read-only inventory remains available after the job finishes.
    # A restore and any request for latest still use the persisted source.
    if inspect_only and snapshot_id != "latest" and flow.get("state") == "done":
        flow = {}
    if flow and flow.get("location") != repo.get("location"):
        raise ValueError("Finish or close the current recovery before using another backup.")
    pinned = flow.get("files_id")
    if not pinned and (flow.get("state") == "done" or flow.get("interrupted_at")):
        raise ValueError("Finish this recovery and select the backup version again.")
    if snapshot_id == "latest":
        if not pinned and versions:
            return versions[0]
        snapshot_id = pinned or ""
    matches = [
        v
        for v in versions
        if (v.get("full_id") or v["id"]).startswith(snapshot_id) and (not pinned or v.get("full_id") == pinned)
    ]
    if not snapshot_id or len(matches) != 1:
        raise KeyError("No such backup version.")
    return matches[0]


def _listing(repo: dict[str, Any], copy: dict[str, Any]) -> dict[str, Any] | None:
    """The list of apps stored with a settings copy, or None in a copy made before there was one."""
    from backend.services import backup_apps
    from backend.services import offsite_backup as ob

    path = f"{str((copy.get('paths') or [''])[0]).rstrip('/')}/{backup_apps.MANIFEST}"
    try:
        data = json.loads(ob.run_restic(repo, ["dump", copy.get("full_id") or copy["id"], path], timeout=600) or "{}")
    except (ob.ResticError, ValueError) as e:
        logger.info("[Restore] No list of apps in settings copy %s: %s", copy.get("id"), e)
        return None
    return data if isinstance(data, dict) else None


def version_apps(repo_id: str, snapshot_id: str = "latest", *, inspect_only: bool = False) -> dict[str, Any]:
    """Use only an exact pairing. Older kits still restore settings and files independently,
    but timestamps alone cannot prove which database or image belonged to a file backup."""
    from backend.services import offsite_backup as ob
    from backend.services.apps_back import compose_file
    from backend.services.backup_coverage import database_exports

    repo = ob.get_repo(repo_id)
    version = pick_version(repo, ob.snapshots(repo_id), snapshot_id, inspect_only=inspect_only)
    files_id = version.get("full_id")
    out: dict[str, Any] = {"version": version["id"], "time": version.get("time"), "found": False, "apps": []}
    if not files_id:
        return out
    copies = [c for c in ob.settings_copies(repo_id) if c.get("files_id") == files_id]
    data = _listing(repo, copies[0]) if len(copies) == 1 else None
    if not data or data.get("files_id") != files_id or data.get("error"):
        return out
    paths = version.get("paths") or []
    for app in data.get("apps") or []:
        if not isinstance(app, dict) or not app.get("name") or not str(app.get("folder") or "").startswith("/"):
            continue
        folder = str(app["folder"])
        out["apps"].append({**app, "in_version": _inside(folder, paths), "here": bool(compose_file(folder))})
    out.update(found=True, files_id=files_id, listed=copies[0].get("time"), edition=data.get("edition") or "")
    out["database_exports"] = database_exports(data.get("database_exports") or [])
    return out


def image_ready(img: dict[str, Any], use_tag: list[str], request: Callable[..., Any], pull: Callable[..., Any]) -> str:
    """Puts the image an app ran before in place under its tag: '' when it is there, else why not.
    A file that pins a digest itself, or an image with no recorded digest, is left to the apply."""
    from backend.services.image_ref import DIGEST_RE, pull_params

    image, digest = str(img.get("image") or ""), str(img.get("digest") or "")
    if not image or "@" in image or not DIGEST_RE.match(digest):
        return ""
    status, info = request("GET", f"/images/{urllib.parse.quote(image, safe='/:@')}/json")
    if (
        status == 200
        and isinstance(info, dict)
        and any(str(d).endswith("@" + digest) for d in info.get("RepoDigests") or [])
    ):
        return ""
    if image in use_tag:
        return ""  # the person said yes: the apply takes the tag's current image
    name, tag = pull_params(image)
    ok, err = pull(f"{name}@{digest}")
    if not ok:
        return str(err or "the registry no longer has it")[:300]
    query = urllib.parse.urlencode({"repo": name, "tag": tag})
    status, _ = request("POST", f"/images/{urllib.parse.quote(name, safe='/:')}@{digest}/tag?{query}")
    return "" if status in (200, 201) else f"Docker did not name the image ({status})"


def restore_one(
    app: dict[str, Any],
    use_tag: list[str],
    request: Callable[..., Any] | None = None,
    pull: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Starts one app from its restored folder, where it was. {status: started | needs_ok |
    needs_tag_ok | no_files | folders_missing | pool_away | failed, ...}."""
    from backend.services import apps_back, docker_client

    if request is None:
        request = docker_client.request
    if pull is None:
        from backend.services.app_catalog import pull_image_blocking as pull
    folder = str(app.get("folder") or "")
    away = pools_away([folder]) if folder else ""
    if away:  # never started from another place: its own pool comes back first
        return {"status": "pool_away", "error": away}
    if not folder or not apps_back.compose_file(folder):
        return {"status": "no_files"}
    missing = [p for p in app.get("outside") or [] if not os.path.isdir(p)]
    if missing:
        return {"status": "folders_missing", "folders": missing}
    try:
        for img in app.get("images") or []:
            why = image_ready(img, use_tag, request, pull)
            if why:
                return {"status": "needs_tag_ok", "image": img["image"], "error": why}
        why = apps_back.start_one(str(app["name"]), os.path.dirname(folder), folder)
    except (OSError, RuntimeError, ValueError, docker_client.DockerUnavailable) as e:
        return {"status": "failed", "error": str(e)[:300]}
    if why == "needs_ok":
        return {"status": "needs_ok"}
    return {"status": "failed", "error": why} if why else {"status": "started"}


def _run_later(fn: Callable[[], Any]) -> None:
    threading.Thread(target=fn, name="restore-apps", daemon=True).start()


def start_apps(
    repo_id: str, snapshot_id: str, names: list[str], use_tag: list[str] | None = None, owner: str | None = None
) -> dict[str, Any]:
    """Step 4 as a job: the ticked apps of a backup version start again, one after the other, in the
    household's one start order for apps and machines (start_order, restored with the settings in
    step 1); apps not in it come after, by name."""
    from backend.services import offsite_backup as ob
    from backend.services import start_order
    from backend.services.jobs import job_manager

    with recovery_step() as worker:
        if _read().get("state") in ("files_pending", "apps_running"):
            raise ValueError("Wait for the current recovery step to finish before starting apps.")
        listing = version_apps(repo_id, snapshot_id)
        if not listing["found"]:
            raise ValueError("This backup version holds no list of apps matching these files.")
        by_name = {a["name"]: a for a in listing["apps"] if a["name"] in set(names)}
        chosen = [by_name[n] for n in start_order.apps_in_order(list(by_name))]
        if not chosen:
            raise ValueError("Pick at least one app.")
        job = job_manager.register(
            "restore", "Start the restored apps", owner=owner, title_id="jobs.t.restore_apps", title_params={}
        )
        previous = _read()
        # App-only launches have no earlier settings step to persist the exact snapshot.
        _write(
            {
                **previous,
                "state": "apps_running",
                "run": flag.RUN,
                "location": ob.get_repo(repo_id).get("location"),
                "files_id": listing["files_id"],
            }
        )

        @worker
        def work() -> None:
            results: dict[str, Any] = {}
            try:
                for app in chosen:
                    job_manager.update(job.id, detail=str(app["name"]))
                    results[app["name"]] = restore_one(app, list(use_tag or []))
            finally:
                mark("done", results={**(_read().get("results") or {}), **results}, finished_at=time.time())
                started = sum(1 for r in results.values() if r["status"] == "started")
                job_manager.update(job.id, detail=f"{started} of {len(chosen)} started")
                job_manager.finish(job.id, "done")
                logger.info("[Restore] Apps step: %s", {n: r["status"] for n, r in results.items()})

        try:
            _run_later(work)
        except RuntimeError:
            if _read().get("state") == "apps_running":
                if previous:
                    _write(previous)
                else:
                    flag.remove()
                job_manager.finish(job.id, "cancelled")
            raise
        return {"status": "started", "job": job.id, "apps": [a["name"] for a in chosen]}
