"""
Pre-update snapshots of the Kiboto data folder (OPS-03).

The updater takes one right after stopping the old container and restores it
when it rolls back, so the previous version never runs against databases the
new version already migrated. Snapshots live in data/backups/pre-update/; the
newest KEEP are kept.

Going back keeps today's sign-ins (services/signin_carry): that day's passwords, and people and
passkeys removed since, do not come back with the settings. It also keeps what is true of today's
disks (services/records_carry): which folders are encrypted, and where machines' disk files are.

Not included: the AI search index (rag_index.db, rebuildable and large),
caches, and the backups folder itself.
"""

import errno
import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import time
from typing import Any, Optional

from backend import legacy_names
from backend import settings as _settings
from backend.fsutil import atomic_write_json, first_bytes, read_json, read_small_file

logger = logging.getLogger("kiboto.data_snapshot")

SNAPSHOT_SUBDIR = os.path.join("backups", "pre-update")
DAILY_SUBDIR = os.path.join("backups", "daily")
KEEP = 3  # newest snapshots kept; the newest one taken from a Stable build is kept as well (OPS-5)
LAST_RUN = "last_run.json"  # the build that last ran on this data folder (OPS-4)
RECENT_SNAPSHOT_SECS = 3600
INCLUDE_DIRS = ("rclone", "samba", "sftp", "nfs", "stacks")
# the calendar's and the contacts' sync marks are this machine's (A11-REL-12)
SKIP_PREFIXES = ("shared_links.json", "rag_index.db", "calendar_sync.mark", "contacts_sync.mark")
SKIP_SUFFIXES = (".png", ".bmp", ".jpg", ".py", ".tmp", "-wal", "-shm", ".lock")
MANIFEST = "manifest.json"
SIGN_INS_SAID: list[str] = []  # why the last restore could not keep today's sign-ins; empty when it did
SIGN_INS_MARK = "sign-ins: "  # before that reason in what `restore` prints, for the updater


def _wanted_file(name: str) -> bool:
    return not name.startswith(SKIP_PREFIXES) and not name.endswith(SKIP_SUFFIXES)


def _copy_db(src: str, dst: str) -> None:
    """Consistent copy of a SQLite file (includes anything still in its WAL); encrypted files stay encrypted."""
    from backend import db_crypto

    if db_crypto.applies_to(src) and db_crypto.is_encrypted(src) and not db_crypto.enabled():
        # The updater's helper has no data key (AI-20). Kiboto is stopped while it snapshots, so the
        # encrypted file is copied as it is; unsaved changes in its WAL would be lost, so refuse then.
        wal = src + "-wal"
        if os.path.exists(wal) and os.path.getsize(wal) > 0:
            raise RuntimeError(f"{os.path.basename(src)} has unsaved changes in its WAL")
        shutil.copy2(src, dst)
        return
    db_crypto.copy(src, dst)


def ask_for_key(data_dir: str) -> None:
    """Raises DataKeyError, its sentence for a person, when a copy of this folder would fail for want of
    the data key (_copy_db): asked before Kiboto is stopped for it. Root asks this too (the host door)."""
    from backend import db_crypto

    for name in filter(_wanted_file, db_crypto.ENCRYPTED_NAMES):
        head = first_bytes(os.path.join(data_dir, name), len(db_crypto.SQLITE_HEADER))
        if head is not None and head != db_crypto.SQLITE_HEADER:  # an empty one is opened with the key too
            db_crypto.ask_for_key()


def failures() -> tuple[type[BaseException], ...]:
    """What taking or putting back a snapshot fails with, each with a sentence that says why: a data key
    that can't be opened is a RuntimeError, a damaged database one of SQLite's own."""
    from backend import db_crypto

    return (OSError, ValueError, RuntimeError, *db_crypto.errors())


def current_build() -> str:
    """This build: version plus short commit (edge builds share a version number)."""
    from backend import __version__

    commit = _settings.current("build_commit")[:7]
    return f"{__version__}+{commit}" if commit else __version__


def is_stable_tag(image_tag: str) -> bool:
    """latest, stable or a version tag (1.9, 1.9.4, v1.9.4, with or without -core)."""
    last = image_tag.split("/")[-1]
    tag = last.rsplit(":", 1)[1] if ":" in last else "latest"
    tag = tag.removesuffix("-core")
    return tag in ("latest", "stable") or bool(re.fullmatch(r"v?\d+\.\d+(\.\d+)?", tag))


