"""Friends' Kiboto F5 (ADR 0028, decision 3): restoring from a friend's box, on a new box (one that lost
everything else: the friend backup code and the friend's help are enough).

1. **The restore invite**: the friend makes one on their box for this household's backup there and
   sends it privately; this box takes it (`take`), and the owners read the check numbers to each other on
   a call, as for any pairing (fed_pairing). Friends' Kiboto must be on here; a friend on another network
   is reached through a tunnel as F3 does.
2. **The code** (`claim`): typed once both owners pressed *They match*; never kept until it fits. It
   proves itself to the friend's box with an HMAC over the pairing's transcript (fed_code.claim_mac); the
   friend's box then hands this box the backup's place and sign-in (sealed) and blocks the old box key.
   The code's restic key opens the backup; the backup's own key, kept in it, then replaces it here, so
   the settings copies sealed with that key open too. The backup is kept like one this box made (Your
   backups on friends' boxes), without a schedule until its owner sets one, and the code stays this box's.
3. **Bringing back** (`bring_back`): pick a version and its folders. Into a new folder by default
   (`<a shared folder here>/Restored from <box> <date>`, never over anything); or back where they were,
   only into folders that are there and never over a file already there. The settings come back through
   the whole-box restore's own step (Backup: restore-settings), which asks for the password the restore
   permit needs on Kiboto OS. The friend's box never reads the backup: restic decrypts here."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any

from backend.config import logger
from backend.fsutil import atomic_write_text
from backend.services import fed_backup_guest, fed_code, fed_pairing, offsite_backup, peer_link
from backend.services.peer_link import LinkError

PLACES = ("new", "back")
RESYNC_SECS = 30 * 86400  # how long after a restore the sign-in is looked at (the old settings may come back)
_KEY = re.compile(r"^[A-Za-z0-9_\-]{16,128}$")
_SNAP = re.compile(r"^[0-9a-f]{6,64}$")


def _spawn(target: Any, name: str, *args: Any) -> None:
    """The files come back beside the request (tests/conftest.py keeps it from starting for real)."""
    threading.Thread(target=target, args=args, daemon=True, name=name).start()


# --- the invite and the code ---------------------------------------------------------------------------
def take(text: str, actor: str = "") -> dict[str, Any]:
    """Takes a friend's restore invite: the pairing waits for the check numbers (as fed_pairing.join)."""
    return fed_pairing.join(text, actor, restoring=True)


def _friend(peer: str) -> dict[str, Any]:
    link = peer_link.link(peer)
    if link is None or link.get("origin") != "friend":
        raise LinkError("not_found", "No friend's box with that id is paired here.")
    return link


THEIRS = {
    "bad_code": "That code does not open a backup on {box}. Check each group, or ask its owner whether the "
    "restore invite was made for your backup.",
    "expired": "The restore pairing ran out. Ask {box} for a new restore invite.",
    "not_given": "{box} does not keep a backup of this household.",
    "not_allowed": "{box} does not keep a backup of this household.",
    "ended": "{box} no longer takes new backups from this box.",
}


def _asked(peer: str, op: str, args: dict[str, Any], name: str) -> dict[str, Any]:
    try:
        said = peer_link.call(peer, op, args)
    except LinkError as e:
        if e.key in ("not_linked", "replay", "epoch"):
            raise LinkError("not_both", f"{name} has not confirmed the check numbers yet.") from None
        if e.key == "refused" and getattr(e, "theirs", ""):
            return {"error": str(e), "reason": e.theirs}  # the friend's box said why
        raise
    if not isinstance(said, dict):
        raise LinkError("refused", f"{name} refused.")
    return said


def _answer(peer: str, link: dict[str, Any], raw: bytes) -> dict[str, Any]:
    """The backup's place and sign-in from the friend's box: by the claim when this box was paired by a
    restore invite, else (a claim made already, or a box that backs up there) as fbk.open gives them."""
    name = str(link.get("name") or "")
    if link.get("restoring") and link.get("pair_said"):
        mac = fed_code.claim_mac(fed_code.proof_key(raw, peer), str(link["pair_said"]), peer_link.my_id())
        said = _asked(peer, "fbk.claim", {"find": fed_code.find_id(raw, peer), "mac": mac}, name)
        if said.get("reason") != "not_restore":
            return said
    return _asked(peer, "fbk.open", {}, name)


