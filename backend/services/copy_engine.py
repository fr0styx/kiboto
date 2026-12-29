import asyncio
import contextlib
import datetime
import errno
import glob
import hashlib
import os
import re
import shutil
import subprocess
import threading
import time

import aiofiles

from backend.config import ALLOWED_BROWSE_ROOTS, HOST_DEV, HOST_PROC, HOST_SYS, POOL_PATH, logger
from backend.db import log_copy_event
from backend.fsutil import new_folders, no_link_below, prune_protected, resolve_within
from backend.hardware.led import send_led_packet
from backend.hardware.media_slots import EJECTED_SLOTS as _EJECTED_SLOTS
from backend.hardware.media_slots import is_card_reader, probe_media_slot_capacity, read_media_slots  # noqa: F401
from backend.ignored_errors import ignored
from backend.proc import run_bounded
from backend.services.notifications import send_notification
from backend.state import Z_STATE, add_event, event_text

_PREV_MEDIA_SLOTS = {"sd": {"size": 0, "dev": None}, "tf": {"size": 0, "dev": None}}
_AUTO_INGEST_LOCK = threading.Lock()


def reset_media_slot_state() -> None:
    """Reset edge-detection tracking for media slots (useful for testing)."""
    global _PREV_MEDIA_SLOTS, _EJECTED_SLOTS
    _PREV_MEDIA_SLOTS = {"sd": {"size": 0, "dev": None}, "tf": {"size": 0, "dev": None}}
    _EJECTED_SLOTS.clear()


def check_media_slot_transitions(slots: dict) -> list[dict]:
    """
    Detects edge transitions (insertion / removal) for SD and TF media slots.
    Dispatches notifications, logs events, and triggers auto-ingest if enabled.
    """
    global _PREV_MEDIA_SLOTS, _EJECTED_SLOTS
    transitions = []

    for slot in ("sd", "tf"):
        prev = _PREV_MEDIA_SLOTS.get(slot, {"size": 0, "dev": None})
        curr = slots.get(slot, {"size": 0, "dev": None})
        prev_sz = prev.get("size", 0)
        curr_sz = curr.get("size", 0)
        curr_dev = curr.get("dev")
        slot_label = "SD Card" if slot == "sd" else "TF Card (MicroSD)"

        # Physical removal transition: card was present, now size is 0
        if curr_sz == 0:
            if slot in _EJECTED_SLOTS:
                logger.info("[MEDIA] Ejected %s was physically removed from slot.", slot_label)
                _EJECTED_SLOTS.discard(slot)

            if prev_sz > 0:
                logger.info("[MEDIA] %s removed", slot_label)
                transitions.append({"event": "removed", "slot": slot})
                add_event(
                    "info",
                    f"{slot_label} Removed",
                    f"{slot_label} was unmounted and removed from slot.",
                    event_text("card_removed", slot=slot_label),
                )
                if (getattr(Z_STATE, "pending_ingest", None) or {}).get("slot") == slot:
                    logger.info("[AUTO-INGEST] Clearing pending ingest for removed card %s", slot)
                    Z_STATE.pending_ingest = None
                    Z_STATE.ui_wake.set()

            _PREV_MEDIA_SLOTS[slot] = {"size": 0, "dev": None}

        # Insertion transition: 0 -> >0
        elif prev_sz == 0 and curr_sz > 0:
            _PREV_MEDIA_SLOTS[slot] = {"size": curr_sz, "dev": curr_dev}

            if slot in _EJECTED_SLOTS:
                logger.info(
                    "[MEDIA] %s present on /dev/%s, but slot is marked ejected - ignoring insertion.",
                    slot_label,
                    curr_dev,
                )
                continue

            mb = curr_sz // (1024 * 1024)
            logger.info("[MEDIA] %s inserted on /dev/%s (%s MB)", slot_label, curr_dev, mb)
            transitions.append({"event": "inserted", "slot": slot, "dev": curr_dev, "size": curr_sz})
            add_event(
                "info",
                f"{slot_label} Inserted",
                f"Detected media on /dev/{curr_dev} ({mb} MB). Ready for import.",
                event_text("card_inserted", slot=slot_label, dev=curr_dev, mb=mb),
            )
            send_notification(
                {
                    "type": "media",
                    "title": f"{slot_label} Detected",
                    "record": False,
                    "message": f"{mb} MB card detected on /dev/{curr_dev}. Ready for import.",
                    "level": "info",
                    "text": event_text("card_inserted", slot=slot_label, dev=curr_dev, mb=mb),
                }
            )
            _maybe_trigger_auto_ingest(slot, dev=curr_dev, size=curr_sz)

        else:
            # Steady state: card remains inserted (curr_sz > 0 and prev_sz > 0)
            _PREV_MEDIA_SLOTS[slot] = {"size": curr_sz, "dev": curr_dev}
            if slot in _EJECTED_SLOTS:
                if (getattr(Z_STATE, "pending_ingest", None) or {}).get("slot") == slot:
                    logger.info(f"[AUTO-INGEST] Clearing pending ingest for ejected card in {slot}")
                    Z_STATE.pending_ingest = None
                    Z_STATE.ui_wake.set()

    return transitions


