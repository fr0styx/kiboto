"""Restore a whole box from its off-site backup's recovery kit (RES-7).

Every off-site backup run also stores a copy of Kiboto's settings, encrypted with the backup's
recovery key, as its own small snapshot (offsite_backup.backup_settings). On new hardware the recovery kit is
then enough: `connect` reads the kit and adds the backup, `restore_settings` brings the settings
back (applied at the next start), and `start_files_restore` puts the backed-up folders back where
they were, never over a file that is already there. During such a restore the apps wait for
their files, which come back first, and then start again from the list of apps stored with the
settings copy (box_restore_apps.py, ADR 0008).
"""

from __future__ import annotations

import configparser
import contextlib
import os
import re
import shutil
import signal
import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import legacy_names, machine_key
from backend.config import DATA_DIR, RCLONE_CONFIG_FILE, logger
from backend.fsutil import atomic_write_text
from backend.services import offsite_backup as ob

_KIT_TITLE = "off-site backup: recovery kit"
_FIELD = re.compile(r"^(Name|Backup location|Recovery key|Folders in it):\s*(.*)$")
_EXPORT = re.compile(r"^(?:\d+\.\s+)?(?:export\s+)?(RESTIC_REST_USERNAME|RESTIC_PASSWORD)='([^']*)'(?=\s|$)")
_REST_PASSWORD = re.compile(r"^(?:\d+\.\s+)?(?:export\s+)?RESTIC_REST_PASSWORD='(.*)$")


class KitError(ValueError):
    """The text is not a usable recovery kit."""


def parse_kit(text: str) -> dict[str, Any]:
    """Reads a recovery kit (offsite_backup.recovery_kit): name, location, key, folders, the REST
    sign-in and the rclone settings it carries."""
    text = (text or "").replace("\r\n", "\n")
    if len(text) > 64 * 1024:
        raise KitError("This file is too big to be a recovery kit.")
    kit: dict[str, Any] = {"name": "", "location": "", "key": "", "paths": [], "rest_user": "", "rest_password": ""}
    rclone: list[str] = []
    in_rclone = False
    lines = iter(text.split("\n"))
    for raw in lines:
        line = raw.strip()
        if line.startswith("----- rclone.conf"):
            in_rclone = True
            continue
        if in_rclone:
            if line.startswith("-----"):
                in_rclone = False
            elif line:
                rclone.append(line)
            continue
        m = _FIELD.match(line)
        if m:
            label, value = m.group(1), m.group(2).strip()
            if label == "Name":
                kit["name"] = value
            elif label == "Backup location":
                kit["location"] = value
            elif label == "Recovery key":
                kit["key"] = value
            else:
                kit["paths"] = [p.strip() for p in value.split(",") if p.strip()]
            continue
        line = raw.lstrip()
        if match := _EXPORT.match(line):
            var, value = match.groups()
            if var == "RESTIC_REST_USERNAME":
                kit["rest_user"] = value
            elif not kit["key"]:
                kit["key"] = value
            line = line[match.end() :].lstrip()
        if password := _REST_PASSWORD.match(line):
            # The password is always last. Read it as data, including any literal
            # apostrophes in older kits, and undo only the quoting written by Kiboto.
            parts = [password[1]]
            while not parts[-1].replace(ob.KIT_APOSTROPHE, "").rstrip().endswith("'"):
                continuation = next(lines, None)
                if continuation is None or re.match(r"^\s*\d+\.\s+export RESTIC_PASSWORD=", continuation):
                    raise KitError("The backup server sign-in in this kit looks damaged.")
                parts.append(continuation)
            kit["rest_password"] = "\n".join(parts).rstrip()[:-1].replace(ob.KIT_APOSTROPHE, "'")
    if not kit["location"] or not kit["key"]:
        if _KIT_TITLE not in text:
            raise KitError("This is not a Kiboto recovery kit: it has no backup location and key.")
        raise KitError("The recovery kit is missing its backup location or key.")
    if not re.fullmatch(r"[A-Za-z0-9_\-]{16,128}", kit["key"]):
        raise KitError("The recovery key in this kit looks damaged.")
    kit["rclone"] = "\n".join(rclone)
    return kit


def _repo_id(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:30] or "restored"
    taken = {r["id"] for r in ob.list_repos()}
    rid = base if base[0].isalnum() else f"r{base}"
    n = 2
    while rid in taken:
        rid = f"{base}-{n}"
        n += 1
    return rid