def snapshot_if_build_changed(data_dir: str, build: str | None = None) -> str | None:
    """At startup: if a different build ran on this data folder last, and the in-app updater
    didn't just snapshot it, take a snapshot before anything is migrated. Updates from the
    Unraid Docker tab or `docker compose pull` get one too (OPS-4)."""
    build = build or current_build()
    path = os.path.join(data_dir, LAST_RUN)
    prev = str((read_json(path, {}) or {}).get("build") or "")
    taken = None
    if prev and prev != build:
        now = time.time()
        recent = [
            s
            for s in list_snapshots(data_dir)
            if s.get("to_build") == build and 0 <= now - float(s.get("created_at") or 0) < RECENT_SNAPSHOT_SECS
        ]
        if not recent:
            taken = take_snapshot(
                data_dir,
                label=f"from-{prev}",
                extra={"kind": "startup", "from_build": prev, "from_version": prev.split("+")[0], "to_build": build},
            )
    atomic_write_json(path, {"build": build, "at": time.time()})
    return taken


START_ANYWAY = "KIBOTO_START_WITHOUT_SNAPSHOT"


def refuse_without_snapshot(err: BaseException) -> None:
    """A new build whose safety snapshot failed (a full disk, say) stops before it migrates any
    database, as the in-app updater does, so the previous image still runs on this data. Setting
    KIBOTO_START_WITHOUT_SNAPSHOT=1 starts it anyway (NREL-19)."""
    if legacy_names.getenv(START_ANYWAY, "").strip().lower() in ("1", "true", "yes"):
        logger.error(
            "[Main] No snapshot of the data folder for the new build (%s); starting anyway (%s)", err, START_ANYWAY
        )
        return
    logger.critical(
        "[Main] Could not snapshot the data folder before this new version changes it (%s). Nothing was "
        "changed: free some space in the data folder and restart, go back to the previous image, or set "
        "%s=1 to start without a way back.",
        err,
        START_ANYWAY,
    )
    raise SystemExit(4) from err


def snapshot_root(data_dir: str) -> str:
    return os.path.join(data_dir, SNAPSHOT_SUBDIR)


def _unreadable(path: str) -> bool:
    """A file Kiboto can't read because it isn't Kiboto's: Samba keeps its password databases as root
    in samba/private, inside the data folder. Only without root (the web user, ADR 0006 step 9): as
    root every error still fails the snapshot."""
    return hasattr(os, "geteuid") and os.geteuid() != 0 and not os.access(path, os.R_OK)


def _skip_special_files(directory: str, names: list[str]) -> list[str]:
    """Sockets, FIFOs and device nodes can't be copied (e.g. Samba's msg.sock); they hold no data.
    Half-written files of an atomic save (.tmp-*, *.tmp) are skipped too: they vanish when the save
    renames them, which failed the first snapshot at start-up (CI smoke test, 11 Nov 2026)."""
    skip = []
    for n in names:
        if n.startswith(".tmp-") or n.endswith(".tmp"):
            skip.append(n)
            continue
        try:
            mode = os.lstat(os.path.join(directory, n)).st_mode
        except OSError:
            continue
        if stat.S_ISSOCK(mode) or stat.S_ISFIFO(mode) or stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
            skip.append(n)
        elif _unreadable(os.path.join(directory, n)):
            skip.append(n)
            _LEFT_OUT.append(os.path.join(directory, n))
    return skip


_LEFT_OUT: list[str] = []  # files left out of the snapshot being taken because they aren't Kiboto's


def _copytree_settled(src: str, dst: str) -> None:
    """copytree that forgives a file which disappeared between listing and copying (it was replaced
    by an atomic save); any other error still fails the snapshot."""
    try:
        shutil.copytree(src, dst, symlinks=True, ignore=_skip_special_files)
    except shutil.Error as e:
        real = [err for err in e.args[0] if os.path.exists(err[0])]
        if real:
            raise shutil.Error(real) from e
        logger.info("[Snapshot] %s file(s) changed while being copied and were left out", len(e.args[0]))


