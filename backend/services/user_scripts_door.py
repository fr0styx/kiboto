"""Administrator scripts on Kiboto OS, run through the host door (ADR 0006).

On Kiboto OS the web process runs as the unprivileged user `kiboto` with NoNewPrivileges=yes and
primary group `kiboto`. Running a script directly from the web process therefore leaves share files
owned by `kiboto:kiboto` (mode 644, read-only over SMB/NFS) and cannot create mount namespaces for
folder-limited scripts.

Here the host door runs each script as a transient systemd service (`kiboto-script-<id>`) under
its own user `kiboto-script` where the install made one (fresh installs since 2.1.2; else `kiboto`),
with `Group=users`, `UMask=0002` and `NoNewPrivileges=yes`, so files written in shared folders are
writable by people over SMB/NFS, the script never runs as root, and it can't read Kiboto's own data
folder (the web user's). For a folder-limited script, systemd enforces `ProtectSystem=strict`, `PrivateTmp=yes`,
`PrivateDevices=yes`, `ReadWritePaths=<folder>`, and `InaccessiblePaths` over Kiboto's data folder,
the host door's run folder, and Docker sockets. Output is streamed over `--pipe` and truncated in
memory to the rolling tail limit so a noisy script never fills a drive."""

from __future__ import annotations

import collections
import json
import os
import pwd
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
from collections.abc import Callable
from typing import Any

from backend import door, runtime
from backend.config import logger

SCRIPT_WORK_DIR = "/var/lib/kiboto-door/scripts"
SHARE_GROUP = "users"
UNIT_PREFIX = "kiboto-script-"
SYSTEMD_NAMESPACE_EXIT = 226  # systemd EXIT_NAMESPACE: mount namespace setup failed
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
_SAFE_ENV_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def use_door() -> bool:
    """Whether user scripts should be run through the host door here."""
    return runtime.without_root() and door.available()


def limit_supported() -> bool:
    """Whether systemd-run is available so the host door can isolate folder-limited scripts."""
    return bool(shutil.which("systemd-run"))


def unit(script_id: str) -> str:
    if not _ID.fullmatch(script_id or ""):
        raise ValueError("Not a valid script id.")
    return f"{UNIT_PREFIX}{script_id}"


def _systemd_quote(path: str) -> str:
    """Quotes a path for systemd whitespace-separated path properties (ReadWritePaths/InaccessiblePaths)."""
    if "\n" in path or "\r" in path or "\x00" in path:
        raise ValueError("A script path cannot contain control characters.")
    escaped = path.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


systemd_quote = _systemd_quote  # shared with offsite_reader's restore unit