def _maybe_trigger_auto_ingest(slot: str, dev: str | None = None, size: int | None = None):
    from backend.config import BUTTON_CFG_FILE, SETTINGS
    from backend.fsutil import read_json

    if slot in _EJECTED_SLOTS:
        logger.info(f"[AUTO-INGEST] Card slot {slot} is in ejected state, skipping auto-ingest")
        return

    cfg = read_json(BUTTON_CFG_FILE, {})
    # auto_ingest must be explicitly enabled by user in settings ("Automatic Slot Ingest").
    # The physical copy button toggle ("enabled") must NEVER trigger auto-ingest upon card insertion!
    auto_enabled = cfg.get("auto_ingest", False) or SETTINGS.auto_ingest_enabled

    if not auto_enabled:
        if (getattr(Z_STATE, "pending_ingest", None) or {}).get("slot") == slot:
            Z_STATE.pending_ingest = None
            Z_STATE.ui_wake.set()
        logger.debug("[AUTO-INGEST] Automatic slot ingest disabled in settings, skipping for %s", slot)
        return

    with _AUTO_INGEST_LOCK:
        if getattr(Z_STATE, "copy_active", False):
            logger.info(f"[AUTO-INGEST] Copy operation already active, skipping auto-trigger for {slot}")
            return

        configured_src = cfg.get("source", "auto")
        if configured_src not in ("auto", slot):
            logger.info(f"[AUTO-INGEST] Card slot {slot} does not match configured source {configured_src}, skipping")
            return

        job_cfg = {
            "source": slot,
            "dest": copy_dest(cfg.get("dest")),
            "use_exif": cfg.get("use_exif", True),
            "verify_checksum": cfg.get("verify_checksum", True),
            "on_collision": cfg.get("on_collision", "skip"),
        }

        # Check if user confirmation prompt is required before starting copy (default: True)
        require_confirm = cfg.get("require_confirmation", True)
        if require_confirm:
            slot_info = _PREV_MEDIA_SLOTS.get(slot, {})
            slot_label = "SD Card" if slot == "sd" else "TF Card (MicroSD)"
            dev_name = dev or slot_info.get("dev") or slot
            card_size = size if size is not None else slot_info.get("size", 0)
            logger.info("[AUTO-INGEST] %s detected - offering media ingest confirmation prompt", slot_label)
            Z_STATE.pending_ingest = {
                "slot": slot,
                "dest": job_cfg["dest"],
                "use_exif": job_cfg["use_exif"],
                "size": card_size,
                "dev": dev_name,
                "ts": time.time(),
            }
            Z_STATE.ui_wake.set()
            add_event(
                "info",
                "Media Ingest Offered",
                f"{slot_label} detected on /dev/{dev_name}. Awaiting user confirmation to start import.",
                event_text("card_offered", slot=slot_label, dev=dev_name),
            )
            return

        # Direct auto-ingest without confirmation prompt (if user opted out in settings)
        Z_STATE.copy_active = True
        Z_STATE.copy_status = "copying"
        Z_STATE.ui_wake.set()
        add_event(
            "info",
            "Auto-Ingest Started",
            f"Automatically importing media from {slot.upper()} card...",
            event_text("card_auto_import", slot=slot.upper()),
        )
        send_notification(
            {
                "type": "media",
                "title": "Auto-Ingest Started",
                "message": f"Automatically importing photos from {slot.upper()} card to {job_cfg['dest']}",
                "record": False,
                "text": event_text("card_auto_import", slot=slot.upper()),
                "level": "info",
            }
        )
        threading.Thread(target=lambda c: asyncio.run(_do_copy(c)), args=(job_cfg,), daemon=True).start()


CARD_SLOTS = ("sd", "tf")
CARD_READER_USB = "05e3:0764"  # the front card reader


