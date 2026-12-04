"""Copying a failing drive onto a spare while it still reads (ADR 0018): the part that runs where the
pool's own tools run (the host door where it runs; drive_replace does the copy itself).

A spare is an empty whole drive at least as large as the failing one (drive_replace.free_drives),
or a ZFS pool's own hot spare. The copy is the pool's own replacement with the failing drive still
attached: `zpool replace`, `btrfs replace start -r` (the failing drive is read only where no other
copy exists), `mdadm --replace --with`. The pool keeps every copy while it runs.

Everything is checked again here, just before the start, whatever the page showed: the pool keeps
a second copy, nothing else runs on it (scrub, balance, rebuild),
an mdadm array is complete, the failing drive still reads, and the spare is empty: probed on the
drive itself, so one that got a partition table or a file system since is refused. Drives are
named by serial number, so a /dev name that moved to another drive after a restart is never used.

A btrfs pool on LUKS drives is copied by spare_copy_luks: the spare is encrypted with the pool's key
(the one the machine keeps for it) and opened beside the failing drive, and the pool's record is
switched to it once the copy is verified.

Deciding only reads (plan): no balance is started and no drive is probed.

`run` is the adapter's command runner: (code, stdout, stderr)."""

import os
import re
from typing import Any

from backend.hardware.pal import drive_replace
from backend.hardware.pal.drive_replace import ReplaceError, Run

READABLE = {"ONLINE", "DEGRADED"}  # a ZFS drive with errors that still answers reads
WHY = {  # refusal key -> English sentence (the page words them as srv.spare_<key>)
    "no_copy": "This pool keeps no second copy, so its drives are not copied to a spare.",
    "one_drive": "This pool is on one drive, so it is not copied to a spare.",
    "no_status": "Kiboto cannot read this pool's drives right now.",
    "needs_key": "Kiboto keeps no key for this encrypted pool, so it cannot encrypt the spare. Turn on automatic unlock for the pool first.",
    "busy_key": "A new recovery key for this pool waits to be confirmed. Confirm or cancel it first.",
    "busy_rebuild": "A drive of this pool is being rebuilt or copied already.",
    "busy_scrub": "This pool is being checked (scrub). Copy the drive once the check has finished.",
    "busy_balance": "This pool is being rebalanced. Copy the drive once that has finished.",
    "incomplete": "This array is missing a drive: it is rebuilt with Replace a drive, not copied.",
    "no_member": "That drive is not one of this pool's drives.",
    "gone": "The failing drive no longer reads in the pool: replace it with Replace a drive.",
    "no_spare": "That spare is not an empty drive at least as large as the failing one.",
    "same": "The spare and the failing drive are the same drive.",
    "not_empty": "Something was written on the spare since it was offered, so nothing is copied onto it.",
    "read_only": "Allow changes to this pool first.",
    "locked": "Unlock this pool first.",
}


def refuse(key: str) -> ReplaceError:
    return ReplaceError(key, WHY.get(key, WHY["no_status"]))


# --- what runs on the pool now --------------------------------------------------------------------
def _zfs_busy(pool: Any, run: Run) -> str:
    code, out, _ = run(["zpool", "status", drive_replace.zfs_name(pool)])
    said = out.lower() if code == 0 else ""
    if "resilver in progress" in said:
        return "busy_rebuild"
    return "busy_scrub" if "scrub in progress" in said else ""


def _btrfs_busy(mount: str, run: Run) -> str:
    code, out, _ = run(["btrfs", "replace", "status", "-1", mount])
    if code == 0 and drive_replace.btrfs_progress(out)["running"]:
        return "busy_rebuild"
    code, out, _ = run(["btrfs", "scrub", "status", mount])
    said = out.lower()
    if code == 0 and "running" in said and "no scrub" not in said and "not running" not in said:
        return "busy_scrub"
    code, out, _ = run(["btrfs", "balance", "status", mount])
    said = out.lower()  # a paused balance holds the pool's one exclusive operation too
    if code == 0 and ("is running" in said or "balance running" in said or "paused" in said):
        return "busy_balance"
    return ""


