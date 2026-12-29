"""
Kiboto - Rclone Cloud & Remote Storage Engine
Universal userspace cloud integration (S3, B2, Google Drive, OneDrive, SFTP, WebDAV) via FUSE.
"""

import configparser
import contextlib
import errno
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Optional

import backend.config as config
from backend import owned
from backend.proc import run_bounded
from backend.services.webdav_engine import ensure_fuse_device

logger = logging.getLogger("Kiboto.Rclone")

# The first character is never a dot: a remote is mounted at <remotes>/<name>, and "." or ".." would be
# the remotes folder itself (unmounting every cloud mount) or the folder above it.
VALID_REMOTE_NAME = re.compile(r"^[a-zA-Z0-9_][a-zA-Z0-9_\-\.]{0,63}$")
MASKED = "********"  # what list_remotes shows instead of a secret


def _through_door() -> bool:
    from backend import door

    return os.geteuid() != 0 and door.available()


def _in_door() -> bool:
    from backend import door

    return door.inside()


VFS_CACHE_MODES = ("off", "minimal", "writes", "full")
DIR_CACHE = "30s"  # how long a mount keeps a folder's listing
# A friend's shared folder (F6, ADR 0028: services/fed_folders_in) changes on the other box, which tells
# this one nothing: its listing is kept a few seconds only, so a changed file shows its new size soon.
FRIEND_HOST = "kiboto-friend"
FRIEND_DIR_CACHE = "5s"


def _as_unit() -> bool:
    """Whether a cloud drive's rclone runs as a unit of its own: as root on a machine systemd runs
    (Kiboto OS, where the host door mounts it). As the door's child it ended with every restart of
    the door (each update), leaving a dead mount ("Transport endpoint is not connected")."""
    return os.geteuid() == 0 and os.path.isdir("/run/systemd/system") and shutil.which("systemd-run") is not None


FUSE_CONF = "/etc/fuse.conf"


def web_user_ids() -> tuple[int, int] | None:
    """(uid, gid) of Kiboto's web user on a machine set up for Kiboto, where the host door mounts
    cloud drives; None elsewhere (in a container Kiboto is root and the drive is its own)."""
    import pwd

    from backend import runtime
    from backend.services import web_user

    if not runtime.managed_host():
        return None
    try:
        pw = pwd.getpwnam(web_user.USER)
    except KeyError:
        return None
    return pw.pw_uid, pw.pw_gid


def allow_other_users(conf: str = FUSE_CONF) -> None:
    """FUSE lets a mount made by someone other than root be read by others (the file server,
    Kiboto's apps) only with user_allow_other in fuse.conf."""
    try:
        with open(conf, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        text = ""
    if any(line.strip() == "user_allow_other" for line in text.splitlines()):
        return
    with open(conf, "a", encoding="utf-8") as f:
        f.write(("" if not text or text.endswith("\n") else "\n") + "user_allow_other\n")


_DIR_NOFOLLOW = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)


def _held_folder(path: str, ids: tuple[int, int]) -> int:
    """`path` opened (made where missing) one folder at a time without following a link (OS10-DOOR-12).
    The cache folders sit in the data folder, which the web process may write: root never makes or
    opens anything there through a link put in place of one of them. The walk starts at the data
    folder as root's settings name it, or at / for a cache folder elsewhere; a folder made on the way
    is the web user's, as when the web process makes it. The caller closes the fd."""
    norm, data = os.path.normpath(path), os.path.normpath(config.DATA_DIR)
    anchor, rel = (os.path.realpath(data), norm[len(data) + 1 :]) if norm.startswith(data + "/") else ("/", norm)
    fd = os.open(anchor, _DIR_NOFOLLOW)
    try:
        for part in [p for p in rel.split("/") if p]:
            if part == "..":
                raise PermissionError("Parent traversal is not allowed.")
            made = False
            with contextlib.suppress(FileExistsError):
                os.mkdir(part, 0o755, dir_fd=fd)
                made = True
            nxt = os.open(part, _DIR_NOFOLLOW, dir_fd=fd)  # a link fails here
            os.close(fd)
            fd = nxt
            if made:
                os.fchown(fd, *ids)
        return fd
    except OSError:
        os.close(fd)
        raise


def _web_cache(cache_dir: str, ids: tuple[int, int]) -> str:
    """<cache_dir>/web, made where missing (0700) and owned by the web user, never through a link:
    rclone opens its log there before it makes any cache folder, so without it the mount stops at
    once ("Failed to open log file"). Every folder on the way is reached through the one before it."""
    cfd = _held_folder(cache_dir, ids)
    try:
        with contextlib.suppress(FileExistsError):
            os.mkdir("web", 0o700, dir_fd=cfd)
        fd = os.open("web", _DIR_NOFOLLOW, dir_fd=cfd)  # a link fails here
    finally:
        os.close(cfd)
    try:
        st = os.fstat(fd)
        if (st.st_uid, st.st_gid) != ids:
            os.fchown(fd, *ids)
        if st.st_mode & 0o777 != 0o700:
            os.fchmod(fd, 0o700)
    finally:
        os.close(fd)
    return os.path.join(cache_dir, "web")


def as_web_user(cmd: list[str], mount_path: str, cache_dir: str, ids: tuple[int, int]) -> list[str]:
    """The mount command for the web user: the mount folder (made by root under /mnt/remotes) is
    handed to it, and rclone keeps its cache and log in a folder of the web user's own (_web_cache),
    so nothing root left in the old cache stands in its way."""
    st = os.lstat(mount_path)
    if not os.path.isdir(mount_path) or os.path.islink(mount_path):
        raise RuntimeError(f"{mount_path} is not a folder")
    if (st.st_uid, st.st_gid) != ids:
        os.lchown(mount_path, *ids)
    own = _web_cache(cache_dir, ids)
    out = list(cmd)
    for flag, value in (
        ("--cache-dir", own),
        ("--log-file", os.path.join(own, os.path.basename(_flag(cmd, "--log-file")))),
    ):
        if flag in out:
            out[out.index(flag) + 1] = value
    return out


NOT_STARTED = "The NAS couldn't start the mount"  # a failure here, before the remote was reached

# what rclone's log says when the mount failed on this machine, not at the remote
_LOCAL_FAILURE = re.compile(
    r"Failed to open log file|failed to mount FUSE fs|fusermount|/dev/fuse|mountpoint|already mounted"
    r"|cache dir|vfs cache|mkdir [^\n]*permission denied",
    re.I,
)


class MountNotStarted(RuntimeError):
    """The mount failed on this machine (rclone stopped before it reached the remote, or its log
    names a local cause): never said as the remote being out of reach."""


def mount_not_started(err: BaseException | str) -> bool:
    """Whether a mount's failure was this machine's (MountNotStarted, also when it came through the
    host door as a plain error with its message)."""
    return isinstance(err, MountNotStarted) or NOT_STARTED in str(err)


def mount_failure(err: str, log_text: str, code: int) -> RuntimeError:
    """The error for a mount that stopped: MountNotStarted when rclone wrote nothing to its log (it
    stopped before it reached the remote) or the log names a local cause; else "Mount failed"."""
    detail = (log_text or err or "").strip() or f"code {code}"
    if not log_text.strip() or _LOCAL_FAILURE.search(log_text):
        return MountNotStarted(f"{NOT_STARTED}: {detail}")
    return RuntimeError(f"Mount failed: {detail}")