def read_state_no_link(path: str, owner_uid: int, max_bytes: int) -> dict[str, Any]:
    """Reads Kiboto's scripts JSON file without following symlinks and verifying ownership."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != owner_uid or st.st_size > max_bytes:
            raise ValueError("The scripts file is not Kiboto's own regular file.")
        raw = os.read(fd, max_bytes + 1)
    finally:
        os.close(fd)
    if len(raw) > max_bytes:
        raise ValueError("The scripts file is too large.")
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise ValueError("The scripts file could not be read.") from e
    if not isinstance(parsed, dict):
        raise ValueError("The scripts file is not a valid object.")
    return parsed


def unit_command(
    script: dict[str, Any],
    script_path: str,
    user: str,
    data_dir: str,
    door_sock: str = door.SOCK,
) -> list[str]:
    """Builds the systemd-run command for a user script on Kiboto OS."""
    sid = str(script["id"])
    timeout_secs = int(script["timeout_min"]) * 60
    folder = str(script.get("limit_folder") or "")
    name = " ".join(str(script.get("name") or "").replace("\x00", "").split())
    cmd = [
        "systemd-run",
        "--wait",
        "--pipe",
        "--quiet",
        "--collect",
        "--unit",
        unit(sid),
        "--description",
        "Kiboto: user script",
        "-p",
        f"User={user}",
        "-p",
        f"Group={SHARE_GROUP}",
        "-p",
        f"SupplementaryGroups={user}",
        "-p",
        "UMask=0002",
        "-p",
        "NoNewPrivileges=yes",
        "-p",
        "ProtectKernelModules=yes",
        "-p",
        "ProtectKernelTunables=yes",
        "-p",
        "ProtectControlGroups=yes",
        "-p",
        "RestrictSUIDSGID=yes",
        "-p",
        "LockPersonality=yes",
        "-p",
        "ProtectProc=invisible",
        "-p",
        "ProcSubset=pid",
        "-p",
        "PrivatePIDs=yes",
        "-p",
        f"RuntimeMaxSec={timeout_secs + 60}",
    ]
    real_data = os.path.realpath(data_dir)
    door_dir = os.path.dirname(door_sock) or "/run/kiboto-door"
    # Always isolate Kiboto's data folder, host-door socket dir, and Docker sockets —
    # even unscoped admin scripts must not inherit kiboto's privileged door/secret access.
    cmd += [
        "-p",
        f"InaccessiblePaths={_systemd_quote(real_data)}",
        "-p",
        f"InaccessiblePaths=-{_systemd_quote(door_dir)}",
        "-p",
        "InaccessiblePaths=-/var/run/docker.sock",
        "-p",
        "InaccessiblePaths=-/run/docker.sock",
    ]
    if folder:
        cmd += [
            "-p",
            "ProtectSystem=strict",
            "-p",
            "PrivateTmp=yes",
            "-p",
            "PrivateDevices=yes",
            "-p",
            f"ReadWritePaths={_systemd_quote(folder)}",
        ]
    cmd += [
        "--working-directory",
        folder or "/",
        f"--setenv=PATH={_SAFE_ENV_PATH}",
        "--setenv=HOME=/tmp",
        "--setenv=LANG=C.UTF-8",
        f"--setenv=KIBOTO_SCRIPT={name}",
    ]
    own = [script_path] if str(script["body"]).startswith("#!") else [shutil.which("bash") or "/bin/sh", script_path]
    return [*cmd, *own]


def _prepare_script_file(script_id: str, body: str, group_gid: int) -> tuple[str, str]:
    """Creates a per-run root:kiboto 0750 directory and writes the script with O_NOFOLLOW."""
    os.makedirs(SCRIPT_WORK_DIR, mode=0o750, exist_ok=True)
    is_root = hasattr(os, "geteuid") and os.geteuid() == 0
    if is_root:
        os.chown(SCRIPT_WORK_DIR, 0, group_gid)
        os.chmod(SCRIPT_WORK_DIR, 0o750)
    work = tempfile.mkdtemp(prefix=f"{script_id}-", dir=SCRIPT_WORK_DIR)
    os.chmod(work, 0o750)
    if is_root:
        os.chown(work, 0, group_gid)
    path = os.path.join(work, "script")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o750)
    try:
        if is_root:
            os.fchown(fd, 0, group_gid)
        os.fchmod(fd, 0o750)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            fd = -1
            f.write(body)
    finally:
        if fd >= 0:
            os.close(fd)
    return work, path


def stop_here(script_id: str, run: Callable[..., tuple[int, str]] | None = None) -> bool:
    """Host door operation: stops the script's transient systemd unit and its whole cgroup."""
    if run is None:
        from backend.services.host_basics import run
    return run(["systemctl", "stop", unit(script_id)], timeout=60)[0] == 0


def run_with(
    script: dict[str, Any],
    *,
    data_dir: str,
    output_kept: int,
    collect: Callable[[Any, collections.deque[bytes], list[int]], None],
    limit_failed_code: int,
    popen: Callable[..., Any] | None = None,
    run: Callable[..., tuple[int, str]] | None = None,
) -> dict[str, Any]:
    """Host door operation: executes one validated script via systemd-run and returns the run result."""
    from backend.services.web_user import SCRIPT_USER, USER

    sid = str(script["id"])
    unit(sid)  # validate id before touching filesystem
    run_user = USER
    try:
        who = pwd.getpwnam(SCRIPT_USER)
        run_user = SCRIPT_USER
    except KeyError:
        who = pwd.getpwnam(USER)
    work, script_path = _prepare_script_file(sid, str(script["body"]), who.pw_gid)
    tail: collections.deque[bytes] = collections.deque()
    seen = [0]
    code: int | None = None
    timed_out = False
    try:
        cmd = unit_command(script, script_path, run_user, data_dir)
        if popen is not None:
            proc = popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        else:
            proc = subprocess.Popen(  # noqa: S603  administrator's own script, run inside transient systemd unit as kiboto:users
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        reader = threading.Thread(target=collect, args=(proc.stdout, tail, seen), daemon=True)
        reader.start()
        try:
            code = proc.wait(timeout=int(script["timeout_min"]) * 60)
        except subprocess.TimeoutExpired:
            timed_out = True
            stop_here(sid, run=run)
            try:
                code = proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                code = proc.wait()
            if code == 0:
                code = -signal.SIGTERM
        reader.join(timeout=10)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    limit_failed = bool(script.get("limit_folder")) and code == SYSTEMD_NAMESPACE_EXIT
    if limit_failed:
        code = limit_failed_code
    output = b"".join(tail)[-output_kept:].decode("utf-8", "replace")
    return {
        "exit_code": code,
        "timed_out": timed_out,
        "limit_failed": limit_failed,
        "output": output,
        "output_bytes": seen[0],
    }


class DoorRun:
    """Handle kept in user_scripts._RUNNING so stop() stops the transient systemd unit via the door."""

    def __init__(self, script_id: str):
        self.script_id = script_id

    def stop(self) -> None:
        try:
            door.call("scripts.stop", script_id=self.script_id, timeout=60)
        except (door.DoorError, OSError):
            logger.warning("[Scripts] the script %s could not be stopped via the door", self.script_id, exc_info=True)