def _md_busy(md: str, run: Run) -> str:
    code, out, _ = run(["mdadm", "--detail", md])
    if code != 0:
        return ""
    if re.search(r"Check Status\s*:", out) or re.search(r"State\s*:.*\bchecking\b", out):
        return "busy_scrub"
    return "busy_rebuild" if drive_replace.md_detail(out)["progress"]["running"] else ""


def busy(pool: Any, fs: str, run: Run) -> str:
    """What runs on this pool now: busy_rebuild, busy_scrub, busy_balance, or "". Read from the
    pools' own status: no drive is read."""
    if fs == "zfs":
        return _zfs_busy(pool, run)
    if fs == "btrfs":
        return _btrfs_busy(str(getattr(pool, "mountpoint", "") or ""), run)
    if fs == "md":
        return _md_busy(drive_replace.md_device(pool), run)
    return ""


# --- the plan: the pool's drives, the spares, what runs -------------------------------------------
def hot_spares(pool: Any, run: Run) -> list[dict[str, Any]]:
    """A ZFS pool's own hot spares that wait (AVAIL), each with its drive's serial and size."""
    code, out, _ = run(["zpool", "status", "-P", drive_replace.zfs_name(pool)])
    if code != 0:
        return []
    info = drive_replace.drive_info(run)
    found = []
    for leaf in drive_replace.zfs_leaves(out)[0]:
        if leaf["section"] != "spares" or leaf["state"] != "AVAIL":
            continue
        disk = info.get(os.path.realpath(drive_replace.whole(leaf["name"]))) or {}
        found.append(
            {
                "kind": "hot_spare",
                "id": leaf["name"],
                "dev": os.path.basename(os.path.realpath(drive_replace.whole(leaf["name"]))),
                "path": leaf["name"],
                "serial": disk.get("serial", ""),
                "model": disk.get("model", ""),
                "size_bytes": int(disk.get("size_bytes") or 0),
                "rotational": True,
            }
        )
    return found


def complete(members: list[dict[str, Any]]) -> bool:
    """Every drive of the pool is there and in step (none missing, failed or being filled)."""
    return all(m.get("state") in READABLE for m in members)


def plan(pool: Any, run: Run) -> dict[str, Any]:
    """The replace plan (drive_replace.plan, only read) with what the copy to a spare needs
    besides: the spares (empty drives, then the pool's hot spares), what runs on the pool now, and
    whether all its drives are there."""
    from backend.hardware.pal import spare_copy_luks

    p = drive_replace.plan(pool, run, tidy=False)
    spares = [{**d, "kind": "free", "id": d.get("path", "")} for d in p.get("drives") or []]
    if p.get("fs") == "zfs" and p.get("can"):
        spares += hot_spares(pool, run)
    luks_why = spare_copy_luks.refusal(pool) if p.get("luks") and p.get("can") else ""
    return {
        "pool": p["pool"],
        "fs": p["fs"],
        "luks": bool(p.get("luks")),
        "can": bool(p["can"]) and not luks_why,
        "why": luks_why or p.get("why", ""),
        "members": p.get("members") or [],
        "spares": spares,
        "progress": p.get("progress") or {"running": False, "percent": None},
        "busy": busy(pool, p["fs"], run) if p.get("can") else "",
        "complete": complete(p.get("members") or []),
    }


# --- the checks and the start ---------------------------------------------------------------------
def blank(path: str, run: Run) -> bool:
    """Whether nothing is written on the drive: blkid probes the drive itself (a partition table, a
    file system, a pool's or an array's label); a probe that fails is not blank."""
    code, out, _ = run(["blkid", "-p", "-o", "export", path])
    return code == 2 and not (out or "").strip()