def _log_tail(log_file: str) -> str:
    try:
        with open(log_file, encoding="utf-8", errors="replace") as lf:
            return "".join(lf.readlines()[-15:]).strip()
    except OSError:
        return ""


def _flag(cmd: list[str], flag: str) -> str:
    return cmd[cmd.index(flag) + 1] if flag in cmd else ""


def mount_unit(name: str, owner: str = "") -> str:
    """The mount's unit, always a service: a remote may be named like "photos.mount", which systemd
    would otherwise take for a mount unit. A person's own account (ADR 0021) has a unit of its own."""
    return f"kiboto-cloud-p-{owner}-{name}.service" if owner else f"kiboto-cloud-{name}.service"


def check_remote_name(name: str) -> str:
    if not VALID_REMOTE_NAME.fullmatch(str(name or "")):
        raise ValueError(f"Invalid remote name: '{name}'.")
    return name


SENSITIVE_KEYS = {
    "pass",
    "password",
    "token",
    "secret",
    "secret_access_key",
    "account_key",
    "api_key",
    "private_key",
    "client_secret",
    "key",
    "application_key",
    "app_key",
}


def is_sensitive_key(k: str) -> bool:
    kl = k.lower()
    # "password2" is the second password of an encrypted remote; rclone stores it reversibly (SET-03)
    if kl in SENSITIVE_KEYS or kl.rstrip("0123456789") in ("pass", "password"):
        return True
    return bool(any(kl.endswith(f"_{s}") or kl.startswith(f"{s}_") for s in ["pass", "password", "token", "secret"]))


REMOTE_TYPES = frozenset({"b2", "box", "crypt", "drive", "dropbox", "onedrive", "s3", "sftp", "smb", "webdav"})
_WRAPPED = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}:[^\n]*$")


def check_remote(remote_type: str, parameters: dict[str, Any]) -> None:
    """Only the kinds of drive Kiboto offers (CURATED_PROVIDERS), and no option that runs a program
    (sftp's ssh, any *command) or reaches this machine's own folders (crypt over a local path):
    rclone runs with the settings as written, as Kiboto's user."""
    if remote_type not in REMOTE_TYPES:
        raise ValueError(f"Kiboto does not set up drives of the kind {remote_type!r}.")
    for key, value in (parameters or {}).items():
        k = str(key).strip().lower()
        # "type" is the kind of drive itself, checked above: a setting named so would replace it
        if k in ("ssh", "type") or "command" in k or "\n" in str(value) or "\n" in k:
            raise ValueError(f"The setting {key!r} is not one Kiboto takes for a drive.")
    if remote_type == "crypt" and not _WRAPPED.match(str((parameters or {}).get("remote") or "")):
        raise ValueError("An encrypted drive wraps one of your other drives (name:folder).")


def check_away_from_here(parameters: dict[str, Any]) -> None:
    """A person's own account (not an admin's) never points rclone at this machine itself, a
    link-local address or a cloud's metadata service: rclone runs on the machine, behind the
    firewall and app sign-in that keep such a person out of those services (ssrf_guard.away_from_here)."""
    from backend.services import ssrf_guard

    if any(str(k).strip().lower() == "unix_socket" for k in (parameters or {})):
        # a socket file is this machine's own (Kiboto's relays to friends' folders, ADR 0028 F6, among them)
        raise ValueError("A cloud account of your own is reached over the network, not through a file here.")
    ssrf_guard.away_from_here(parameters)