def _new_folder(root: str, name: str) -> str:
    """A folder of its own for this snapshot: a second one within the same second (a restore tried
    again at once) gets -2, -3, … instead of copying into the first one's files (EEXIST)."""
    os.makedirs(root, mode=0o700, exist_ok=True)
    for n in range(1, 1000):
        dest = os.path.join(root, name if n == 1 else f"{name}-{n}")
        try:
            os.mkdir(dest, 0o700)
            return dest
        except FileExistsError:
            continue
    raise OSError(errno.EEXIST, f"No free name for the snapshot {name}")


def take_snapshot(
    data_dir: str,
    label: str = "",
    extra: dict[str, Any] | None = None,
    protect: str | None = None,
    root: str | None = None,
    keep: int = KEEP,
) -> str:
    """Copies the data folder's settings and databases into a new snapshot under `root`
    (pre-update snapshots by default) and keeps the newest `keep`."""
    root = root or snapshot_root(data_dir)
    safe_label = "".join(c if c.isalnum() or c in ".-_" else "_" for c in label)[:40]
    dest = _new_folder(root, time.strftime("%Y%m%d-%H%M%S") + (f"-{safe_label}" if safe_label else ""))
    copied = -1
    try:
        copied = _fill(dest, root, data_dir, label, extra)
    finally:
        if copied < 0:
            shutil.rmtree(dest, ignore_errors=True)  # never a half-made copy that looks like a way back
    _prune(root, protect, keep, dest)
    logger.info("[Snapshot] Saved %s item(s) to %s", copied, dest)
    return dest


def _fill(dest: str, root: str, data_dir: str, label: str, extra: dict[str, Any] | None) -> int:
    os.chmod(root, 0o700)

    files: list[str] = []
    _LEFT_OUT.clear()
    for name in sorted(os.listdir(data_dir)):
        src = os.path.join(data_dir, name)
        if os.path.islink(src) or not os.path.isfile(src) or not _wanted_file(name):
            continue
        if _unreadable(src):
            _LEFT_OUT.append(src)
            continue
        dst = os.path.join(dest, name)
        if name.endswith(".db"):
            _copy_db(src, dst)
        else:
            try:
                shutil.copy2(src, dst)
            except FileNotFoundError:
                continue  # replaced by an atomic save between listing and copying
        files.append(name)
    for name in INCLUDE_DIRS:
        src = os.path.join(data_dir, name)
        if os.path.isdir(src) and not os.path.islink(src):
            _copytree_settled(src, os.path.join(dest, name))
            files.append(name + "/")

    left_out = sorted(os.path.relpath(f, data_dir) for f in _LEFT_OUT)
    if left_out:
        # a restore leaves these in place, so nothing is lost by not copying them
        logger.info("[Snapshot] Left out %s file(s) that aren't Kiboto's: %s", len(left_out), ", ".join(left_out))
    manifest = {"created_at": time.time(), "label": label, "files": files, "left_out": left_out, **(extra or {})}
    # A local name is only a display label. Both the time zone and the
    # real-time clock can go backwards during setup. Both scheduled and
    # pre-update copies can be used to restore settings, so order them together.
    roots = {snapshot_root(data_dir), os.path.join(data_dir, DAILY_SUBDIR)}
    if root not in roots:
        roots = {root}
    manifest["sequence"] = 1 + max((n for directory in roots for n in copy_order(directory).values()), default=0)
    atomic_write_json(os.path.join(dest, MANIFEST), manifest, indent=2)
    return len(files)


def _prune(root: str, protect: str | None, keep_count: int, latest: str) -> None:
    keep = {os.path.basename(os.path.normpath(protect))} if protect else set()
    copies = _copies(root)
    stable = next((s for s in copies if s.get("stable")), None)
    if stable:
        keep.add(stable["id"])  # always one way back to the last Stable build (OPS-5)
    ordinary = [snap for snap in copies if snap["id"] not in keep]
    if keep_count > 0:
        for old in ordinary[keep_count:]:
            if old["path"] != latest:
                shutil.rmtree(old["path"], ignore_errors=True)


_NOTED_TEXT = (
    *("label", "kind", "to", "from_release", "from_version", "from_build", "to_build"),
    *("from_image", "from_tag", "to_image"),
)