def chosen(p: dict[str, Any], failing: str, spare: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The failing drive's member and the spare, both by serial number, once every rule allows the
    copy; else raises the refusal."""
    if not p["can"]:
        raise refuse(p["why"] or "no_copy")
    if p["busy"] or p["progress"].get("running"):
        raise refuse(p["busy"] or "busy_rebuild")
    if not failing or not spare:
        raise refuse("no_member" if not failing else "no_spare")
    if failing.upper() == spare.upper():
        raise refuse("same")
    member = next((m for m in p["members"] if m.get("serial") and m["serial"].upper() == failing.upper()), None)
    if member is None:
        raise refuse("no_member")
    if member["state"] not in (READABLE if p["fs"] == "zfs" else {"ONLINE"}):
        raise refuse("gone")
    if p["fs"] == "md" and not complete(p["members"]):
        raise refuse("incomplete")  # --replace on a degraded array is a plain rebuild
    drive = next((d for d in p["spares"] if d.get("serial") and d["serial"].upper() == spare.upper()), None)
    if drive is None or int(drive.get("size_bytes") or 0) < int(member.get("size_bytes") or 0):
        raise refuse("no_spare")
    return member, drive


def start(pool: Any, failing: str, spare: str, run: Run) -> dict[str, Any]:
    """Starts copying the failing drive (serial `failing`) onto the spare (serial `spare`)."""
    if getattr(pool, "read_only", False):
        raise refuse("read_only")
    if getattr(pool, "locked", False):
        raise refuse("locked")
    p = plan(pool, run)
    member, drive = chosen(p, failing, spare)
    if drive["kind"] == "hot_spare":  # ZFS's own spare activation
        code, out, err = run(["zpool", "replace", drive_replace.zfs_name(pool), member["id"], drive["id"]])
        if code != 0:
            lines = (err or out or "").strip().splitlines()
            raise ReplaceError("failed", lines[-1][:300] if lines else "ZFS refused the hot spare.")
        done = {"started": True, "pool": pool.id, "old": member["label"], "new": drive["id"]}
    else:
        if not blank(drive["path"], run):
            raise refuse("not_empty")
        if p["luks"]:  # encrypted with the pool's key and opened beside the failing drive
            from backend.hardware.pal import spare_copy_luks

            done = spare_copy_luks.start(pool, member, drive, run, refuse)
        else:
            done = drive_replace.start(pool, member["id"], drive["path"], run, read_others=True)
    return {**done, "kind": drive["kind"], "failing": member["serial"], "spare": drive["serial"]}


def finish(pool: Any, failing: str, spare: str, run: Run) -> dict[str, Any]:
    """After the copy ended: whether the spare is a working drive of the pool now and the failing
    one is out. An mdadm array leaves the copied drive as faulty: it is taken out of the array here
    (`mdadm --remove`), the one with the failing drive's serial and no slot, nothing else. An
    encrypted pool's record is switched to the spare, or the copy rolled back (spare_copy_luks)."""
    p = drive_replace.plan(pool, run, tidy=False)
    if p.get("luks"):
        from backend.hardware.pal import spare_copy_luks

        settled = spare_copy_luks.finish(pool, p, failing, spare, run)
        if settled is not None:
            return settled
    if p["progress"].get("running"):
        return {"ended": False, "joined": False, "old_out": False}
    by_serial = {str(m.get("serial") or "").upper(): m for m in p.get("members") or [] if m.get("serial")}
    joined = (by_serial.get(spare.upper()) or {}).get("state") in READABLE
    old = by_serial.get(failing.upper())
    if p["fs"] == "md":
        old = _md_remove_copied(pool, failing, run)
    return {"ended": True, "joined": joined, "old_out": old is None}


def _md_remove_copied(pool: Any, failing: str, run: Run) -> dict[str, Any] | None:
    """The failing drive's faulty, slot-less entry is removed; returns it if it is still a member."""
    md = drive_replace.md_device(pool)
    code, out, _ = run(["mdadm", "--detail", md])
    if code != 0:
        return {"state": "unknown"}
    info = drive_replace.drive_info(run)
    for m in drive_replace.md_detail(out)["members"]:
        serial = str((info.get(os.path.realpath(m["path"])) or {}).get("serial") or "") if m["path"] else ""
        if serial.upper() != failing.upper():
            continue
        if m["state"] == "FAULTY" and m["slot"] == "-":
            code, _, _ = run(["mdadm", "--manage", md, "--remove", m["path"]])
            return None if code == 0 else m
        return m
    return None