CURATED_PROVIDERS = [
    {
        "type": "s3",
        "name": "Amazon S3 & S3 Compatible",
        "category": "Object Storage",
        "icon": "cloud-lightning",
        "description": "AWS S3, MinIO, Wasabi, Cloudflare R2, Ceph, DigitalOcean Spaces, Backblaze B2 S3 API.",
        "fields": [
            {
                "name": "provider",
                "label": "Provider Type",
                "type": "select",
                "options": ["AWS", "Minio", "Wasabi", "Cloudflare", "Ceph", "Other"],
                "default": "AWS",
                "required": True,
            },
            {"name": "access_key_id", "label": "Access Key ID", "type": "text", "required": True},
            {"name": "secret_access_key", "label": "Secret Access Key", "type": "password", "required": True},
            {"name": "region", "label": "Region", "type": "text", "default": "us-east-1", "required": False},
            {
                "name": "endpoint",
                "label": "Custom Endpoint URL",
                "type": "text",
                "placeholder": "https://s3.us-west-000.backblazeb2.com",
                "required": False,
            },
        ],
    },
    {
        "type": "b2",
        "name": "Backblaze B2 (Native)",
        "category": "Object Storage",
        "icon": "hard-drive",
        "description": "Direct native Backblaze B2 Cloud Storage API with low overhead.",
        "fields": [
            {"name": "account", "label": "Application Key ID / Account", "type": "text", "required": True},
            {"name": "key", "label": "Application Key", "type": "password", "required": True},
        ],
    },
    {
        "type": "drive",
        "name": "Google Drive",
        "category": "Cloud Drives",
        "icon": "triangle",
        "description": "Mount or sync personal and Google Workspace / Shared Team Drives.",
        "authorize_cmd": 'rclone authorize "drive"',
        "fields": [
            {
                "name": "token",
                "label": "OAuth2 Token (JSON)",
                "type": "textarea",
                "placeholder": 'Paste the JSON token block from: rclone authorize "drive"\ne.g. {"access_token":"...","token_type":"Bearer","refresh_token":"...","expiry":"..."}',
                "required": True,
                "help": 'Run `rclone authorize "drive"` on a machine with a browser, authorize Google Drive, and paste the generated JSON token block here.',
            },
            {
                "name": "scope",
                "label": "Access Scope",
                "type": "select",
                "options": ["drive", "drive.readonly", "drive.file"],
                "default": "drive",
                "required": False,
            },
            {
                "name": "root_folder_id",
                "label": "Root Folder ID or Shared Drive ID (Optional)",
                "type": "text",
                "placeholder": "Leave empty for root of My Drive",
                "required": False,
            },
            {"name": "client_id", "label": "Custom OAuth Client ID (Optional)", "type": "text", "required": False},
            {
                "name": "client_secret",
                "label": "Custom OAuth Client Secret (Optional)",
                "type": "password",
                "required": False,
            },
        ],
    },
    {
        "type": "onedrive",
        "name": "Microsoft OneDrive & SharePoint",
        "category": "Cloud Drives",
        "icon": "cloud",
        "description": "Personal OneDrive, OneDrive for Business, and SharePoint Document Libraries.",
        "authorize_cmd": 'rclone authorize "onedrive"',
        "fields": [
            {
                "name": "token",
                "label": "OAuth2 Token (JSON)",
                "type": "textarea",
                "placeholder": 'Paste the JSON token block from: rclone authorize "onedrive"\ne.g. {"access_token":"...","token_type":"Bearer","refresh_token":"...","expiry":"..."}',
                "required": True,
                "help": 'Run `rclone authorize "onedrive"` on a machine with a browser, sign in to Microsoft, and paste the generated JSON token block here.',
            },
            {
                "name": "drive_type",
                "label": "Drive Type",
                "type": "select",
                "options": ["personal", "business", "documentLibrary"],
                "default": "personal",
                "required": False,
            },
            {
                "name": "drive_id",
                "label": "Drive ID / SharePoint Library ID (Optional)",
                "type": "text",
                "placeholder": "Leave empty for default personal drive, or specify for SharePoint / Business",
                "required": False,
            },
            {"name": "client_id", "label": "Custom Azure Client ID (Optional)", "type": "text", "required": False},
            {
                "name": "client_secret",
                "label": "Custom Azure Client Secret (Optional)",
                "type": "password",
                "required": False,
            },
        ],
    },
    {
        "type": "sftp",
        "name": "SFTP / SSH Server",
        "category": "Remote Server",
        "icon": "server",
        "description": "Secure file transfer over SSH from offsite servers or backup targets.",
        "fields": [
            {"name": "host", "label": "Host / IP Address", "type": "text", "required": True},
            {"name": "user", "label": "Username", "type": "text", "required": True},
            {"name": "port", "label": "Port", "type": "number", "default": 22, "required": False},
            {"name": "pass", "label": "Password", "type": "password", "required": False},
            {"name": "key_file", "label": "Private Key Path", "type": "text", "required": False},
        ],
    },
    {
        "type": "webdav",
        "name": "Remote WebDAV Server",
        "category": "Network Share",
        "icon": "folder-network",
        "description": "Connect to external Nextcloud, ownCloud, Synology, or remote WebDAV shares.",
        "fields": [
            {
                "name": "url",
                "label": "WebDAV URL",
                "type": "text",
                "placeholder": "https://nextcloud.example.com/remote.php/webdav/",
                "required": True,
            },
            {"name": "user", "label": "Username", "type": "text", "required": False},
            {"name": "pass", "label": "Password / App Token", "type": "password", "required": False},
            {
                "name": "vendor",
                "label": "Vendor",
                "type": "select",
                "options": ["nextcloud", "owncloud", "synology", "other"],
                "default": "other",
                "required": False,
            },
        ],
    },
    {
        "type": "smb",
        "name": "Remote SMB / CIFS Share",
        "category": "Network Share",
        "icon": "share-2",
        "description": "Mount network shares from Windows machines or other NAS appliances.",
        "fields": [
            {"name": "host", "label": "Server Host / IP", "type": "text", "required": True},
            {"name": "user", "label": "Username", "type": "text", "required": False},
            {"name": "pass", "label": "Password", "type": "password", "required": False},
            {"name": "domain", "label": "Domain (Optional)", "type": "text", "required": False},
        ],
    },
    {
        "type": "dropbox",
        "name": "Dropbox",
        "category": "Cloud Drives",
        "icon": "box",
        "description": "Mount or sync personal and business Dropbox accounts.",
        "authorize_cmd": 'rclone authorize "dropbox"',
        "fields": [
            {
                "name": "token",
                "label": "OAuth2 Token (JSON)",
                "type": "textarea",
                "placeholder": 'Paste the JSON token block from: rclone authorize "dropbox"\ne.g. {"access_token":"...","token_type":"bearer","refresh_token":"...","expiry":"..."}',
                "required": True,
                "help": 'Run `rclone authorize "dropbox"` on a machine with a browser, authorize Dropbox, and paste the generated JSON token block here.',
            },
            {"name": "client_id", "label": "Custom App Key (Optional)", "type": "text", "required": False},
            {"name": "client_secret", "label": "Custom App Secret (Optional)", "type": "password", "required": False},
        ],
    },
    {
        "type": "box",
        "name": "Box.com",
        "category": "Cloud Drives",
        "icon": "package",
        "description": "Enterprise cloud storage, personal Box vaults, and team collaboration folders.",
        "authorize_cmd": 'rclone authorize "box"',
        "fields": [
            {
                "name": "token",
                "label": "OAuth2 Token (JSON)",
                "type": "textarea",
                "placeholder": 'Paste the JSON token block from: rclone authorize "box"\\ne.g. {"access_token":"...","token_type":"bearer","refresh_token":"...","expiry":"..."}',
                "required": True,
                "help": 'Run `rclone authorize "box"` on a machine with a browser, authorize Box, and paste the generated JSON token block here.',
            },
            {
                "name": "box_sub_type",
                "label": "Box Account Type",
                "type": "select",
                "options": ["user", "enterprise"],
                "default": "user",
            },
            {"name": "client_id", "label": "Custom Client ID (Optional)", "type": "text", "required": False},
            {
                "name": "client_secret",
                "label": "Custom Client Secret (Optional)",
                "type": "password",
                "required": False,
            },
        ],
    },
    {
        "type": "crypt",
        "name": "Encrypted Remote (rclone crypt)",
        "category": "Encryption & Security",
        "icon": "shield-check",
        "description": "Client-side encrypted overlay remote. Encrypts file contents and directory names before sending to any remote or storage path.",
        "fields": [
            {
                "name": "remote",
                "label": "Base Remote Path",
                "type": "text",
                "placeholder": "my-remote:path or /mnt/user/backups/crypt",
                "required": True,
            },
            {"name": "password", "label": "Encryption Password", "type": "password", "required": True},
            {
                "name": "password2",
                "label": "Salt / Secondary Password (Optional)",
                "type": "password",
                "required": False,
            },
            {
                "name": "filename_encryption",
                "label": "Filename Encryption",
                "type": "select",
                "options": ["standard", "obfuscate", "off"],
                "default": "standard",
                "required": False,
            },
            {
                "name": "directory_name_encryption",
                "label": "Directory Name Encryption",
                "type": "select",
                "options": ["true", "false"],
                "default": "true",
                "required": False,
            },
        ],
    },
]


def _apply_stats(job: dict[str, Any], stats: dict[str, Any]) -> None:
    """rclone's running totals into the job; a dry run counts what it would copy the same way."""
    b = stats.get("bytes", 0)
    tb = stats.get("totalBytes", 0)
    job["bytes_transferred"] = b
    job["total_bytes"] = tb
    job["files_transferred"] = stats.get("transfers", 0)
    job["total_files"] = stats.get("totalTransfers", 0)
    if tb > 0:
        job["percent"] = round((b / tb) * 100.0, 1)
    elif b > 0 and tb == 0:
        job["percent"] = 100.0
    job["speed_mbps"] = round(stats.get("speed", 0.0) / (1024 * 1024), 2)
    job["eta_seconds"] = stats.get("eta")