def _noted(meta: dict[str, Any]) -> dict[str, Any]:
    """What a copy's note may say: the fields take_snapshot and its callers write, each of its own
    kind. The note lies in the web user's folder and root reads it, so anything else in it is dropped."""
    out: dict[str, Any] = {k: meta[k] for k in _NOTED_TEXT if isinstance(meta.get(k), str)}
    sequence = meta.get("sequence")
    if isinstance(sequence, int) and not isinstance(sequence, bool) and 0 < sequence < 2**63:
        out["sequence"] = sequence
    made = meta.get("created_at")
    if isinstance(made, (int, float)) and not isinstance(made, bool) and 0 <= made < 1e12:
        out["created_at"] = made
    if isinstance(meta.get("stable"), bool):
        out["stable"] = meta["stable"]
    for key in ("files", "left_out"):
        if isinstance(meta.get(key), list):
            out[key] = [n for n in meta[key] if isinstance(n, str)]
    return out


def list_snapshots(data_dir: str) -> list[dict[str, Any]]:
    """The copies, newest first: `id` and `path` are the folder's own, the rest is what its note says."""
    return _copies(snapshot_root(data_dir))


def copy_order(root: str) -> dict[str, int]:
    """The creation sequence shared by pre-update and daily copies."""
    return {s["path"]: s.get("sequence", 0) for s in _copies(root)}


def _copies(root: str) -> list[dict[str, Any]]:
    """Order complete copies. Leave unfinished folders out of retention entirely."""
    if not os.path.isdir(root):
        return []
    out = []
    for d in sorted(os.listdir(root), reverse=True):
        path = os.path.join(root, d)
        if os.path.islink(path):
            continue
        raw = read_small_file(os.path.join(path, MANIFEST), 1 << 20)  # root reads this too (the host door)
        try:
            meta = json.loads(raw) if raw is not None else None
        except (ValueError, RecursionError):
            continue
        if not isinstance(meta, dict):
            continue
        out.append({**_noted(meta), "id": d, "path": path})
    # Preserve the legacy order for copies made before sequence numbers.
    out.sort(key=lambda item: item.get("sequence", 0), reverse=True)
    return out


def _not_ours(path: str) -> bool:
    return os.path.lexists(path) and not os.path.islink(path) and _unreadable(path)


def _clear_but_roots(folder: str, keep: set[str]) -> None:
    """Empties a folder a snapshot puts back, but for what isn't Kiboto's (Samba's private folder,
    root's): it was left out of the snapshot, and the web user could not remove it anyway; and but
    for the files that stay as they are today (`keep`)."""
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if path in keep or _not_ours(path):
            continue
        if os.path.isdir(path) and not os.path.islink(path):
            _clear_but_roots(path, keep)
            if not os.listdir(path):
                os.rmdir(path)
        else:
            os.remove(path)


def _roots_at(src_top: str, dst_top: str, keep: set[str]) -> Any:
    """copytree's ignore: nothing is copied onto, or out of, what isn't Kiboto's (an older snapshot
    taken as root holds Samba's private folder, which stays root's), nor onto a file in `keep`."""

    def stays(path: str) -> bool:
        return os.path.normpath(path) in keep or _not_ours(path)

    def ignore(src_dir: str, names: list[str]) -> list[str]:
        dst_dir = os.path.join(dst_top, os.path.relpath(src_dir, src_top))
        return [n for n in names if _not_ours(os.path.join(src_dir, n)) or stays(os.path.join(dst_dir, n))]

    return ignore


def _put_file(src: str, dst: str) -> None:
    """`src` (a file beside `dst`, or one to copy there first) takes the place of `dst` in one step."""
    for suffix in ("-wal", "-shm"):
        if os.path.exists(dst + suffix):
            os.remove(dst + suffix)
    os.replace(src, dst)


def _sign_ins_first(snapshot_dir: str, data_dir: str) -> bool:
    """The accounts database with today's sign-ins in it goes in before anything else (a power cut
    after it finds them there, and one before it finds today's untouched). False: it could not be
    made, SIGN_INS_SAID says why, and that day's goes in with the rest."""
    from backend.services import signin_carry

    made, why = signin_carry.make(snapshot_dir, data_dir)
    if not made:
        SIGN_INS_SAID.append(why)
        return False
    _put_file(made, os.path.join(data_dir, signin_carry.USERS_DB))
    return True


