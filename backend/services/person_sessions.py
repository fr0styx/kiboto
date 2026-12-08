"""What a removed person still has open, closed before their private folder is handled (STORAGE-2).

Kept apart from user_spaces: the SMB and SFTP services sit above it (they reach the folders), so
user_spaces is handed let_go as a callback instead of importing them.
"""

from typing import Any

from backend.config import logger
from backend.services import file_sign_ins, smb_sessions


def _same_person(signed_in: Any, username: str) -> bool:
    """smbstatus names a session's account as "sam" or "DOMAIN\\sam"."""
    return str(signed_in or "").rsplit("\\", 1)[-1].strip().lower() == username.strip().lower()


def let_go(username: str) -> dict[str, Any]:
    """Each SMB session signed in as them is ended (smbcontrol <pid> shutdown, through the door on
    Kiboto OS), and the SFTP and WebDAV servers that are on start again, which ends every session
    they serve. Nothing here raises: what could not be closed is logged, and the folder is tried
    again either way."""
    return {"smb": end_smb(username), "restarted": file_sign_ins.again()}


def end_smb(username: str) -> int:
    """Each SMB session signed in as them is ended; returns how many. Nothing here raises."""
    ended = 0
    try:
        sessions = smb_sessions.list_sessions().get("sessions") or []
    except (OSError, RuntimeError, ValueError):
        logger.warning("[Spaces] the SMB sessions of %s could not be listed", username, exc_info=True)
        sessions = []
    for s in sessions:
        if s.get("pid") and _same_person(s.get("username"), username):
            try:
                smb_sessions.disconnect_session(int(s["pid"]))
                ended += 1
            except (OSError, RuntimeError, ValueError, LookupError):
                logger.warning("[Spaces] an SMB session of %s could not be ended", username, exc_info=True)
    return ended