def rescan_reader_here(usb_reset: bool = True) -> bool:
    """Resets the front card reader and rescans the SCSI devices (root's work: the door's operation
    "cards.rescan" on Kiboto OS)."""
    if usb_reset:
        try:
            if not os.path.exists("/dev/bus/usb") and os.path.exists("/host/dev/bus/usb"):
                os.makedirs("/dev/bus", exist_ok=True)
                with contextlib.suppress(OSError):
                    os.symlink("/host/dev/bus/usb", "/dev/bus/usb")
            subprocess.run(["usbreset", CARD_READER_USB], capture_output=True, timeout=3.0)
            time.sleep(0.8)
        except (OSError, subprocess.SubprocessError) as e:
            logger.debug("usbreset error: %s", e)
    for scsi_dev in glob.glob(os.path.join(HOST_SYS, "class/scsi_device/*/device/rescan")):
        with contextlib.suppress(OSError), open(scsi_dev, "w") as f:
            f.write("1\n")
    return True


def unmount_slot_here(slot: str) -> bool:
    """Flushes and unmounts a card slot's temporary mounts (root's work: the door's operation
    "cards.eject"). Only the two slot names are taken, never a path."""
    if slot not in CARD_SLOTS:
        raise ValueError("slot must be sd or tf")
    from backend import door
    from backend.hardware import usb_mount

    found = glob.glob(f"/mnt/disks/{slot}*") + glob.glob(f"/media/{slot}*")
    if door.inside():  # the door unmounts only what it mounted itself (OS9-DOOR-29)
        found = [p for p in found if p in usb_mount.opened()]
    for mount_check in found:
        try:
            subprocess.run(["sync", "-f", mount_check], timeout=5.0)
            subprocess.run(["umount", "--", mount_check], timeout=3.0)
        except (OSError, subprocess.SubprocessError):
            ignored("backend.services.copy_engine.unmount_slot_here")
    return True


def rescan_media_slots(force_usb_reset: bool = True):
    """
    Force-rescan all media slots:
    1. Clears any ejected slot suppression so all cards present will be freshly recognized.
    2. If force_usb_reset is True, resets the card reader USB device if desynchronized.
    3. Rescans SCSI devices.
    4. Re-reads slots and triggers auto-ingest if a card is present.
    """
    global _EJECTED_SLOTS
    _EJECTED_SLOTS.clear()

    from backend import door

    door.via("cards.rescan", rescan_reader_here, usb_reset=bool(force_usb_reset))
    time.sleep(0.5)
    slots = read_media_slots()
    # Reset previous slots state so any present card is seen as a fresh insertion
    _PREV_MEDIA_SLOTS.clear()
    check_media_slot_transitions(slots)
    return slots


def eject_media_slot(slot: str = "sd"):
    """
    Safely eject the specified media slot:
    1. Flushes the card's own filesystem (never a global sync: one stuck disk elsewhere left a
       global sync waiting for ever, and a process stuck in the kernel can't be timed out).
    2. Unmounts any active temporary mounts.
    3. Marks the slot as ejected so it won't prompt for auto-ingest again while remaining in slot.
    4. Clears pending_ingest.
    """
    global _EJECTED_SLOTS, _PREV_MEDIA_SLOTS
    from backend import door

    door.via("cards.eject", unmount_slot_here, slot=slot)
    _EJECTED_SLOTS.add(slot)

    if (getattr(Z_STATE, "pending_ingest", None) or {}).get("slot") == slot:
        Z_STATE.pending_ingest = None
        Z_STATE.ui_wake.set()

    # Retain current probed size in _PREV_MEDIA_SLOTS so subsequent poll cycles
    # don't falsely perceive a 0 -> >0 insertion edge transition while the card stays in.
    curr_slots = read_media_slots()
    curr_info = curr_slots.get(slot, {})
    curr_sz = curr_info.get("size", 0)
    curr_dev = curr_info.get("dev")
    _PREV_MEDIA_SLOTS[slot] = {"size": curr_sz, "dev": curr_dev}

    slot_label = "SD Card" if slot == "sd" else "TF Card (MicroSD)"
    add_event(
        "info",
        f"{slot_label} Ejected",
        f"{slot_label} was safely unmounted and ejected. You can now physically remove it.",
        event_text("card_ejected", slot=slot_label),
    )
    return {"status": "ok", "message": f"{slot_label} safely ejected"}


def _note_copy_done(done_cnt: int, verify_checksum: bool) -> None:
    """The finished copy in the activity log."""
    verified_note = " (SHA-256 verified)" if verify_checksum else ""
    add_event(
        "success",
        "Copy Completed",
        f"Successfully copied {done_cnt} files{verified_note}.",
        event_text("copy_verified" if verify_checksum else "copy_done", n=done_cnt),
    )