def claim(peer: str, code: str, actor: str = "") -> dict[str, Any]:
    """Proves the friend backup code to the friend's box and connects the backup it keeps; what it holds
    (contents). LinkError "bad_code" when the code is not whole, does not fit there or does not open it.
    A connect that fails leaves nothing behind; typing the code again tries again."""
    if not peer_link.friends_enabled():
        raise LinkError("off", "Turn on Friends' Kiboto first.")
    link = _friend(peer)
    raw = fed_code.parse(code)
    name = str(link.get("name") or "")
    said = _answer(peer, link, raw)
    if said.get("error"):
        reason = str(said.get("reason") or "refused")
        raise LinkError(reason, THEIRS.get(reason, "{box} refused.").format(box=name))
    rid, made = _connect(peer, link, said, fed_code.restic_password(raw, peer))
    fed_backup_guest.adopt(peer, said)  # its way out (a friend's tunnel) before restic reaches it
    try:
        key_id = _own_key(rid)
    except offsite_backup.ResticError as e:
        if made:
            _forget(peer, rid)
        wrong = "wrong password" in str(e) or "no key found" in str(e)
        if wrong:
            raise LinkError("bad_code", THEIRS["bad_code"].format(box=name)) from None
        raise LinkError("unreachable", f"The backup on {name} could not be read: {e}") from None
    peer_link.update(peer, restoring="", pair_said="")
    fed_backup_guest.set_fields(peer, restored_at=time.time(), resync_until=time.time() + RESYNC_SECS)
    fed_code.adopt(raw, peer, key_id)
    peer_link.audit("federation.restored_from", f"{name}: the backup kept there is connected", actor)
    return contents(peer)


def _forget(peer: str, rid: str) -> None:
    offsite_backup.delete_repo(rid)
    fed_backup_guest.forget(peer)
    try:
        os.remove(offsite_backup._key_file(rid))
    except OSError:
        logger.debug("[Federation] no key file to remove for %s", rid, exc_info=True)


def _connect(peer: str, link: dict[str, Any], said: dict[str, Any], password: str) -> tuple[str, bool]:
    """The backup on the friend's box as an off-site backup here, opened with the code's key: its id, and
    whether it was made now."""
    rid = fed_backup_guest.repo_id(peer)
    location = fed_backup_guest.place(link, str(said.get("path") or ""))
    try:
        old = offsite_backup.get_repo(rid)
    except KeyError:
        old = None
    if old is not None and old.get("location") != location:
        raise LinkError("exists", "A backup to that box is set up here already. Stop it first.")
    os.makedirs(offsite_backup.KEY_DIR, mode=0o700, exist_ok=True)
    atomic_write_text(offsite_backup._key_file(rid), password, 0o600)
    offsite_backup.save_repo(
        rid,
        f"{link.get('name') or 'Friend'}'s Kiboto",
        location,
        ["/mnt/user"],
        hour=None,  # nothing is sent until the owner sets the backup up again
        rest_user=str(said.get("user") or ""),
        rest_password=str(said.get("password") or ""),
    )
    offsite_backup._update(rid, initialized=True, kit_saved_at=time.time(), restored_from_kit=time.time())
    return rid, old is None


def _own_key(rid: str) -> str:
    """The backup's own key, kept in it by the old box (fed_code), replaces the code's key here; the id of
    the code's key in the backup ('' when restic does not say). Without a kept key the code's key stays."""
    repo = offsite_backup.get_repo(rid)
    offsite_backup.run_restic(repo, ["cat", "config"], timeout=300)  # the code's key opens it, or ResticError
    try:
        mine = [r["id"] for r in fed_code.key_ids(repo) if r.get("current")]
        key = _kept_key(repo)
    except offsite_backup.ResticError as e:
        logger.info("[Federation] the backup's own key was not read: %s", e)
        mine, key = [], ""
    if key:
        path = offsite_backup._key_file(rid)
        with open(path, encoding="utf-8") as f:
            code_key = f.read()
        atomic_write_text(path, key, 0o600)
        try:
            offsite_backup.run_restic(repo, ["cat", "config"], timeout=300)
        except offsite_backup.ResticError:
            atomic_write_text(path, code_key, 0o600)  # the kept key does not open it: the code's key stays
    return mine[0] if mine else ""


