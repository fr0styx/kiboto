"""Active SMB client sessions and open file locks via `smbstatus --json` and `smbcontrol`.

On Kiboto OS (`runtime.managed_host()`), reads live sessions and disconnects individual SMB
sessions through the host door (ADR 0006). On observer hosts (e.g. Unraid) where the host OS
runs Samba outside Kiboto, returns `supported=False` without touching host processes.
"""

import contextlib
import json
import logging
import shutil
from collections.abc import Callable
from typing import Any

from backend import door, machine_key, runtime

Run = Callable[[list[str]], tuple[int, str, str]]
logger = logging.getLogger("Kiboto")

MAX_PID = 4_194_304


def _pid_from_server_id(server_id: Any) -> int:
    if not isinstance(server_id, dict):
        return 0
    try:
        pid = int(str(server_id.get("pid", "0")).strip())
    except ValueError:
        return 0
    return pid if 1 <= pid <= MAX_PID else 0


def _flag_active(section: Any) -> tuple[bool, str]:
    if not isinstance(section, dict):
        return False, ""
    degree = str(section.get("degree") or "").strip().lower()
    cipher = str(section.get("cipher") or "").strip()
    active = bool(degree and degree not in ("none", "-", "off"))
    return active, ("" if cipher in ("", "-") else cipher)


def _writes(access: Any) -> bool:
    """Whether a file is open for writing, from its access mask. True when that can't be told."""
    if not isinstance(access, dict):
        return "R" not in str(access or "").upper() or "W" in str(access).upper()
    with contextlib.suppress(KeyError, ValueError):  # no mask, or none that reads: the names say it too
        return bool(int(str(access["hex"]), 16) & 0x6)  # FILE_WRITE_DATA, FILE_APPEND_DATA
    if "WRITE_DATA" in access:
        return bool(access["WRITE_DATA"] or access.get("APPEND_DATA"))
    return _writes(str(access.get("text") or ""))


def _extract_open_files(raw_files: Any) -> tuple[list[dict[str, Any]], dict[int, list[str]]]:
    files: list[dict[str, Any]] = []
    by_pid: dict[int, list[str]] = {}
    if not isinstance(raw_files, dict):
        return files, by_pid
    for entry in raw_files.values():
        if not isinstance(entry, dict):
            continue
        filename = str(entry.get("filename") or "").strip()
        service_path = str(entry.get("service_path") or "").strip()
        opens = entry.get("opens")
        if not isinstance(opens, dict):
            continue
        for op in opens.values():
            if not isinstance(op, dict):
                continue
            pid = _pid_from_server_id(op.get("server_id"))
            am = op.get("access_mask")
            access_mode = str(am.get("text") if isinstance(am, dict) else am or "").strip()
            row = {
                "filename": filename,
                "service_path": service_path,
                "pid": pid,
                "access_mode": access_mode,
                "writes": _writes(am),
                "opened_at": str(op.get("opened_at") or "").strip(),
            }
            files.append(row)
            if pid and filename:
                bucket = by_pid.setdefault(pid, [])
                if filename not in bucket:
                    bucket.append(filename)
    return files, by_pid


def parse_smbstatus_json(raw: str) -> dict[str, Any]:
    """Parses `smbstatus --json` output into normalized SMB session & open-file lists."""
    text = (raw or "").strip()
    if not text:
        return {"version": "", "session_count": 0, "open_file_count": 0, "sessions": [], "open_files": []}
    try:
        payload = json.loads(text)
    except ValueError as e:
        raise RuntimeError("Could not parse smbstatus JSON output.") from e
    if not isinstance(payload, dict):
        raise RuntimeError("Unexpected smbstatus JSON format.")

    shares_by_session: dict[str, list[str]] = {}
    shares_by_pid: dict[int, list[str]] = {}
    tcons = payload.get("tcons")
    if isinstance(tcons, dict):
        for tc in tcons.values():
            if not isinstance(tc, dict):
                continue
            svc = str(tc.get("service") or "").strip()
            if not svc or svc.upper() == "IPC$":
                continue
            sid = str(tc.get("session_id") or "").strip()
            pid = _pid_from_server_id(tc.get("server_id"))
            if sid:
                lst = shares_by_session.setdefault(sid, [])
                if svc not in lst:
                    lst.append(svc)
            if pid:
                lst_p = shares_by_pid.setdefault(pid, [])
                if svc not in lst_p:
                    lst_p.append(svc)

    open_files, files_by_pid = _extract_open_files(payload.get("open_files"))

    sessions: list[dict[str, Any]] = []
    raw_sessions = payload.get("sessions")
    if isinstance(raw_sessions, dict):
        for sid_key, s in raw_sessions.items():
            if not isinstance(s, dict):
                continue
            sid = str(s.get("session_id") or sid_key).strip()
            pid = _pid_from_server_id(s.get("server_id"))
            enc_on, enc_cipher = _flag_active(s.get("encryption"))
            sig_on, _ = _flag_active(s.get("signing"))
            shares = sorted(set(shares_by_session.get(sid, []) + shares_by_pid.get(pid, [])))
            sfiles = sorted(files_by_pid.get(pid, []))
            sessions.append(
                {
                    "session_id": sid,
                    "pid": pid,
                    "username": str(s.get("username") or "").strip(),
                    "client_ip": str(s.get("remote_machine") or "").strip(),
                    "protocol": str(s.get("session_dialect") or "").strip(),
                    "encrypted": enc_on,
                    "encryption_cipher": enc_cipher,
                    "signed": sig_on,
                    "shares": shares,
                    "open_file_count": len(sfiles),
                    "open_files": sfiles,
                    "connected_at": str(s.get("creation_time") or "").strip(),
                }
            )
    sessions.sort(key=lambda r: (r["connected_at"], r["session_id"]), reverse=True)

    return {
        "version": str(payload.get("version") or "").strip(),
        "session_count": len(sessions),
        "open_file_count": len(open_files),
        "sessions": sessions,
        "open_files": open_files,
    }