def _add_rclone_remote(conf: str, location: str) -> None:
    """Adds the kit's rclone remote to Kiboto's rclone settings. A remote of the same name that is
    already there and different is not replaced."""
    if not location.startswith("rclone:"):
        return
    if not conf:
        raise KitError("This kit is for a cloud backup but holds no rclone settings.")
    new = configparser.RawConfigParser()
    try:
        new.read_string(conf)
    except configparser.Error as e:
        raise KitError("The rclone settings in this kit are damaged.") from e
    remote = location.split(":", 2)[1]
    if not new.has_section(remote):
        raise KitError(f"The kit's rclone settings have no remote called {remote}.")
    from backend.services import rclone_conf

    with rclone_conf.locked(RCLONE_CONFIG_FILE):
        try:
            cur = rclone_conf.read(RCLONE_CONFIG_FILE)  # unreadable: refused, never written back emptied
        except rclone_conf.ConfError as e:
            raise KitError(str(e)) from None
        if cur.has_section(remote):
            if dict(cur.items(remote)) != dict(new.items(remote)):
                raise KitError(f"An rclone remote called {remote} already exists with other settings.")
            return
        cur.add_section(remote)
        for k, v in new.items(remote):
            cur.set(remote, k, v)
        rclone_conf.write(RCLONE_CONFIG_FILE, cur)  # 0600 from the first byte, fsynced


def _write_key(repo_id: str, key: str) -> None:
    os.makedirs(ob.KEY_DIR, mode=0o700, exist_ok=True)
    atomic_write_text(ob._key_file(repo_id), key, 0o600)  # whole or not at all, fsynced


def connect(kit_text: str) -> dict[str, Any]:
    """Adds the backup a recovery kit describes, without a schedule, and reads its versions.
    The backup is only read here; nothing is written to it."""
    kit = parse_kit(kit_text)
    for repo in ob.list_repos():
        if repo.get("location") == kit["location"]:
            raise KitError(f"This backup is already connected as {repo.get('name') or repo['id']}.")
    _add_rclone_remote(kit["rclone"], kit["location"])
    rid = _repo_id(kit["name"])
    paths = [p for p in kit["paths"] if ob._in_storage(p)] or [p for p in kit["paths"] if p.startswith("/")]
    _write_key(rid, kit["key"])
    done = False
    try:
        repo = ob.save_repo(
            rid,
            kit["name"] or rid,
            kit["location"],
            paths or ["/mnt/user"],
            hour=None,  # no backups into it until someone turns the schedule on again
            rest_user=kit["rest_user"],
            rest_password=kit["rest_password"],
        )
        ob._update(rid, initialized=True, kit_saved_at=time.time(), restored_from_kit=time.time())
        versions = ob.snapshots(rid)
        settings = ob.settings_copies(rid)
        done = True
    finally:
        if not done:  # a kit that does not open its backup leaves nothing behind
            ob.delete_repo(rid)
            try:
                os.remove(ob._key_file(rid))
            except OSError:
                logger.debug("[Restore] no key file to remove for %s", rid, exc_info=True)
    return {"repo": repo, "versions": versions, "settings": settings}


class RecoveryKeyNeeded(ValueError):
    """The settings copy holds the data key of the machine it comes from, wrapped under that machine's
    recovery key: it is typed to bring them back (Kiboto OS)."""


KEY_NEEDED = (
    "These settings hold the data key of the machine they come from (its AI history is encrypted with "
    "it). Type that machine's recovery key, from its recovery sheet, to bring them back."
)