def _get_exif_date(filepath):
    try:
        supported_exts = (
            ".jpg",
            ".jpeg",
            ".tiff",
            ".tif",
            ".cr2",
            ".cr3",
            ".nef",
            ".arw",
            ".dng",
            ".heic",
            ".heif",
            ".jxl",
            ".rw2",
            ".orf",
            ".raf",
        )
        if filepath.lower().endswith(supported_exts):
            import exifread  # only when a copy sorts photos by date

            with open(filepath, "rb") as f:
                tags = exifread.process_file(f, stop_tag="DateTimeOriginal", details=False, strict=False)
                date_str = str(tags.get("EXIF DateTimeOriginal") or tags.get("Image DateTime") or "")
                if date_str:
                    parts = date_str.split(" ")
                    if len(parts) > 0:
                        date_part = parts[0]
                        if re.match(r"^\d{4}:\d{2}:\d{2}$", date_part):
                            y, m, d = date_part.split(":")
                            return f"{y}/{m}/{d}"
    except Exception as e:
        logger.debug(f"Silenced exception: {e}")

    try:
        mtime = os.path.getmtime(filepath)
        dt = datetime.datetime.fromtimestamp(mtime)
        return dt.strftime("%Y/%m/%d")
    except Exception:
        return None


def resolve_copy_destination(dst):
    """Canonical destination directory if it exists inside an allowed root, else None."""
    real = resolve_within(str(dst or "").strip(), ALLOWED_BROWSE_ROOTS)
    if real is None or not os.path.isdir(real):
        return None
    return real


# What a camera, a computer or the card itself leaves next to the photos and videos (a GoPro's
# .url, .db, .log and .bk files; macOS and Windows folders): the copy is for photos and videos.
_NOT_MEDIA = {".url", ".db", ".log", ".bk", ".ini", ".dat", ".bin", ".sys", ".tmp", ".lnk"}
_NOT_MEDIA_DIRS = {"system volume information", "$recycle.bin", "found.000", "lost+found"}


def _housekeeping(name: str) -> bool:
    return name.startswith(".") or os.path.splitext(name)[1].lower() in _NOT_MEDIA


def _housekeeping_dir(name: str) -> bool:
    return name.startswith(".") or name.lower() in _NOT_MEDIA_DIRS


def copy_dest(dest) -> str:
    """The copy button's folder: the saved one, or the pool. Unraid's /mnt/user was the default
    everywhere, and on another host it does not exist, so the setting could not be saved past it."""
    dest = str(dest or "").strip()
    if not dest or (dest.rstrip("/") == "/mnt/user" and not os.path.isdir("/mnt/user")):
        return default_dest()
    if dest.rstrip("/") == POOL_PATH.rstrip("/"):
        return default_dest()  # the pool itself, as saved by default: only where Kiboto may write it
    return dest


def default_dest() -> str:
    """Where photos go when no folder was chosen: the storage folder, where Kiboto may write in it
    (a container, Unraid). On Kiboto OS that folder is root's, and every import from a card or a USB
    disk failed with "Permission denied"; there they go to the shared folder every install starts
    with, else to the first shared folder Kiboto may write."""
    if os.access(POOL_PATH, os.W_OK | os.X_OK):
        return POOL_PATH
    from backend.hardware.pal.system_disk import DEFAULT_SHARE
    from backend.hardware.pal_storage import get_storage_platform

    try:
        shares = list(get_storage_platform().list_shares())
    except (OSError, RuntimeError, ValueError):
        return POOL_PATH
    shares.sort(key=lambda sh: sh.name != DEFAULT_SHARE)
    for share in shares:
        path = str(getattr(share, "mountpoint", "") or "")
        if path and os.path.isdir(path) and os.access(path, os.W_OK | os.X_OK):
            return path
    return POOL_PATH


def _card_partition(dev: str) -> str:
    """The partition with the photos: the largest one (a Mac formats a card with a 200 MB EFI
    partition first and the photos on the second); the card itself when it has no partitions."""
    best, best_size = dev, -1
    for part in glob.glob(os.path.join(HOST_SYS, f"block/{dev}/{dev}*")):
        if not os.path.exists(os.path.join(part, "partition")):
            continue
        try:
            with open(os.path.join(part, "size")) as f:
                size = int(f.read().strip())
        except (OSError, ValueError):
            continue
        if size > best_size:
            best, best_size = os.path.basename(part), size
    return best