def _tell_sync_done(job: dict[str, Any], action: str, src: str, dst: str, job_id: str) -> None:
    """A finished or failed cloud sync: the event log gets its entry either way, the alert goes
    out when the job asks for one (SET-13)."""
    try:
        from backend.services.notifications import alert_text, send_notification

        told = bool(job.get("notify", True))
        if job["status"] == "success":
            mb = round(job.get("bytes_transferred", 0) / (1024 * 1024), 2)
            send_notification(
                {
                    "type": "sync",
                    "title": f"Cloud Sync Completed: {action.capitalize()}",
                    "message": f"Operation '{action}' from {src} to {dst} finished successfully ({mb} MB transferred).",
                    "level": "info",
                    "deliver": told,
                    "text": alert_text("cloud_sync_ok", action=action, src=src, dst=dst, mb=mb),
                    "meta": {"job_id": job_id, "src": src, "dst": dst},
                }
            )
        else:
            send_notification(
                {
                    "type": "sync",
                    "title": f"Cloud Sync Failed: {action.capitalize()}",
                    "message": f"Sync from {src} to {dst} failed: {job.get('error')}",
                    "level": "error",
                    "deliver": told,
                    "text": alert_text("cloud_sync_failed", action=action, src=src, dst=dst, error=job.get("error")),
                    "meta": {"job_id": job_id, "src": src, "dst": dst, "error": job.get("error")},
                }
            )
    except Exception as notify_err:
        logger.debug(f"[RCLONE] Notification error: {notify_err}")