def restore_snapshot(snapshot_dir: str, data_dir: str) -> list[str]:
    """Copies a snapshot back over data_dir. Run only while Kiboto is stopped. Today's sign-ins stay
    (signin_carry; SIGN_INS_SAID says why when they could not), and so does what is true of today's disks
    (records_carry), but for a snapshot of a moment ago that undoes going back ("revert"): that one is
    today's data as it was, put back whole."""
    from backend.services import records_carry, signin_carry

    SIGN_INS_SAID.clear()
    with open(os.path.join(snapshot_dir, MANIFEST), encoding="utf-8") as f:
        manifest = json.load(f)
    files = manifest.get("files") or []
    for item in files:
        # the list is a file in the data folder: a name that leaves the folder is never followed
        name = item.rstrip("/") if isinstance(item, str) else ""
        # Snapshots list top-level entries only. Live light machine disks must never be
        # cleared or replaced when Kiboto's settings return to an earlier version.
        if name in ("", ".", "..", "lxc") or "/" in name:
            raise ValueError(f"the snapshot lists {item!r}, which is not a file of the data folder")
    earlier = manifest.get("kind") != "revert"
    machines = records_carry.machines(snapshot_dir, data_dir) if earlier and records_carry.VMS in files else None
    accounts_in = earlier and signin_carry.USERS_DB in files and _sign_ins_first(snapshot_dir, data_dir)
    kept: set[str] = set()
    shared: dict[str, Any] = {}
    if earlier:
        records_carry.back_on_the_lists(snapshot_dir, data_dir)
        shared = {
            os.path.join(data_dir, k): v for k, v in records_carry.shared(snapshot_dir, data_dir, manifest).items()
        }
        kept = signin_carry.kept_files(data_dir) | records_carry.kept_files(data_dir) | set(shared)
    restored = []
    for item in files:
        # Link grants and counters belong to the current installation. Absence
        # counts too. Even an old snapshot or undo must not recreate the registry.
        if item.rstrip("/") == "shared_links.json":
            continue
        if item == signin_carry.USERS_DB and accounts_in:
            restored.append(item)
            continue
        src = os.path.join(snapshot_dir, item.rstrip("/"))
        dst = os.path.join(data_dir, item.rstrip("/"))
        if item.endswith("/"):
            if os.path.islink(dst):
                os.remove(dst)
            elif os.path.isdir(dst):
                _clear_but_roots(dst, kept)
            shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True, ignore=_roots_at(src, dst, kept))
        elif dst not in kept:
            tmp = dst + ".restore-tmp"
            shutil.copy2(src, tmp)
            if item == records_carry.VMS and machines is not None:
                atomic_write_json(tmp, machines)
            _put_file(tmp, dst)
        restored.append(item)
    for path, rows in shared.items():
        atomic_write_json(path, rows, indent=2)
    logger.warning("[Snapshot] Restored %s item(s) from %s", len(restored), snapshot_dir)
    return restored


def main(argv: list[str]) -> int:
    """`take <data folder> <label> <extra as JSON> [<snapshot to keep>]` prints the snapshot's folder;
    `restore <snapshot> <data folder>` puts one back (and prints why today's sign-ins could not be kept,
    where they could not). For the updater, which runs this as the data
    folder's owner. The snapshot to keep is one a revert is about to put back: pruning must not take it."""
    import sys

    try:
        if argv[1:2] == ["take"] and len(argv) in (5, 6):
            protect = argv[5] if len(argv) == 6 else None
            print(take_snapshot(argv[2], label=argv[3], extra=json.loads(argv[4]), protect=protect))
            return 0
        if argv[1:2] == ["restore"] and len(argv) == 4:
            restore_snapshot(argv[2], argv[3])
            for why in SIGN_INS_SAID:
                print(SIGN_INS_MARK + why)
            return 0
    except failures() as e:
        print(str(e), file=sys.stderr)
        return 1
    print(
        "usage: data_snapshot take <data folder> <label> <extra as JSON> [<snapshot to keep>]"
        " | restore <snapshot> <data folder>",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    import sys

    raise SystemExit(main(sys.argv))