def build_copy_plan(src_path, dst_path, use_exif, date_func=None):
    """Map every regular file under `src_path` to its destination.

    With `use_exif`, files land in ``<dst>/YYYY/MM/DD/<name>`` (EXIF capture
    date, falling back to mtime); otherwise the source tree is mirrored.
    Returns ``(entries, collisions)`` where each entry is
    ``(src_file, dst_file, size, is_collision)`` and `collisions` lists the
    destination-relative paths that already exist.
    """
    date_func = date_func or _get_exif_date
    entries, collisions = [], []
    planned: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(src_path):
        prune_protected(dirpath, dirnames)
        dirnames[:] = [d for d in dirnames if not _housekeeping_dir(d)]
        dirnames.sort()  # the same card gives the same names on every import
        for name in sorted(filenames):
            if _housekeeping(name):
                continue
            src_file = os.path.join(dirpath, name)
            if os.path.islink(src_file):
                continue  # never follow symlinks off the card
            date_subpath = date_func(src_file) if use_exif else None
            if date_subpath:
                rel_path = os.path.join(date_subpath, os.path.basename(name))
            else:
                rel_path = os.path.relpath(src_file, src_path)
            dst_file = os.path.normpath(os.path.join(dst_path, rel_path))
            if not dst_file.startswith(dst_path):
                continue
            if dst_file in planned:
                # Two files of this import land on one name (two cameras, two DCIM folders on
                # the same day): the later one becomes "name (2).ext" rather than replacing it.
                base, ext = os.path.splitext(dst_file)
                n = 2
                while f"{base} ({n}){ext}" in planned:
                    n += 1
                dst_file = f"{base} ({n}){ext}"
                rel_path = os.path.relpath(dst_file, dst_path)
            planned.add(dst_file)
            is_collision = os.path.exists(dst_file)
            if is_collision:
                collisions.append(rel_path)
            try:
                size = os.path.getsize(src_file)
            except OSError:
                size = 0
            entries.append((src_file, dst_file, size, is_collision))
    return entries, collisions


def select_files_to_copy(entries, skip_existing):
    """Apply the collision policy. Returns ``([(src, dst), ...], total_bytes)``."""
    files, total = [], 0
    for src_file, dst_file, size, is_collision in entries:
        if is_collision and skip_existing:
            continue
        files.append((src_file, dst_file))
        total += size
    return files, total


PART_SUFFIX = ".kiboto-part"
CHUNK = 4 * 1024 * 1024


def _keep_replaced(path: str) -> str:
    """A file an import overwrites goes to its share's Recycle Bin first (REL-14), or, with no bin
    there, is renamed beside it ("name (before import <time>).ext"): an overwrite never deletes
    the only copy of a photo. Returns where it went."""
    from backend.services import recycle_bin

    try:
        if recycle_bin.move_to_bin(path, original=path, rename_only=True):
            return "bin"
    except OSError:
        logger.debug("[Kiboto] the replaced file could not go to the Recycle Bin", exc_info=True)
    stem, ext = os.path.splitext(path)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in range(100):
        aside = f"{stem} (before import {stamp}{f' {n}' if n else ''}){ext}"
        if not os.path.lexists(aside):
            os.rename(path, aside)
            return aside
    raise OSError(errno.EEXIST, "No free name to keep the file the import replaces", path)