class RcloneEngine:
    """Manages cloud remotes, FUSE mounting, and synchronization jobs."""

    owner = ""  # the machine's shared remotes; a person's name for their own accounts (ADR 0021)

    def __init__(self, owner: str = "", user_id: str = ""):
        """`owner`: a person's own cloud accounts (ADR 0021), in their own settings file (named by
        their account's id, `user_id` or looked up), mounted under <remotes>/people/<owner> for
        them alone; "" for the machine's shared remotes."""
        from backend.services import remote_meta

        self._lock = threading.Lock()
        self.owner = remote_meta.check_user(owner) if owner else ""
        self.user_id = remote_meta.person_key(owner, user_id) if owner else ""  # sent to the door with each mount
        self.config_file = remote_meta.person_conf(owner, user_id) if owner else config.RCLONE_CONFIG_FILE
        self.cache_dir = remote_meta.person_cache(owner, user_id) if owner else config.RCLONE_CACHE_DIR
        self.remotes_dir = remote_meta.personal_path(owner) if owner else config.REMOTES_PATH
        self._active_mounts: dict[str, dict[str, Any]] = {}
        self._sync_jobs: dict[str, dict[str, Any]] = {}

        self._ensure_directories()

    def _ensure_directories(self):
        from backend import runtime

        try:
            if not _in_door():  # the web process's own folders; root in the door makes none there (OS10-DOOR-12)
                os.makedirs(os.path.dirname(self.config_file), exist_ok=True)
                os.makedirs(self.cache_dir, exist_ok=True)
            if not runtime.without_root():  # Kiboto OS: the host door makes it when it mounts a remote
                os.makedirs(self.remotes_dir, exist_ok=True)
        except OSError as e:
            logger.warning("[RCLONE] Failed creating directories: %s", e)

    def _get_rclone_bin(self) -> str:
        from backend import rclone_bin as own_rclone

        rclone_bin = shutil.which(own_rclone.path())  # Kiboto's own rclone, not Debian's (SFTP-1)
        if not rclone_bin:
            raise RuntimeError("rclone binary not found in system PATH.")
        return rclone_bin

    def get_providers(self) -> list[dict[str, Any]]:
        """Returns list of curated and supported cloud providers."""
        return CURATED_PROVIDERS

    def list_remotes(self) -> list[dict[str, Any]]:
        """Dumps configured remotes from rclone.conf and scrubs secrets."""
        with self._lock:
            self._ensure_directories()
            if not os.path.exists(self.config_file):
                return []

            rclone_bin = self._get_rclone_bin()
            try:
                proc = subprocess.run(
                    [rclone_bin, "config", "dump", "--config", self.config_file],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if proc.returncode != 0:
                    logger.warning(f"[RCLONE] config dump error: {proc.stderr.strip()}")
                    return []
                data = json.loads(proc.stdout) if proc.stdout.strip() else {}
            except Exception as e:
                logger.error(f"[RCLONE] Failed to parse config dump: {e}")
                return []

            remotes = []
            for name, cfg in sorted(data.items()):
                clean_params = {}
                for k, v in cfg.items():
                    if is_sensitive_key(k):
                        clean_params[k] = "********"
                    else:
                        clean_params[k] = v

                mount_path = os.path.join(self.remotes_dir, name)
                is_mounted = self._check_is_mounted(name, mount_path)

                mount_info = self._active_mounts.get(name, {})
                remotes.append(
                    {
                        "name": name,
                        "type": cfg.get("type", "unknown"),
                        "is_mounted": is_mounted,
                        "mount_path": mount_path,
                        "pid": mount_info.get("pid"),
                        "uptime_seconds": (
                            round(time.time() - mount_info["started_at"], 1)
                            if mount_info.get("started_at") and is_mounted
                            else None
                        ),
                        "parameters": clean_params,
                    }
                )
            return remotes

    def _check_is_mounted(self, name: str, mount_path: str) -> bool:
        """Determines if a remote path is currently mounted via FUSE."""
        try:
            os.stat(mount_path)
        except OSError as err:
            if err.errno in (errno.ENOTCONN, errno.ECONNABORTED, errno.EIO, errno.EPIPE):
                return False
            return False

        # 1. Check in /proc/mounts
        with contextlib.suppress(OSError):
            if os.path.exists("/proc/mounts"):
                with open("/proc/mounts") as f:
                    for line in f:
                        parts = line.split()
                        if len(parts) >= 2 and parts[1] == mount_path:
                            return True

        # 2. Check tracked subprocess
        tracked = self._active_mounts.get(name)
        if tracked and tracked.get("proc"):
            if tracked["proc"].poll() is None:
                return True
            else:
                del self._active_mounts[name]

        return os.path.ismount(mount_path)

    def _obscure_password(self, password: str) -> str:
        """rclone's obscured form of a password, passed on stdin: on a command line it would be
        visible to anyone who can list the host's processes."""
        if not password:
            return ""
        try:
            proc = subprocess.run(
                [self._get_rclone_bin(), "obscure", "-"],
                input=password,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
            logger.warning("[RCLONE] rclone obscure failed: %s", proc.stderr.strip()[:200])
        except Exception as e:
            logger.warning(f"[RCLONE] Failed obscuring password: {e}")
        raise ValueError("The password could not be stored.")

    def _resolve_onedrive_metadata(self, parameters: dict[str, Any]) -> dict[str, Any]:
        """Auto-queries Microsoft Graph API to resolve drive_id and drive_type if missing."""
        token_val = parameters.get("token")
        if not token_val:
            return parameters

        access_token = None
        try:
            if isinstance(token_val, str):
                tok_obj = json.loads(token_val.strip())
            elif isinstance(token_val, dict):
                tok_obj = token_val
            else:
                tok_obj = {}
            access_token = tok_obj.get("access_token")
        except Exception as e:
            logger.debug(f"[OneDrive] Parsing token JSON failed: {e}")

        if not access_token:
            return parameters

        # 1. Try /v1.0/me/drive
        try:
            req = urllib.request.Request(
                "https://graph.microsoft.com/v1.0/me/drive",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    drive_id = data.get("id")
                    drive_type = data.get("driveType", "personal")
                    if drive_id:
                        parameters["drive_id"] = drive_id
                        parameters["drive_type"] = drive_type
                        logger.info(f"[OneDrive] Auto-resolved drive_id={drive_id} (drive_type={drive_type})")
                        return parameters
        except Exception as e:
            logger.warning("[OneDrive] Query /v1.0/me/drive failed: %s", e)

        # 2. Try /v1.0/me/drives (for multiple or business drives)
        try:
            req = urllib.request.Request(
                "https://graph.microsoft.com/v1.0/me/drives",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    drives = data.get("value", [])
                    if drives and isinstance(drives, list):
                        first_drive = drives[0]
                        drive_id = first_drive.get("id")
                        drive_type = first_drive.get("driveType", "personal")
                        if drive_id:
                            parameters["drive_id"] = drive_id
                            parameters["drive_type"] = drive_type
                            logger.info(f"[OneDrive] Auto-resolved drive_id={drive_id} from /me/drives")
                            return parameters
        except Exception as e:
            logger.warning("[OneDrive] Query /v1.0/me/drives failed: %s", e)

        if not parameters.get("drive_type"):
            parameters["drive_type"] = "personal"

        return parameters

    def create_remote(
        self, name: str, remote_type: str, parameters: dict[str, Any], new_only: bool = False
    ) -> dict[str, Any]:
        """Creates or updates a remote in rclone.conf via RawConfigParser. new_only: a remote of that
        name is left as it is (FileExistsError), checked under the lock the write takes."""
        check_remote(remote_type, parameters)
        if not self.owner and name.lower() == "people":
            raise ValueError("The name 'people' is kept for the people's own cloud accounts. Choose another name.")
        if not VALID_REMOTE_NAME.fullmatch(name):
            raise ValueError(
                f"Invalid remote name: '{name}'. 1-64 letters, digits, dots, dashes or underscores, not starting with a dot."
            )

        parameters = dict(parameters)
        if remote_type == "onedrive" and not parameters.get("drive_id") and parameters.get("token"):
            parameters = self._resolve_onedrive_metadata(parameters)

        from backend.services import rclone_conf

        with self._lock, rclone_conf.locked(self.config_file):
            self._ensure_directories()
            cfg = rclone_conf.read(self.config_file)  # unreadable: refused, never written back emptied
            if new_only and cfg.has_section(name):
                raise FileExistsError(name)

            if not cfg.has_section(name):
                cfg.add_section(name)

            cfg.set(name, "type", remote_type)

            for k, v in parameters.items():
                if v is None or v == "" or str(k).strip().lower() == "type":
                    continue  # the kind is the one checked above, never a setting's
                if str(v) == MASKED:
                    continue  # the masked value from list_remotes: keep what is stored
                # If password field, obscure it (unless it is the stored, already obscured value)
                if k.lower() in ("pass", "password", "password2"):
                    if cfg.has_option(name, k) and cfg.get(name, k) == str(v):
                        continue
                    v = self._obscure_password(str(v))
                elif k == "token" and isinstance(v, str):
                    v_str = v.strip()
                    try:
                        token_obj = json.loads(v_str)
                        v = json.dumps(token_obj)
                    except Exception:
                        v = v_str
                cfg.set(name, k, str(v))

            rclone_conf.write(self.config_file, cfg)

            logger.info("[RCLONE] Successfully saved remote '%s' (type=%s) to config.", name, remote_type)
            return {"status": "ok", "name": name, "type": remote_type}

    def create_crypt_remote(
        self,
        name: str,
        base_remote_path: str,
        password: str,
        password2: str | None = None,
        filename_encryption: str = "standard",
        directory_name_encryption: bool = True,
    ) -> dict[str, Any]:
        """
        Creates or updates an rclone crypt overlay remote wrapping a base remote or directory path.
        All data written to this remote is encrypted on the client side with AES-XTS before transmission.
        """
        params = {
            "remote": base_remote_path,
            "password": password,
            "filename_encryption": filename_encryption,
            "directory_name_encryption": "true" if directory_name_encryption else "false",
        }
        if password2:
            params["password2"] = password2
        return self.create_remote(name, "crypt", params)

    def delete_remote(self, name: str) -> dict[str, Any]:
        """Unmounts and removes a remote from rclone.conf."""
        check_remote_name(name)
        if self._check_is_mounted(name, os.path.join(self.remotes_dir, name)):
            try:
                self.unmount_remote(name)
            except Exception as e:
                logger.warning(f"[RCLONE] Error unmounting {name} prior to deletion: {e}")

        from backend.services import rclone_conf

        with self._lock, rclone_conf.locked(self.config_file):
            self._ensure_directories()
            cfg = rclone_conf.read(self.config_file)  # unreadable: refused, the other remotes stay
            if cfg.has_section(name):
                cfg.remove_section(name)
                rclone_conf.write(self.config_file, cfg)

            return {"status": "ok", "deleted": name}

    def test_remote(self, name: str) -> dict[str, Any]:
        """Tests connectivity and credentials of an existing remote in rclone.conf."""
        check_remote_name(name)
        with self._lock:
            self._ensure_directories()
            rclone_bin = self._get_rclone_bin()
            target_spec = f"{name}:"
            cmd = [
                rclone_bin,
                "lsf",
                target_spec,
                "--config",
                self.config_file,
                "--max-depth",
                "1",
                "--contimeout",
                "6s",
                "--timeout",
                "10s",
                "--retries",
                "1",
            ]
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=12)
                if proc.returncode == 0:
                    items = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
                    return {
                        "status": "connected",
                        "name": name,
                        "success": True,
                        "item_count": len(items),
                        "items_sample": items[:5],
                    }
                else:
                    err = proc.stderr.strip() or f"Failed with exit code {proc.returncode}"
                    return {
                        "status": "error",
                        "name": name,
                        "success": False,
                        "error": err,
                    }
            except subprocess.TimeoutExpired:
                return {
                    "status": "timeout",
                    "name": name,
                    "success": False,
                    "error": "Connection timed out after 12s. Please verify network or credentials.",
                }
            except Exception as e:
                return {
                    "status": "error",
                    "name": name,
                    "success": False,
                    "error": str(e),
                }

    def test_remote_config(self, remote_type: str, parameters: dict[str, Any], path: str = "") -> dict[str, Any]:
        """Tests connectivity and credentials of candidate remote configuration before saving. path:
        a folder to list instead of the top (a bucket, for a key that may reach only that one)."""
        check_remote(remote_type, parameters)
        parameters = dict(parameters)
        if remote_type == "onedrive" and not parameters.get("drive_id") and parameters.get("token"):
            parameters = self._resolve_onedrive_metadata(parameters)

        rclone_bin = self._get_rclone_bin()
        test_sec = "_kiboto_test_temp"
        cfg = configparser.RawConfigParser()
        cfg.add_section(test_sec)
        cfg.set(test_sec, "type", remote_type)

        for k, v in parameters.items():
            if v is None or v == "" or str(k).strip().lower() == "type":
                continue
            if k.lower() in ("pass", "password"):
                v = self._obscure_password(str(v))
            elif k == "token" and isinstance(v, str):
                v_str = v.strip()
                try:
                    token_obj = json.loads(v_str)
                    v = json.dumps(token_obj)
                except Exception:
                    v = v_str
            cfg.set(test_sec, k, str(v))

        tmp_conf = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
                cfg.write(f)
                tmp_conf = f.name

            cmd = [
                rclone_bin,
                "lsf",
                f"{test_sec}:{path}",
                "--config",
                tmp_conf,
                "--max-depth",
                "1",
                "--contimeout",
                "6s",
                "--timeout",
                "10s",
                "--retries",
                "1",
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=12)
            if proc.returncode == 0:
                items = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
                return {
                    "status": "connected",
                    "success": True,
                    "type": remote_type,
                    "item_count": len(items),
                    "items_sample": items[:5],
                    "drive_id": parameters.get("drive_id"),
                    "drive_type": parameters.get("drive_type"),
                }
            else:
                err = proc.stderr.strip() or f"Failed with exit code {proc.returncode}"
                return {
                    "status": "error",
                    "success": False,
                    "type": remote_type,
                    "error": err,
                }
        except subprocess.TimeoutExpired:
            return {
                "status": "timeout",
                "success": False,
                "type": remote_type,
                "error": "Connection timed out after 12s. Check endpoint, host, or credentials.",
            }
        except Exception as e:
            return {
                "status": "error",
                "success": False,
                "type": remote_type,
                "error": str(e),
            }
        finally:
            if tmp_conf and os.path.exists(tmp_conf):
                with contextlib.suppress(OSError):
                    os.unlink(tmp_conf)

    def _check_stored_kind(self, name: str) -> None:
        """A person's own drive is mounted only if its stored kind is one Kiboto sets up for people
        (REMOTE_TYPES), and an encrypted one only over another of their drives: the mount runs as
        root in the door, so a settings file that says otherwise is refused, not trusted."""
        from backend.services import rclone_conf

        cfg = rclone_conf.read(self.config_file)
        if not cfg.has_section(name):
            raise ValueError(f"There is no drive named {name!r}.")
        kind = cfg.get(name, "type", fallback="")
        if kind not in REMOTE_TYPES:
            raise ValueError(f"Kiboto does not mount drives of the kind {kind!r}.")
        if kind == "crypt" and not _WRAPPED.match(cfg.get(name, "remote", fallback="")):
            raise ValueError("An encrypted drive wraps one of your other drives (name:folder).")

    def mount_remote(
        self,
        name: str,
        remote_path: str = "",
        vfs_cache: str = "writes",
        read_only: bool = False,
    ) -> dict[str, Any]:
        """Mounts remote storage into /mnt/remotes/{name} via FUSE. Through the host door when Kiboto
        is not root (ADR 0006): FUSE's fusermount3 is set-uid, which the web process cannot use."""
        check_remote_name(name)
        if _through_door():
            from backend import door

            mine = {"owner": self.owner, "user_id": self.user_id} if self.owner else {}
            return dict(
                door.call(
                    "cloud.mount_person" if self.owner else "cloud.mount",
                    name=name,
                    remote_path=str(remote_path or ""),
                    vfs_cache=vfs_cache,
                    read_only=bool(read_only),
                    timeout=120,
                    **mine,
                )
            )
        with self._lock:
            if self.owner:
                self._check_stored_kind(name)
            ensure_fuse_device()
            mount_path = os.path.join(self.remotes_dir, name)

            # 1. Recover from stale hung FUSE mount if endpoint is disconnected
            try:
                os.stat(mount_path)
            except OSError as err:
                if err.errno in (errno.ENOTCONN, errno.ECONNABORTED, errno.EIO, errno.EPIPE):
                    logger.warning(f"[RCLONE] Detected hung mount at {mount_path} ({err}); lazy unmounting...")
                    run_bounded(
                        ["umount", "-l", mount_path], timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                    )
                    time.sleep(0.3)

            if self._check_is_mounted(name, mount_path):
                return {"status": "already_mounted", "path": mount_path}

            made = not os.path.lexists(mount_path)
            os.makedirs(mount_path, exist_ok=True)
            try:
                return self._mount_at(name, remote_path, vfs_cache, read_only, mount_path)
            except BaseException as e:
                logger.error(f"[RCLONE] Mount failure for {name}: {e}")
                if made:  # a refused or failed mount leaves no folder of its own behind, never one it found
                    with contextlib.suppress(OSError):
                        os.rmdir(mount_path)  # only when empty
                raise

    def _friend_folder(self, name: str) -> bool:
        """Whether the remote is a friend's shared folder: WebDAV through Kiboto's relay socket."""
        cfg = configparser.RawConfigParser(strict=False)
        try:
            cfg.read(self.config_file, encoding="utf-8")
        except (configparser.Error, OSError, UnicodeDecodeError):
            return False
        if not cfg.has_section(name) or cfg.get(name, "type", fallback="") != "webdav":
            return False
        url = cfg.get(name, "url", fallback="")
        return url.startswith(f"http://{FRIEND_HOST}/") and bool(cfg.get(name, "unix_socket", fallback=""))

    def _mount_at(
        self, name: str, remote_path: str, vfs_cache: str, read_only: bool, mount_path: str
    ) -> dict[str, Any]:
        """mount_remote's work once its folder is there: rclone started on it (as a unit of its own
        where it outlives this process)."""
        rclone_bin = self._get_rclone_bin()

        target_spec = f"{name}:{remote_path}" if remote_path else f"{name}:"
        log_file = os.path.join(self.cache_dir, f"rclone_mount_{name}.log")
        cmd = [
            rclone_bin,
            "mount",
            target_spec,
            mount_path,
            "--config",
            self.config_file,
            "--vfs-cache-mode",
            vfs_cache,
            "--cache-dir",
            self.cache_dir,
            *([] if self.owner else ["--allow-other"]),  # a person's own account: Kiboto alone reads it
            "--dir-cache-time",
            FRIEND_DIR_CACHE if self._friend_folder(name) else DIR_CACHE,
            "--poll-interval",
            "1m",
            "--log-file",
            log_file,
            "--log-level",
            "NOTICE",
        ]
        if read_only:
            cmd.append("--read-only")
        if _as_unit():
            return self._mount_as_unit(name, cmd, mount_path, log_file)

        logger.info(f"[RCLONE] Mounting {target_spec} -> {mount_path} (cache={vfs_cache})...")
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(1.0)
        if proc.poll() is not None:
            raise mount_failure("", _log_tail(log_file), proc.returncode)

        self._active_mounts[name] = {
            "proc": proc,
            "pid": proc.pid,
            "started_at": time.time(),
            "mount_path": mount_path,
        }
        logger.info(f"[RCLONE] Remote '{name}' successfully mounted (PID: {proc.pid})")
        return {"status": "mounted", "name": name, "path": mount_path, "pid": proc.pid}

    def unmount_remote(self, name: str) -> dict[str, Any]:
        """Unmounts /mnt/remotes/{name} and cleans up mount directory."""
        check_remote_name(name)
        if _through_door():
            from backend import door

            if self.owner:
                return dict(door.call("cloud.unmount_person", owner=self.owner, user_id=self.user_id, name=name))
            return dict(door.call("cloud.unmount", name=name))
        with self._lock:
            mount_path = os.path.join(self.remotes_dir, name)
            logger.info(f"[RCLONE] Unmounting remote '{name}' at {mount_path}...")

            # 1. Try fusermount3 / fusermount
            fuser = shutil.which("fusermount3") or shutil.which("fusermount")
            unmounted = False
            if fuser and os.path.exists(mount_path):
                res = run_bounded([fuser, "-u", mount_path], timeout=30, capture_output=True)
                if res.returncode == 0:
                    unmounted = True

            # 2. Try generic umount
            if not unmounted and os.path.exists(mount_path):
                res = run_bounded(["umount", "-l", mount_path], timeout=30, capture_output=True)
                if res.returncode == 0:
                    unmounted = True

            # 3. Stop its unit, or terminate the background process if tracked
            if _as_unit():
                run_bounded(["systemctl", "stop", mount_unit(name, self.owner)], timeout=30, capture_output=True)
            tracked = self._active_mounts.pop(name, None)
            if tracked and tracked.get("proc"):
                proc = tracked["proc"]
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()

            # Clean up empty dir if not mounted anymore
            if not self._check_is_mounted(name, mount_path):
                with contextlib.suppress(OSError):
                    os.rmdir(mount_path)
                return {"status": "unmounted", "name": name}
            else:
                raise RuntimeError(f"Could not unmount {mount_path}; resource may be busy.")

    def _mount_as_unit(self, name: str, cmd: list[str], mount_path: str, log_file: str) -> dict[str, Any]:
        """rclone as a unit of its own, which outlives the process that started it. rclone tells
        systemd when the folder is mounted, so a failure is known before this returns."""
        unit = mount_unit(name, self.owner)
        run_bounded(["systemctl", "stop", unit], timeout=30, capture_output=True)  # a hung earlier one
        user: list[str] = []
        ids = web_user_ids()
        if ids is not None:  # never root's rights for a settings file the web user writes
            try:
                if not self.owner:
                    allow_other_users()
                cmd = as_web_user(cmd, mount_path, self.cache_dir, ids)
            except OSError as e:
                raise MountNotStarted(f"{NOT_STARTED}: {e}") from e
            log_file = _flag(cmd, "--log-file") or log_file
            user = ["-p", f"User={ids[0]}", "-p", f"Group={ids[1]}"]
        res = run_bounded(
            [
                "systemd-run",
                "--quiet",
                "--collect",
                "--unit",
                unit,
                "--description",
                f"Kiboto cloud drive {name}",
                "-p",
                "Type=notify",
                "-p",
                "TimeoutStartSec=60",
                *user,
                *cmd,
            ],
            timeout=90,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:  # mount_remote removes the folder when it made it
            raise mount_failure(res.stderr or "", _log_tail(log_file), res.returncode)
        self._active_mounts[name] = {"unit": unit, "started_at": time.time(), "mount_path": mount_path}
        logger.info("[RCLONE] Remote '%s' mounted as %s", name, unit)
        return {"status": "mounted", "name": name, "path": mount_path, "unit": unit}

    def list_remote_files(self, name: str, path: str = "") -> list[dict[str, Any]]:
        """Files and folders one level inside a remote (rclone lsjson), folders first."""
        check_remote_name(name)
        rclone_bin = self._get_rclone_bin()
        target = f"{name}:{path}" if path else f"{name}:"
        cmd = [rclone_bin, "lsjson", target, "--config", self.config_file, "--max-depth", "1", "--no-modtime"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            err = proc.stderr.strip()
            raise RuntimeError(f"Failed to list remote files: {err}")
        try:
            items = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return []
        return sorted(items, key=lambda i: (not i.get("IsDir"), str(i.get("Path") or "").lower()))

    def _run_rclone(self, args: list[str], timeout: int = 300) -> str:
        cmd = [self._get_rclone_bin(), *args[:1], "--config", self.config_file, *args[1:]]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr.strip().splitlines() or [f"rclone exited {proc.returncode}"])[-1][:300])
        return proc.stdout

    def list_dirs(self, location: str) -> list[str]:
        """The folder names directly inside `location` ("remote:path"); [] when it doesn't exist."""
        try:
            out = self._run_rclone(["lsf", "--dirs-only", "--", location], timeout=120)
        except RuntimeError as err:
            if "not found" in str(err).lower() or "doesn't exist" in str(err).lower():
                return []
            raise
        return [line.rstrip("/") for line in out.splitlines() if line.strip()]

    def purge(self, location: str) -> None:
        """Deletes `location` ("remote:path") and everything in it."""
        self._run_rclone(["purge", "--", location], timeout=3600)

    _REMOTE_SPEC_RE = re.compile(r"([A-Za-z0-9_][A-Za-z0-9_. -]{0,63}):(.*)", re.S)

    def checked_location(self, spec: str, confine_local: bool = True) -> str:
        """A sync source or destination: a configured remote ("name:path") or a local path.

        Options and rclone's on-the-fly or connection-string remotes are refused, and
        local paths must be inside the storage pool unless confine_local is False.
        """
        spec = (spec or "").strip()
        if not spec or spec.startswith(("-", ":")) or re.search(r"[\x00-\x1f]", spec):
            raise ValueError("Invalid sync location.")
        m = self._REMOTE_SPEC_RE.fullmatch(spec)
        if m and not spec.startswith("/"):
            cfg = configparser.RawConfigParser(strict=False)
            try:
                cfg.read(self.config_file)
            except configparser.Error as e:
                raise ValueError("The rclone config could not be read.") from e
            if not cfg.has_section(m.group(1)):
                raise ValueError(f"Unknown remote '{m.group(1)}'.")
            return spec
        if not spec.startswith("/"):
            raise ValueError("Local sync paths must be absolute.")
        if not confine_local:
            return spec
        from backend.fsutil import resolve_within

        real = resolve_within(spec, config.ALLOWED_BROWSE_ROOTS)
        if not real:
            raise ValueError("Local sync paths must be inside the storage pool.")
        return real

    def start_sync_job(
        self,
        src: str,
        dst: str,
        action: str = "sync",
        dry_run: bool = False,
        ignore_errors: bool = False,
        retries: int = 3,
        verbose: bool = False,
        notify: bool = True,
        extra_flags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Launches a background sync/copy/move operation between local and remote with real-time stats streaming.

        `extra_flags` are fixed rclone options from our own code (e.g. --max-delete), never user text."""
        if action not in ["sync", "copy", "move"]:
            raise ValueError(f"Invalid sync action: '{action}'. Choose from sync, copy, or move.")

        job_id = str(uuid.uuid4())[:8]
        job: dict[str, Any] = {
            "id": job_id,
            "src": src,
            "dst": dst,
            "action": action,
            "dry_run": dry_run,
            "ignore_errors": ignore_errors,
            "retries": retries,
            "verbose": verbose,
            "notify": notify,
            "status": "running",
            "started_at": time.time(),
            "completed_at": None,
            "bytes_transferred": 0,
            "total_bytes": 0,
            "files_transferred": 0,
            "total_files": 0,
            "percent": 0.0,
            "speed_mbps": 0.0,
            "eta_seconds": None,
            "error": None,
            "successful_files": [],
            "failed_files": [],
            "transfer_log": [],
        }
        self._sync_jobs[job_id] = job
        # A folder here as the destination: rclone makes its files as root. With its list of what
        # it copied, each file and the folders made for it go to the destination's people.
        lands_here = not dry_run and dst.startswith("/")
        seen_to: set[str] = set()

        def _run_sync():
            try:
                rclone_bin = self._get_rclone_bin()
                cmd = [
                    rclone_bin,
                    action,
                    "--config",
                    self.config_file,
                    "--use-json-log",
                    "--stats",
                    "1s",
                    "--stats-log-level",
                    "NOTICE",
                    "--retries",
                    str(max(1, int(retries))),
                ]
                if ignore_errors:
                    cmd.append("--ignore-errors")
                if verbose or lands_here:
                    cmd.append("-v")
                if dry_run:
                    cmd.append("--dry-run")
                cmd += [str(f) for f in (extra_flags or [])]
                cmd += ["--", src, dst]  # locations are never read as options
                if lands_here:
                    owned.make_dirs(dst)

                logger.info("[RCLONE] Starting async sync job %s: %s", job_id, " ".join(cmd))
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                )
                self._procs()[job_id] = proc

                if proc.stdout:
                    for raw_line in iter(proc.stdout.readline, ""):
                        line = raw_line.strip()
                        if not line:
                            continue
                        try:
                            data = json.loads(line)
                            # 1. Parse stats payload
                            stats = data.get("stats")
                            if isinstance(stats, dict):
                                _apply_stats(job, stats)

                            # 2. Parse file log items
                            if lands_here and data.get("object") and "copied" in str(data.get("msg", "")).lower():
                                owned.below(dst, os.path.join(dst, str(data["object"])), seen_to)
                            if verbose or data.get("level", "info") != "info":
                                _note_line(job, data)  # lines asked of rclone for the owners only are not kept

                        except json.JSONDecodeError:
                            if len(job["transfer_log"]) < 200:
                                job["transfer_log"].append(
                                    {"time": round(time.time(), 2), "level": "info", "message": line}
                                )

                    proc.stdout.close()
                proc.wait()

                job["completed_at"] = time.time()
                if proc.returncode == 0:
                    job["status"] = "success"
                    job["percent"] = 100.0
                    job["eta_seconds"] = 0
                else:
                    job["status"] = "error"
                    if job["failed_files"]:
                        job["error"] = f"{len(job['failed_files'])} file(s) failed during transfer."
                    else:
                        job["error"] = f"Rclone exited with code {proc.returncode}"
            except Exception as e:
                job["completed_at"] = time.time()
                job["status"] = "error"
                job["error"] = str(e)
            self._procs().pop(job_id, None)

            _tell_sync_done(job, action, src, dst, job_id)

        t = threading.Thread(target=_run_sync, daemon=True, name=f"RcloneSync-{job_id}")
        t.start()
        return job

    def _procs(self) -> dict[str, subprocess.Popen]:
        """Running copies' processes by job, for pause_sync (made on first use)."""
        return self.__dict__.setdefault("_proc_table", {})

    def pause_sync(self, job_id: str, on: bool) -> bool:
        """Holds a running copy where it is (`on`) or lets it go on (jobscv-b): its process is
        stopped and continued (SIGSTOP / SIGCONT), never ended, so nothing it copied starts over.
        The time it is held is kept in `paused_s`, so a wait for it can leave it out."""
        job, proc = self._sync_jobs.get(job_id), self._procs().get(job_id)
        want, now = ("running", "paused") if on else ("paused", "running")
        if job is None or proc is None or proc.poll() is not None or job.get("status") != want:
            return False
        proc.send_signal(signal.SIGSTOP if on else signal.SIGCONT)
        if on:
            job["paused_at"] = time.time()
        else:
            job["paused_s"] = (
                float(job.get("paused_s") or 0) + time.time() - float(job.pop("paused_at", 0) or time.time())
            )
        job["status"] = now
        return True

    def get_sync_job(self, job_id: str) -> dict[str, Any] | None:
        """Returns specific tracked synchronization job by ID."""
        return self._sync_jobs.get(job_id)

    def get_sync_jobs(self) -> list[dict[str, Any]]:
        """Returns list of tracked synchronization jobs."""
        return list(self._sync_jobs.values())


def _note_line(job: dict[str, Any], data: dict[str, Any]) -> None:
    """One line of rclone's log in the job: the last 200 lines, and which files failed or arrived."""
    msg = data.get("msg", "")
    obj = data.get("object") or data.get("source")
    level = data.get("level", "info")
    log_entry = {"time": round(time.time(), 2), "level": level, "message": msg, "object": obj}
    if len(job["transfer_log"]) < 200:
        job["transfer_log"].append(log_entry)
    else:
        job["transfer_log"] = job["transfer_log"][-199:] + [log_entry]
    if level == "error" or "failed" in msg.lower():
        if obj and obj not in [f.get("file") for f in job["failed_files"]]:
            job["failed_files"].append({"file": obj, "error": msg, "time": round(time.time(), 2)})
    elif "copied" in msg.lower() or (obj and "done" in msg.lower()):
        if obj and obj not in [f.get("file") for f in job["successful_files"]]:
            job["successful_files"].append({"file": obj, "time": round(time.time(), 2)})


# Singleton instance
_rclone_engine: RcloneEngine | None = None


_PERSON_ENGINES: dict[str, RcloneEngine] = {}
_engine_lock = threading.Lock()


def person_engine(owner: str, user_id: str = "") -> RcloneEngine:
    """The engine of one person's own cloud accounts (ADR 0021): their settings file, their mounts.
    Kept by name and account id, so a new account with a deleted one's name gets an engine of its own."""
    from backend.services import remote_meta

    name = remote_meta.check_user(owner)
    key = f"{name}/{remote_meta.person_key(name, user_id)}"
    with _engine_lock:
        if key not in _PERSON_ENGINES:
            _PERSON_ENGINES[key] = RcloneEngine(name, key.split("/", 1)[1])
        return _PERSON_ENGINES[key]


def drop_person_engine(owner: str) -> None:
    """Forgets the engines of a deleted account (by its name)."""
    name = str(owner or "").lower()
    with _engine_lock:
        for key in [k for k in _PERSON_ENGINES if k.split("/", 1)[0] == name]:
            _PERSON_ENGINES.pop(key, None)


def existing_sync_jobs() -> list[dict[str, Any]]:
    """Inspect active work without creating a cloud configuration directory in a reset preview."""
    current = _rclone_engine
    return current.get_sync_jobs() if current is not None else []


def personal_sync_busy() -> bool:
    """Power checks only need a yes or no. No names, paths, counts or job IDs leave this check."""
    with _engine_lock:
        engines = tuple(_PERSON_ENGINES.values())
    return any(
        job.get("status") not in {"completed", "success", "failed", "error"}
        for engine in engines
        for job in engine.get_sync_jobs()
    )


def get_rclone_engine() -> RcloneEngine:
    global _rclone_engine
    if _rclone_engine is None:
        _rclone_engine = RcloneEngine()
    return _rclone_engine


def create_crypt_remote(
    name: str,
    base_remote_path: str,
    password: str,
    password2: str | None = None,
    filename_encryption: str = "standard",
    directory_name_encryption: bool = True,
) -> dict[str, Any]:
    return get_rclone_engine().create_crypt_remote(
        name,
        base_remote_path,
        password,
        password2=password2,
        filename_encryption=filename_encryption,
        directory_name_encryption=directory_name_encryption,
    )
