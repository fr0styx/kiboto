"""The ShareActivity loop, and what can be recorded where (Activity, part B).

Every EVERY_SECS, while a shared folder's changes are recorded: Samba's new audit lines are read
(services/smb_audit.py) and every waiting change, WebDAV's too, is written to the file activity
log in one go (services/share_activity.py). With nothing on it only sleeps.
"""

from __future__ import annotations

import time
from typing import Any

from backend.config import logger
from backend.services import share_activity, smb_audit

EVERY_SECS = 5.0
REASONS = {
    "sftp": "Kiboto's SFTP server does not tell Kiboto who changed which file, so changes over SFTP are not "
    "recorded yet.",
    "nfs": "NFS does not say which person made a change, and the machine's NFS server keeps no list of changes, "
    "so changes over NFS are not recorded.",
}
_SIDECAR_FOR = 60.0
_sidecar: dict[str, Any] = {"at": 0.0, "id": ""}


def _share_of(name: str) -> tuple[str, bool] | None:
    from backend.services.samba_engine import get_samba_engine

    share = get_samba_engine().get_share(name)
    return (share.path, bool(share.recycle_bin)) if share else None


def _sidecar_id(now: float) -> str:
    """The Samba container's id, looked up again once a minute."""
    if now - _sidecar["at"] > _SIDECAR_FOR:
        from backend.services.samba_engine import get_samba_engine

        found = get_samba_engine().check_sidecar()
        _sidecar.update(at=now, id=str(found.get("id") or "") if found.get("detected") else "")
    return _sidecar["id"]


def read_once(now: float | None = None) -> int:
    """Reads Samba's new audit lines and queues their changes; returns how many were queued."""
    from backend.services import samba_host

    if samba_host.active():
        lines = smb_audit.new_file_lines()
    else:
        if not smb_audit.support()[0]:
            return 0
        cid = _sidecar_id(now if now is not None else time.time())
        if not cid:
            return 0
        from backend.config import docker_sock

        lines = smb_audit.new_container_lines(cid, docker_sock())
    events = smb_audit.parse(lines)
    return smb_audit.record(events, _share_of) if events else 0


def keep_reading(rounds: int | None = None, sleep: Any = time.sleep) -> None:
    """Background loop (main.py). `rounds` ends it (tests)."""
    from backend.services.supervisor import beat

    while rounds is None or rounds > 0:
        try:
            if share_activity.any_on():
                read_once()
            share_activity.flush()
        except (OSError, ValueError, RuntimeError) as e:
            logger.warning("[Activity] File changes could not be read: %s", e)
        beat()
        sleep(EVERY_SECS)
        rounds = None if rounds is None else rounds - 1


def coverage() -> dict[str, dict[str, Any]]:
    """For each protocol, whether its changes can be recorded on this machine, and why not."""
    smb_ok, smb_code = smb_audit.support()
    if smb_ok and smb_audit.problem():  # recorded here, but the file the changes go to can't be read
        smb_ok, smb_code = False, smb_audit.problem()
    return {
        "smb": {"ok": smb_ok, "code": smb_code, "reason": smb_audit.REASONS.get(smb_code, "")},
        "webdav": {"ok": True, "code": "", "reason": ""},
        "sftp": {"ok": False, "code": "sftp", "reason": REASONS["sftp"]},
        "nfs": {"ok": False, "code": "nfs", "reason": REASONS["nfs"]},
    }


def _reset_for_tests() -> None:
    _sidecar.update(at=0.0, id="")
    smb_audit._reset_for_tests()