def _kept_key(repo: dict[str, Any]) -> str:
    out = offsite_backup.run_restic(repo, ["snapshots", "--json", "--tag", fed_code.KEY_TAG], timeout=600)
    try:
        snaps = sorted(json.loads(out or "[]"), key=lambda s: str(s.get("time") or ""), reverse=True)
    except ValueError:
        return ""
    for snap in snaps:
        paths = snap.get("paths") or []
        if not paths or not _SNAP.match(str(snap.get("id") or "")):
            continue
        key = offsite_backup.run_restic(repo, ["dump", snap["id"], f"{paths[0]}/{fed_code.KEY_NAME}"], timeout=300)
        if _KEY.match(key.strip()):
            return key.strip()
    return ""


# --- what is in it, and bringing it back ----------------------------------------------------------------
def contents(peer: str) -> dict[str, Any]:
    """The backup on that friend's box: its versions (newest first, with their folders) and settings copies."""
    rid = fed_backup_guest.repo_id(peer)
    try:
        offsite_backup.get_repo(rid)
    except KeyError:
        raise LinkError("not_found", "No backup on that box is connected here.") from None
    rec = fed_backup_guest.record(peer) or {}
    return {
        "peer": peer,
        "name": rec.get("name") or "",
        "repo": rid,
        "versions": offsite_backup.snapshots(rid),
        "settings": offsite_backup.settings_copies(rid),
        "shares": _shares(),
    }


def _shares() -> list[dict[str, str]]:
    """The shared folders here a restore may go into (a new folder inside one of them)."""
    from backend.services.app_catalog import share_mounts

    try:
        found = share_mounts()
    except (OSError, RuntimeError, ValueError):
        return []
    return [{"name": n, "path": p} for n, p in sorted(found.items()) if os.path.isdir(p)]


def _version(rid: str, snapshot: str) -> dict[str, Any]:
    if not _SNAP.match(snapshot or ""):
        raise ValueError("Pick a backup version.")
    for v in offsite_backup.snapshots(rid):
        if str(v.get("full_id") or "").startswith(snapshot) or v.get("id") == snapshot:
            return v
    raise ValueError("That version is not in the backup.")


def _new_folder(into: str, box: str) -> str:
    """<into>/Restored from <box> <date>, or with (2), (3)... when that is there already."""
    from backend.services.shared_folders import in_a_shared_folder

    if not into.startswith("/") or ".." in into.split("/") or not os.path.isdir(into) or not in_a_shared_folder(into):
        raise ValueError("Choose a shared folder on this box to restore into.")
    clean = re.sub(r"[/\\\x00-\x1f]", "", box)[:60] or "a friend's box"
    base = os.path.join(into, f"Restored from {clean} {time.strftime('%Y-%m-%d')}")
    target, n = base, 2
    while os.path.lexists(target):
        target, n = f"{base} ({n})", n + 1
    return target


def bring_back(
    peer: str, snapshot: str, folders: list[str], place: str = "new", into: str = "", owner: str | None = None
) -> dict[str, Any]:
    """Brings back folders of a version as one job. `new`: into a new folder inside the shared folder
    `into`; `back`: where they were, only into folders that are there, files already there kept."""
    rid = fed_backup_guest.repo_id(peer)
    repo = offsite_backup.get_repo(rid)
    if place not in PLACES:
        raise ValueError("Choose where the files go.")
    version = _version(rid, snapshot)
    picked = [p for p in version.get("paths") or [] if p in set(folders or [])]
    if not picked:
        raise ValueError("Tick at least one folder of that version.")
    box = str((fed_backup_guest.record(peer) or {}).get("name") or repo.get("name") or "")
    target = _new_folder(into, box) if place == "new" else ""
    if offsite_backup.busy(rid):
        raise offsite_backup.BusyError("A backup or restore of this backup is already running.")
    from backend.services.jobs import job_manager

    names = ", ".join(os.path.basename(p.rstrip("/")) or p for p in picked)
    where = str(repo.get("name") or box)
    job = job_manager.register(
        "restore",
        f"Restore {names} from {where}",
        owner=owner,
        cancel=lambda: offsite_backup.cancel(rid),
        title_id="jobs.t.restore",  # the words of an off-site restore's job
        title_params={"name": names, "repo": where},
    )
    _spawn(_run, "fed-restore-files", rid, str(version["full_id"]), picked, target, job.id)
    return {"job": job.id, "folders": picked, "target": target}


