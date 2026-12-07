"""Shares made before FM-25a that open people's private folders: named once at start, marked on the
Shares page, and fixed there by an administrator (share_homes holds the rule; this module sits above
the file server engines, which use that rule, so neither imports the other)."""

import os
from typing import Any

from backend.config import logger
from backend.errors import SaidError
from backend.services.share_homes import SMB_COVERS, covers, nfs_exposes, nfs_forces, real_path, smb_exposes, smb_forces


def exposing() -> dict[str, list[str]]:
    """Each share that opens people's private folders, and over what: {"name": ["smb", "nfs"]}."""
    from backend.services.nfs_engine import FILE_SERVER_GID, FILE_SERVER_UID, get_nfs_engine
    from backend.services.samba_engine import get_samba_engine

    found: dict[str, list[str]] = {}
    for share in get_samba_engine().list_shares():
        if smb_exposes(share):
            found.setdefault(share.name, []).append("smb")
    for rule in get_nfs_engine().list_exports():
        if nfs_exposes(rule, (FILE_SERVER_UID, FILE_SERVER_GID)):
            found.setdefault(rule.name, []).append("nfs")
    return found


def warn_at_start() -> dict[str, list[str]]:
    """One line in the log at start naming the shares that open people's private folders."""
    try:
        found = exposing()
    except (OSError, ValueError, RuntimeError) as e:
        logger.debug("[Shares] Private folder check skipped: %s", e)
        return {}
    if found:
        logger.warning(
            "[Shares] These shares open people's private folders to everyone who may use them, "
            "and are served as they are until fixed on the Shares page: %s",
            found,
        )
    return found


def fix(name: str, action: str, path: str = "") -> list[str]:
    """Fixes one share: "narrow" points it (SMB and NFS) at a folder inside its own that holds no
    private folder; "unforce" stops opening files as one account. Returns what was changed."""
    from backend.services.nfs_engine import FILE_SERVER_GID, FILE_SERVER_UID, get_nfs_engine
    from backend.services.samba_engine import get_samba_engine, validate_share_path

    samba, nfs = get_samba_engine(), get_nfs_engine()
    share, rule = samba.get_share(name), nfs.get_export(name)
    if share is None and rule is None:
        raise LookupError(name)
    if action == "narrow":
        where = real_path(next(x.path for x in (share, rule) if x is not None))
        new = validate_share_path(path)
        if not new.startswith(where.rstrip("/") + "/") or not os.path.isdir(new):
            raise SaidError("Choose a folder inside the share's own folder.", "share_homes_inside")
        if covers(new):
            raise SaidError(SMB_COVERS, "share_covers_homes")
        update: dict[str, Any] = {"path": new}
    elif action == "unforce":
        update = {}
    else:
        raise SaidError("Choose how to fix the share.", "share_homes_how")
    done: list[str] = []
    if share is not None and (action == "narrow" or smb_forces(share)):
        extra = {} if action == "narrow" else {"force_user": "", "force_group": ""}
        samba.add_or_update_share(share.model_copy(update={**update, **extra}))
        done.append("smb")
    if rule is not None and (action == "narrow" or nfs_forces(rule, (FILE_SERVER_UID, FILE_SERVER_GID))):
        extra = (
            {}
            if action == "narrow"
            else {"squash": "all_squash", "anonuid": FILE_SERVER_UID, "anongid": FILE_SERVER_GID}
        )
        nfs.add_or_update_export(rule.model_copy(update={**update, **extra}))
        done.append("nfs")
    return done