async def copy_one_file(src_f: str, dst_f: str, verify_checksum: bool = True) -> bool:
    """Copies one file through "<dst>.kiboto-part" next to it, verifies it, then moves it into
    place. A file being overwritten stays untouched until the new copy is complete, so a pulled
    card, a read error, a checksum mismatch or a cancel never leaves you with neither copy.
    Returns False when the copy was cancelled."""
    tmp = dst_f + PART_SUFFIX
    if os.path.islink(tmp) or os.path.islink(dst_f):
        raise OSError(errno.ELOOP, "The copy destination is a link; Kiboto does not follow it", dst_f)
    hasher_src = hashlib.sha256()
    try:
        async with aiofiles.open(src_f, "rb") as fsrc, aiofiles.open(tmp, "wb") as fdst:
            while True:
                if Z_STATE.copy_abort_flag:
                    return False
                while getattr(Z_STATE, "copy_paused", False):
                    if Z_STATE.copy_status != "paused":
                        Z_STATE.copy_status = "paused"
                        Z_STATE.ui_wake.set()
                    await asyncio.sleep(0.5)
                if Z_STATE.copy_status != "copying" and not Z_STATE.copy_abort_flag:
                    Z_STATE.copy_status = "copying"
                    Z_STATE.ui_wake.set()
                buf = await fsrc.read(CHUNK)
                if not buf:
                    break
                if verify_checksum:
                    hasher_src.update(buf)
                await fdst.write(buf)
                Z_STATE.copy.add("copied", len(buf))
            await fdst.flush()
            with contextlib.suppress(AttributeError, OSError):
                getattr(os, "fdatasync", os.fsync)(fdst.fileno())  # fdatasync is Linux-only
            with contextlib.suppress(AttributeError, OSError):
                if hasattr(os, "posix_fadvise") and hasattr(os, "POSIX_FADV_DONTNEED"):
                    os.posix_fadvise(fdst.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)

        # read the copy back from the disk, not from the cache
        if verify_checksum:
            hasher_dst = hashlib.sha256()
            async with aiofiles.open(tmp, "rb") as fcheck:
                with contextlib.suppress(AttributeError, OSError):
                    if hasattr(os, "posix_fadvise") and hasattr(os, "POSIX_FADV_DONTNEED"):
                        os.posix_fadvise(fcheck.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
                while True:
                    cbuf = await fcheck.read(CHUNK)
                    if not cbuf:
                        break
                    hasher_dst.update(cbuf)
            if hasher_src.hexdigest() != hasher_dst.hexdigest():
                raise OSError(f"Checksum mismatch for {os.path.basename(src_f)}")

        shutil.copystat(src_f, tmp)
        if os.path.lexists(dst_f):
            _keep_replaced(dst_f)
        os.replace(tmp, dst_f)
        return True
    finally:
        if os.path.lexists(tmp) and not os.path.islink(tmp):
            os.remove(tmp)


def usb_source(path: str) -> str:
    """The folder to copy from a USB disk: its camera folder (DCIM) when it has one."""
    from backend.services.protection_status import USB_ROOT

    real = os.path.realpath(path)
    if not real.startswith(USB_ROOT.rstrip("/") + "/") or not os.path.isdir(real):
        raise Exception(f"{path} is not a USB disk under {USB_ROOT}.")
    dcim = os.path.join(real, "DCIM")
    return dcim if os.path.isdir(dcim) else real


def _slot_source(src_mode: str) -> tuple[str, bool]:
    """The card in the SD or TF slot, mounted read-only when nothing mounted it yet."""
    tmp_mount = False
    mounted_path = None
    target_lun = "1" if src_mode == "sd" else "0"
    found_dev = None
    for p in glob.glob(os.path.join(HOST_SYS, "block/sd*")):
        with contextlib.suppress(OSError, ValueError):
            target = os.readlink(p)
            if "usb" in target:
                if target.split("/")[-3].endswith(f":{target_lun}"):
                    dev = os.path.basename(p)
                    size = int(open(os.path.join(HOST_SYS, f"block/{dev}/size")).read().strip())  # noqa: SIM115
                    if size > 0:
                        found_dev = dev
                        break

    if not found_dev:
        raise Exception(f"No media detected in {src_mode.upper()} slot.")

    part_dev = _card_partition(found_dev)
    if not os.path.exists(os.path.join(HOST_DEV, part_dev)):
        part_dev = found_dev

    with contextlib.suppress(OSError, IndexError):
        with open(os.path.join(HOST_PROC, "mounts")) as f:
            for line in f:
                if f"/{part_dev}" in line or f"/{found_dev}" in line:
                    mounted_path = line.split()[1]
                    break

    if not mounted_path:
        mounted_path = mount_card(os.path.join(HOST_DEV, part_dev))
        tmp_mount = True

    return mounted_path, tmp_mount


CARD_MOUNT = "/tmp/sd_copy_mount"  # where a card is opened read-only for a copy
DOOR_CARD_MOUNT = "/run/kiboto-door/card"  # the same, by the host door: a folder only root makes


def _through_door() -> bool:
    from backend import door

    return os.geteuid() != 0 and door.available()


def mount_card(device: str) -> str:
    """The card or stick at `device`, opened read-only at CARD_MOUNT; through the host door when
    Kiboto is not root (ADR 0006)."""
    if _through_door():
        from backend import door

        try:
            return str(door.call("copy.mount", device=device, offset=local_offset_minutes()))
        except door.DoorError as e:
            raise Exception(f"Failed to mount {os.path.basename(device)}: {e}") from None
    return _mount_card_here(device, local_offset_minutes())


def local_offset_minutes() -> int:
    """Minutes this server's time zone is ahead of UTC, now (the app keeps the NAS's zone in TZ)."""
    return int(time.localtime().tm_gmtoff // 60)


def _fat_kind(device: str) -> str:
    """'vfat' or 'exfat' from the card's boot sector; "" for anything else or when unreadable."""
    try:
        with open(device, "rb") as f:
            boot = f.read(512)
    except OSError:
        return ""
    if boot[3:11] == b"EXFAT   ":
        return "exfat"
    if boot[82:87] == b"FAT32" or boot[54:59] in (b"FAT12", b"FAT16"):
        return "vfat"
    return ""


def _mount_card_here(device: str, offset: int = 0, where: str = "") -> str:
    where = where or CARD_MOUNT
    os.makedirs(where, mode=0o755, exist_ok=True)
    opts = "noatime,nodiratime,nosuid,nodev,noexec"
    # A camera writes FAT and exFAT file times in its local time without a zone, and Linux reads
    # them as UTC: a video shot at 17:13 in Sydney landed in the next day's folder. time_offset
    # tells the driver the zone (exFAT entries that carry their own offset keep it).
    if offset and _fat_kind(device):
        opts += f",time_offset={max(-720, min(840, int(offset)))}"
    cmd = ["mount", "-r", "-o", opts, "--", device, where]
    if run_bounded(cmd, timeout=60, capture_output=True).returncode != 0:
        raise Exception(f"Failed to mount {os.path.basename(device)}")
    return where


def unmount_card() -> None:
    if _through_door():
        from backend import door

        try:
            door.call("copy.unmount")
        except (OSError, door.DoorError) as e:
            logger.warning("[Copy] the card stays open: %s", e)
        return
    run_bounded(["umount", CARD_MOUNT], timeout=60)


def card_in_door(device: str, offset: int = 0) -> str:
    """The door's side (copy.mount): only a removable or USB drive that is mounted nowhere and is no
    part of a pool mounted now (as the kernel says, never the pool list), read-only, in the door's
    own folder (never a fixed name in /tmp, where anyone may put something first)."""
    import json
    import stat

    real = os.path.realpath(device)
    try:
        is_block = real.startswith("/dev/") and stat.S_ISBLK(os.stat(real).st_mode)
    except OSError:
        is_block = False
    if not is_block:
        raise ValueError("that is not a drive")
    r = run_bounded(
        ["lsblk", "-J", "-s", "-o", "NAME,PATH,UUID,RM,HOTPLUG,TRAN,MOUNTPOINTS", real],
        timeout=15,
        capture_output=True,
        text=True,
    )
    try:
        nodes = json.loads(r.stdout or "{}").get("blockdevices") or []
    except ValueError:
        nodes = []

    def walk(ns: list) -> list:
        return [x for n in ns for x in [n, *walk(n.get("children") or [])]]

    every = walk(nodes)
    removable = any(
        n.get("rm") in (True, "1") or n.get("hotplug") in (True, "1") or n.get("tran") == "usb" for n in every
    )
    mounted = any(m for m in (nodes[0].get("mountpoints") or []) if m) if nodes else True
    if not removable or mounted:
        raise ValueError("only a card or stick that is not open anywhere")
    from backend.hardware import usb_mount
    from backend.hardware.pal import pool_live

    if pool_live.in_live_pool(every, usb_mount.run):
        raise ValueError("that drive is part of a pool")
    return _mount_card_here(real, offset, where=DOOR_CARD_MOUNT)


def uncard_in_door() -> bool:
    if os.path.ismount(DOOR_CARD_MOUNT):
        run_bounded(["umount", DOOR_CARD_MOUNT], timeout=60)
    return True


_DONE_ALERT = "copy_finished"  # one alert per kind, however often it happens
_FAILED_ALERT = "copy_failed"


def _tell_copy_done(done_cnt: int, verify_checksum: bool) -> None:
    send_notification(
        title="Kiboto: Media Ingest Complete",
        message=f"Successfully copied {done_cnt} files to array storage.",
        level="normal",
        event_type="copy",
        dedup_key=_DONE_ALERT,
        record=False,  # _note_copy_done wrote the entry
        text=event_text("copy_verified" if verify_checksum else "copy_done", n=done_cnt),
    )


def _tell_copy_failed(e: BaseException) -> None:
    send_notification(
        title="Kiboto Alert: Media Ingest Failed",
        message=f"Media copy operation failed: {e}",
        level="warning",
        event_type="copy",
        dedup_key=_FAILED_ALERT,
        record=False,  # the entry is written just before
        entry={"level": "error", "details": event_text("copy_failed", error=str(e))},
        text=event_text("copy_failed", error=str(e)),
    )


async def _do_copy(cfg):
    src_mode = cfg.get("source", "sd").strip()
    dst = copy_dest(cfg.get("dest")).strip()
    use_exif = cfg.get("use_exif", True)
    verify_checksum = cfg.get("verify_checksum", True)

    copy_start_ts = time.time()
    err_msg = ""
    Z_STATE.copy.start(
        **{
            "total": 0,
            "copied": 0,
            "start": copy_start_ts,
            "file": "Initializing...",
            "files_total": 0,
            "files_done": 0,
        }
    )
    tmp_mount = False
    mounted_path = None
    try:
        usb = cfg.get("source_path")
        if usb:
            # a USB disk mounted under /mnt/disks (FEAT-07): read where it is, never remounted
            mounted_path = usb_source(usb)
        else:
            mounted_path, tmp_mount = _slot_source(src_mode)
        src_path = mounted_path.rstrip("/") + "/"
        real_dst = resolve_copy_destination(dst)
        if real_dst is None:
            raise Exception(f"Destination {dst} is missing or outside the allowed folders.")
        dst_path = real_dst.rstrip("/") + "/"

        Z_STATE.copy.update(file="Scanning media and EXIF metadata...")
        Z_STATE.ui_wake.set()

        all_files, collisions = await asyncio.to_thread(build_copy_plan, src_path, dst_path, use_exif)

        if collisions:
            collision_rule = cfg.get("on_collision", "skip")
            if collision_rule in ["skip", "overwrite"]:
                Z_STATE.copy_overwrite_choice = collision_rule
            else:
                Z_STATE.copy_status = "awaiting_confirmation"
                Z_STATE.copy.update(file=f"{len(collisions)} files already exist in destination.")
                add_event(
                    "warning",
                    "Copy Collision",
                    f"{len(collisions)} files already exist. Waiting for confirmation.",
                    event_text("copy_collision", n=len(collisions)),
                )
                Z_STATE.ui_wake.set()

                Z_STATE.copy_confirm_event.clear()
                await asyncio.to_thread(Z_STATE.copy_confirm_event.wait, 300.0)

                if not Z_STATE.copy_confirm_event.is_set():
                    raise Exception("Aborted: Timed out waiting for overwrite confirmation.")

                if Z_STATE.copy_overwrite_choice == "cancel":
                    raise Exception("Aborted by user.")

        skip_existing = bool(collisions) and Z_STATE.copy_overwrite_choice == "skip"
        files_to_copy, total_size = select_files_to_copy(all_files, skip_existing)

        Z_STATE.copy.update(total=total_size)
        Z_STATE.copy.update(files_total=len(files_to_copy))
        Z_STATE.copy.update(files_done=0)
        Z_STATE.copy_abort_flag = False
        Z_STATE.copy.update(start=time.time())
        Z_STATE.copy_status = "copying"
        Z_STATE.ui_wake.set()

        from backend import owned

        handed: set[str] = set()  # dated folders already handed over
        for src_f, dst_f in files_to_copy:
            if Z_STATE.copy_abort_flag:
                break
            if not no_link_below(real_dst, dst_f):
                raise OSError(errno.ELOOP, "A destination folder is a link; Kiboto does not follow it", dst_f)
            new_folders(os.path.dirname(dst_f))
            Z_STATE.copy.update(file=os.path.basename(src_f))
            try:
                if not await copy_one_file(src_f, dst_f, verify_checksum):
                    break  # aborted
            except Exception as e:
                logger.info(f"[Kiboto] Error copying {src_f}: {e}")
                raise
            # the folder's people can change and delete it over the network too: on Kiboto OS a copy
            # was Kiboto's own user's, and the shared folder's people could only read it
            await asyncio.to_thread(owned.below, real_dst, dst_f, handed)
            Z_STATE.copy.add("files_done", 1)

        if Z_STATE.copy_abort_flag:
            Z_STATE.copy_status = "aborted"
            Z_STATE.copy.update(file="Aborted.")
            err_msg = "User aborted the copy operation."
            add_event("warning", "Copy Aborted", err_msg, event_text("copy_aborted"))
            raise Exception("Aborted by user.")
        else:
            Z_STATE.copy_status = "success"
            done_cnt = Z_STATE.copy.snapshot().get("files_done", 0)
            _note_copy_done(done_cnt, verify_checksum)
            _tell_copy_done(done_cnt, verify_checksum)
            Z_STATE.copy.update(file="Finished successfully.")

    except Exception as e:
        err_msg = str(e)
        logger.info(f"[Kiboto] Copy failed: {e}")
        Z_STATE.copy_status = "error"
        Z_STATE.copy.update(file=f"Error: {e}")
        add_event("error", "Copy Failed", str(e), event_text("copy_failed", error=str(e)))
        _tell_copy_failed(e)
        with contextlib.suppress(OSError, ValueError):
            send_led_packet(5, 255, 0, 0, 0, 0, 0, speed=10)
    finally:
        if tmp_mount and mounted_path:
            unmount_card()
        # Record into copy history
        try:
            log_copy_event(
                ts=int(copy_start_ts),
                source=src_mode,
                dest=dst,
                files_count=Z_STATE.copy.snapshot().get("files_done", 0),
                total_bytes=Z_STATE.copy.snapshot().get("copied", 0),
                status=Z_STATE.copy_status,
                checksum_verified=bool(verify_checksum and Z_STATE.copy_status == "success"),
                duration_sec=time.time() - copy_start_ts,
                error=err_msg,
            )
        except Exception as log_e:
            logger.info(f"[Kiboto] Failed to log copy history: {log_e}")

        Z_STATE.pending_ingest = None
        Z_STATE.copy_active = False
        Z_STATE.ui_wake.set()
        await asyncio.sleep(8)
        if not getattr(Z_STATE, "copy_active", False):
            Z_STATE.copy_status = "idle"
            Z_STATE.ui_wake.set()
