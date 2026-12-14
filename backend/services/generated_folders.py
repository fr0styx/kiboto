"""Folders that programs make beside a household's files, not the household: media servers' preview
and artwork caches, other NAS systems' thumbnail and recycle folders, file system repair folders and
Kiboto's own snapshot, bin and upload folders. Kib's index never reads them and Photos never shows a
picture from inside one (Jellyfin's scrub-preview sheets beside each video are not look-alike photos).

Only names no person would give a folder are listed. A folder called "metadata", "People" or
"Thumbnails" may hold a family's photos, so a media server's metadata folder counts only by the
layout it alone makes. Nothing here touches a disk: the answer comes from the path.
"""

from __future__ import annotations

import re

# Whole names, compared without case
_NAMES = frozenset(
    name.lower()
    for name in (
        "@eaDir",  # Synology thumbnails and file details
        "#recycle",  # Synology recycle bin
        "#snapshot",  # Synology snapshots shown in a share
        "@Recycle",  # QNAP recycle bin
        "@Recently-Snapshot",  # QNAP snapshots shown in a share
        ".@__thumb",  # QNAP thumbnails
        ".thumbnails",  # freedesktop thumbnail cache
        ".actors",  # Kodi, Emby and Jellyfin actor pictures
        "lost+found",  # what a file system check found
        "$RECYCLE.BIN",  # Windows recycle bin on a USB drive
        "System Volume Information",  # Windows' own folder on a USB drive
        ".Trash",  # macOS and desktop recycle bins
        ".RecycleBin",  # Kiboto's recycle bin
        "@snapshots",  # Kiboto's btrfs snapshots: read-only copies of everything
        ".zfs",  # ZFS snapshots shown in a share
        ".snapshots",  # snapper snapshots
    )
)
# Endings: Jellyfin's scrub-preview sheets ("<video>.trickplay") and Plex's metadata bundles
_ENDINGS = (".trickplay", ".bundle")
# Beginnings: per-user desktop bins (".Trash-1000") and Kiboto's unfinished uploads and restores
_STARTS = (".trash-", ".kiboto-", ".kiboto_", ".kb-upload", ".kb-restore")
# Jellyfin's and Emby's artwork store: metadata/library/<2 hex>/<32-hex item id>
_MEDIA_ITEM = re.compile(r"/metadata/library/[0-9a-f]{2}/[0-9a-f]{32}(/|$)", re.IGNORECASE)


def generated(name: str) -> bool:
    """Whether a folder with this name is one a program made (see the module's list)."""
    low = name.lower()
    return low in _NAMES or low.endswith(_ENDINGS) or low.startswith(_STARTS)


def inside(path: str) -> bool:
    """Whether a file or folder path lies in (or is) a folder a program made."""
    folder = path.replace("\\", "/")
    return any(generated(part) for part in folder.split("/") if part) or bool(_MEDIA_ITEM.search(folder))


def file_inside(path: str) -> bool:
    """Whether a file lies in a folder a program made (its own name is not looked at: a photo
    called "holiday.bundle.jpg" is a photo)."""
    head, _sep, _name = path.replace("\\", "/").rpartition("/")
    return inside(head) if head else False