def restore_settings(
    repo_id: str,
    snapshot_id: str = "latest",
    recovery_key: str = "",
    user_id: str = "",
    password: str = "",
    before_staging: Callable[[], object] | None = None,
) -> dict[str, Any]:
    """Brings back the settings copy of a backup. Like an uploaded settings backup it is checked,
    then staged and applied at the next start (backup_engine.restore_backup_archive). On Kiboto OS a
    copy that carries its machine's data key (offsite_backup.keep_data_key) is opened with that
    machine's recovery key (RecoveryKeyNeeded until it is typed), and the key becomes this machine's
    through the host door with the administrator's password, as with a settings copy found on the
    drives (pool_copy.restore). `before_staging` runs once the copy is read and before anything is
    staged (the root service's password check)."""
    from backend.services.backup_engine import discard_staged_restore

    repo = ob.get_repo(repo_id)
    if not re.fullmatch(r"[0-9a-f]{6,64}|latest", snapshot_id):
        raise ValueError("Pick a settings copy.")
    copies = ob.settings_copies(repo_id)
    if not copies:
        raise ValueError("This backup holds no copy of the settings yet.")
    matches = (
        copies[:1]
        if snapshot_id == "latest"
        else [c for c in copies if (c.get("full_id") or c["id"]).startswith(snapshot_id)]
    )
    chosen = matches[0] if len(matches) == 1 else None
    if not chosen:
        raise KeyError("No such settings copy.")
    folder = (chosen.get("paths") or [""])[0]
    scratch = tempfile.mkdtemp(prefix="kiboto-settings-")
    try:
        ob.run_restic(repo, ["restore", chosen.get("full_id") or chosen["id"], "--target", scratch], timeout=1800)
        # a version made before the rebrand holds the settings under the name of then
        found = legacy_names.existing(
            os.path.join(scratch, folder.lstrip("/")), ob.SETTINGS_FILE, legacy_names.OLD_OFFSITE_SETTINGS_FILE
        )
        if not os.path.isfile(found):
            raise ValueError("The settings copy could not be read from the backup.")
        box, data_key = _data_key(os.path.dirname(found), recovery_key)
        if before_staging is not None:
            before_staging()
        result = _stage(found, ob.recovery_key(repo_id), data_key)
        if data_key:
            try:
                machine_key.adopt(data_key, box, user_id=user_id, password=password)
            except PermissionError:
                discard_staged_restore(DATA_DIR)  # the root service refused the password: nothing comes back
                raise
            from backend.services import pool_copy

            # the search index is encrypted with the key just replaced: the next start drops it and
            # builds it again, and takes the restored pools as its own (as a settings copy on the pools)
            pool_copy.mark_adopted()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    from backend.services import box_restore_apps

    box_restore_apps.begin(str(repo.get("location") or ""), chosen["id"], chosen.get("files_id") or "")
    return {"restored": (result or {}).get("restored"), "from": chosen["time"], **restart_to_apply()}


def _data_key(folder: str, typed: str) -> tuple[dict[str, Any], str]:
    """The wrapped data key beside the settings, and the data key opened with `typed` ('' when the
    copy carries none, or off Kiboto OS)."""
    from backend.fsutil import read_json
    from backend.services.pool_copy import WRAPPED

    box = read_json(os.path.join(folder, WRAPPED), None)
    if not isinstance(box, dict) or not machine_key.active():
        return {}, ""
    recovery = machine_key.tidy(typed)
    if not recovery:
        raise RecoveryKeyNeeded(KEY_NEEDED)
    try:
        return box, machine_key.unwrap(box, recovery)
    except machine_key.MachineKeyError:
        raise ValueError("That is not the recovery key of the machine these settings come from.") from None


def _stage(found: str, passphrase: str, data_key: str) -> dict[str, Any]:
    """Today's settings saved first, under this machine's own key, then the copy staged under its
    own data key (as pool_copy._stage). The snapshot taken under the copy's key could not open this
    machine's AI databases ("file is not a database")."""
    from backend import db_crypto
    from backend.services.backup_engine import restore_backup_archive
    from backend.services.data_snapshot import take_snapshot

    try:
        saved = take_snapshot(DATA_DIR, label="pre-restore", extra={"kind": "restore"})
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as e:
        raise ValueError(f"Could not save the current data before restoring: {e}") from e
    # the copy's AI databases are encrypted with its own data key, which becomes this machine's
    keyed = db_crypto.key_for_this_thread(data_key) if data_key else contextlib.nullcontext()
    with open(found, "rb") as f, keyed:
        return {**restore_backup_archive(f, passphrase=passphrase, snapshot=False, staged=True), "snapshot": saved}


def restart_to_apply(delay: float = 2.0) -> dict[str, Any]:
    """Restarts Kiboto so a staged restore is applied, when Docker will start it again by itself
    (restart policy always or unless-stopped). Otherwise says that someone has to."""
    from backend import runtime
    from backend.services import host_basics, nas_name

    if runtime.managed_host():  # a service of the machine: the machine starts it again
        return {"restarting": host_basics.restart_kiboto(int(delay))}
    policy = ((nas_name._self().get("HostConfig") or {}).get("RestartPolicy") or {}).get("Name", "")
    if policy not in ("always", "unless-stopped"):
        return {"restarting": False}

    def _later() -> None:
        time.sleep(delay)
        from backend.services import vm_qemu

        vm_qemu.machines_first()  # running virtual machines end with Kiboto: they are asked first
        logger.warning("[Restore] Restarting to apply the restored settings")
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=_later, name="restore-restart", daemon=True).start()
    return {"restarting": True}