def list_sessions_here(do: Run | None = None) -> dict[str, Any]:
    """Queries live SMB sessions using `smbstatus --json` on this host."""
    do = do or machine_key.run
    code, out, err = do(["smbstatus", "--json"])
    if code == 127:
        return {
            "supported": False,
            "version": "",
            "session_count": 0,
            "open_file_count": 0,
            "sessions": [],
            "open_files": [],
        }
    if code != 0:
        raise RuntimeError((err or out or "smbstatus failed").strip())
    parsed = parse_smbstatus_json(out)
    return {"supported": True, **parsed}


def disconnect_session_here(pid: int, do: Run | None = None) -> dict[str, Any]:
    """Disconnects an active smbd session PID after verifying it exists in `smbstatus`."""
    if isinstance(pid, bool) or not isinstance(pid, int) or not (1 <= pid <= MAX_PID):
        raise ValueError("Invalid SMB session PID.")
    do = do or machine_key.run
    current = list_sessions_here(do=do)
    if not current["supported"]:
        raise RuntimeError("Samba session control is not available on this host.")
    active_pids = {int(s["pid"]) for s in current["sessions"] if s.get("pid")}
    if pid not in active_pids:
        raise LookupError(f"Active SMB session PID {pid} not found.")

    code, out, err = do(["smbcontrol", str(pid), "shutdown"])
    if code != 0:
        raise RuntimeError((err or out or f"smbcontrol shutdown failed for PID {pid}").strip())

    updated = list_sessions_here(do=do)
    return {"status": "disconnected", "pid": pid, **updated}


def list_sessions() -> dict[str, Any]:
    """Returns active SMB sessions (via host door on Kiboto OS, local tool on Linux if installed)."""
    if runtime.managed_host():
        return door.via("samba.sessions", list_sessions_here)
    if shutil.which("smbstatus"):
        return list_sessions_here()
    return {
        "supported": False,
        "version": "",
        "session_count": 0,
        "open_file_count": 0,
        "sessions": [],
        "open_files": [],
    }


def disconnect_session(pid: int) -> dict[str, Any]:
    """Disconnects an active SMB session PID via the host door on managed hosts."""
    if isinstance(pid, bool) or not isinstance(pid, int) or not (1 <= pid <= MAX_PID):
        raise ValueError("Invalid SMB session PID.")
    return door.via("samba.disconnect_session", disconnect_session_here, pid=int(pid))


def _same_person(session_user: str, name: str) -> bool:
    """smbstatus names the account as "name" or "DOMAIN\\name"."""
    return session_user.replace("/", "\\").rsplit("\\", 1)[-1].strip().lower() == name.strip().lower()


def close_person(name: str, password_replaced: bool = False) -> int:
    """Ends every open SMB session of this person; how many ended. Turning an account off only
    refuses new sessions, so an open mapped drive or a video playing from the person's folder kept
    working after their hours ended or they were turned off (OS10-SEC-8). Where Samba's sessions
    can't be read here (the host's own Samba beside another NAS system) nothing is done.
    `password_replaced`: Kiboto just replaced their SMB password, so the computers of these sessions
    will try the old one again for a while; those tries are not counted as guesses
    (smb_signins.expect_retries)."""
    try:
        live = list_sessions()
    except (RuntimeError, OSError, ValueError):
        logger.warning("[Samba] the open sessions could not be read to close those of %s", name, exc_info=True)
        return 0
    ended = 0
    addresses: list[str] = []
    for sess in (live.get("sessions") or []) if live.get("supported") else []:
        if not sess.get("pid") or not _same_person(str(sess.get("username") or ""), name):
            continue
        addresses.append(str(sess.get("client_ip") or ""))
        try:
            disconnect_session(int(sess["pid"]))
            ended += 1
        except LookupError:
            continue  # it ended by itself in the meantime
        except (RuntimeError, OSError, ValueError):
            logger.warning("[Samba] an open session of %s could not be closed", name, exc_info=True)
    if password_replaced and addresses:
        from backend.services import smb_signins

        smb_signins.expect_retries(name, addresses)
    if ended:
        logger.info("[Samba] closed %d open session(s) of %s", ended, name)
    return ended