def _run(rid: str, sid: str, folders: list[str], target: str, job_id: str) -> None:
    from backend.services.jobs import job_manager

    # The jobs list reads each left-out item as {path, error} (jobscv-b), like a copy's or a backup's.
    skipped: list[dict[str, str]] = []
    try:
        with offsite_backup.held(rid):
            for folder in folders:
                job_manager.update(job_id, detail=folder)
                if target:
                    offsite_backup.restore(rid, sid, folder, target)
                elif _back(rid, sid, folder, job_id) is False:
                    skipped.append({"path": folder, "error": "Files already there were kept; the rest came back."})
    except (offsite_backup.ResticError, offsite_backup.BusyError, OSError, ValueError, KeyError) as e:
        job_manager.finish(job_id, "error", error=str(e)[:300])
        return
    if skipped:
        job_manager.finish(job_id, "done", skipped=skipped, skipped_n=len(skipped))
    else:
        job_manager.finish(job_id, "done")


def _back(rid: str, sid: str, folder: str, job_id: str) -> bool:
    """One folder back where it was (restic `version:folder` into it, --overwrite never). False when that
    folder is not here (it is not made: a shared folder comes back with the settings)."""
    if os.path.islink(folder) or not offsite_backup._in_storage(folder):
        return False
    offsite_backup._refuse_locked_target(folder)
    if not os.path.isdir(folder):
        return False
    from backend.services.shared_folders import in_a_shared_folder

    if not in_a_shared_folder(folder):
        return False
    repo = offsite_backup.get_repo(rid)
    args = ["restore", "--json", f"{sid}:{folder}", "--target", folder, "--overwrite", "never"]

    def line(text: str) -> None:
        offsite_backup._progress(job_id, offsite_backup._message(text), "files_restored")

    try:
        offsite_backup._run(repo, args, track=True, on_line=line)
    finally:
        offsite_backup._clear_bits(folder, None)
    return True


# --- after the old box's settings came back ----------------------------------------------------------------
def hourly(now: float | None = None) -> int:
    """For 30 days after a restore from a friend's box: the backup's place and sign-in there as the friend's
    box gives them. Bringing back the lost box's settings (the whole-box restore) brings back its backups
    as they were, with the sign-in the restore replaced. How many were set right."""
    now = time.time() if now is None else now
    done = 0
    for row in fed_backup_guest.status():
        rec = fed_backup_guest.record(str(row["peer"])) or {}
        if float(rec.get("resync_until") or 0) <= now:
            continue
        try:
            done += _resync(str(row["peer"]))
        except (LinkError, KeyError, ValueError) as e:
            logger.info("[Federation] the sign-in of a restored backup was not looked at: %s", e)
    return done


def _resync(peer: str) -> int:
    from backend import secret_box

    rid = fed_backup_guest.repo_id(peer)
    repo = offsite_backup.get_repo(rid)
    link = _friend(peer)
    said = _asked(peer, "fbk.open", {}, str(link.get("name") or ""))
    if said.get("error"):
        return 0
    location = fed_backup_guest.place(link, str(said.get("path") or ""))
    try:
        same = secret_box.unseal(str(repo.get("rest_password") or "")) == said.get("password")
    except secret_box.SecretBoxError:
        same = False
    if same and repo.get("location") == location and repo.get("rest_user") == said.get("user"):
        return 0
    offsite_backup.save_repo(
        rid,
        str(repo.get("name") or rid),
        location,
        repo.get("paths") or ["/mnt/user"],
        keep=repo.get("keep"),
        hour=repo.get("hour"),
        rest_user=str(said.get("user") or ""),
        rest_password=str(said.get("password") or ""),
        apps=repo.get("apps"),
    )
    offsite_backup._update(rid, kit_saved_at=repo.get("kit_saved_at"))
    fed_backup_guest.adopt(peer, said)
    return 1


# --- what the page shows -----------------------------------------------------------------------------------
def status() -> dict[str, Any]:
    """Restores waiting for the code (paired by a restore invite) and backups found again on friends' boxes."""
    waiting = []
    for row in peer_link.status()["links"]:
        link = peer_link.link(str(row["id"])) or {}
        if link.get("origin") == "friend" and link.get("restoring"):
            waiting.append(
                {"peer": row["id"], "name": row["name"], "fingerprint": row["fingerprint"], "both": row["both"]}
            )
    found = []  # backups found again on friends' boxes with the code (the others are on Backups as ever)
    for b in fed_backup_guest.status():
        if b.get("repo") and (fed_backup_guest.record(str(b["peer"])) or {}).get("restored_at"):
            found.append({"peer": b["peer"], "name": b["name"], "repo": b["repo"]})
    return {"waiting": waiting, "found": found}