# ---- the files ----


def _files_plan(
    repo_id: str, snapshot_id: str, apps_overwrite: bool | None = None
) -> tuple[dict[str, Any], list[list[str]], list[str]]:
    """One restic restore per folder, each into that same folder (snapshot:folder --target folder),
    so nothing outside the folders is touched, not even their parents' permissions. The apps'
    folders come first; during a whole-box restore they replace what an app made too early
    (box_restore_apps.overwrite_modes, ADR 0008)."""
    from backend.services import box_restore_apps

    repo = ob.get_repo(repo_id)
    chosen = box_restore_apps.pick_version(repo, ob.snapshots(repo_id), snapshot_id)
    paths = [p.rstrip("/") for p in chosen.get("paths") or [] if ob._in_storage(p)]
    if not paths:
        raise ValueError("None of this version's folders are on this NAS's storage. Create the shares first.")
    away = box_restore_apps.pools_away(paths)
    if away:  # an app's folder on a pool picked for apps: put back only onto that pool
        raise ValueError(away)
    for p in paths:
        ob._refuse_locked_target(p)
    paths = box_restore_apps.apps_first(paths)
    # A legacy settings copy may have no pairing. Keep the chosen files across restarts and retries.
    if chosen.get("full_id") and box_restore_apps.holds_apps():
        box_restore_apps.pin_files(chosen["full_id"])
    modes = box_restore_apps.overwrite_modes(paths, apps_overwrite)
    sid = chosen.get("full_id") or chosen["id"]
    runs = [["restore", "--json", f"{sid}:{p}", "--target", p, "--overwrite", modes[p]] for p in paths]
    return repo, runs, paths


def start_files_restore(
    repo_id: str, snapshot_id: str = "latest", owner: str | None = None, apps_overwrite: bool | None = None
) -> dict[str, Any]:
    """Puts every folder of a backup version back where it was, as a job. Files that are already
    there are left as they are (restic --overwrite never), so a half-done restore can run again;
    only the apps' folders of a whole-box restore replace what is there, which is kept (ADR 0008,
    box_restore_swap)."""
    from backend.services import box_restore_apps, box_restore_guard, box_restore_swap
    from backend.services.jobs import job_manager

    with box_restore_guard.recovery_step() as worker:
        repo, runs, paths = _files_plan(repo_id, snapshot_id, apps_overwrite)
        token = box_restore_apps.restore_token()
        rid = repo["id"]
        job = job_manager.register(
            "restore",
            f"Bring back all files from {repo['name']}",
            owner=owner,
            cancel=lambda: ob.cancel(rid),
            title_id="jobs.t.restore_all",
            title_params={"repo": repo["name"]},
        )

        @worker
        def restore_all(_repo: dict[str, Any]) -> None:
            def run(args: list[str], target: str) -> None:
                try:
                    ob._run(
                        repo,
                        args,
                        track=True,
                        on_line=lambda text: ob._progress(job.id, ob._message(text), "files_restored"),
                    )
                finally:
                    ob._clear_bits(target, None)

            try:
                for path, args in zip(paths, runs, strict=True):
                    if box_restore_apps.restore_token() != token:
                        raise RuntimeError("The active recovery changed. Check the selected backup and try again.")
                    ob._refuse_locked_target(path)
                    job_manager.update(job.id, detail=path)
                    os.makedirs(path, exist_ok=True)
                    if args[-1] == "always":  # an apps' folder: replaced whole, never overlaid (ST-5)
                        box_restore_swap.replace_folder(
                            path, lambda stage, a=args: run(box_restore_swap.with_target(a, stage), stage)
                        )
                    else:
                        run(args, path)
            except (ob.ResticError, OSError, RuntimeError, ValueError) as e:
                job_manager.finish(job.id, "error", error=str(e))
                raise
            box_restore_apps.files_done(token)  # the apps step is next
            job_manager.finish(job.id, "done")

        try:
            ob._start(rid, restore_all, repo)
        except ob.BusyError:
            job_manager.finish(job.id, "cancelled")
            raise
        return {"status": "started", "job": job.id, "paths": paths}
