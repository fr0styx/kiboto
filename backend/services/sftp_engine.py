"""
Kiboto - SFTP Engine Service
Provides production-grade inbound SFTP (SSH File Transfer Protocol) file sharing.
Operates with strict ChrootDirectory isolation, key/password authentication,
and zero interactive host shell access to protect NAS security.
"""

import json
import logging
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Any, Optional

from pydantic import BaseModel, Field

from backend import legacy_names, product, runtime
from backend import users_db as _users_db
from backend.config import DATA_DIR, POOL_PATH, docker_sock, logger
from backend.fsutil import atomic_write_json, protected_rclone_excludes, read_json
from backend.ignored_errors import ignored

SFTP_DIR = os.path.join(DATA_DIR, "sftp")
SFTP_CONFIG_FILE = os.path.join(SFTP_DIR, "config.json")
SFTP_USERS_FILE = os.path.join(SFTP_DIR, "users.json")
SFTP_CONF_FILE = os.path.join(SFTP_DIR, "sshd_config")
# what a stored password is shown as; never a password itself
PASSWORD_MASK = "********"
FRONT_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sftp_front.py")
UNIT = "kiboto-sftp"  # the same front as a service of the machine, on a machine set up for Kiboto
SIDECAR_FRONT = "/app/backend/services/sftp_front.py"


def unit_command(port: int, cache_dir: str, user: str = "") -> list[str]:
    """systemd-run's command for the front as a service of the machine. With `user` (Kiboto OS, where
    the host door starts it) it runs as Kiboto's own user in the shared folders' group, so what it
    makes there can be changed over the network share too, and never as root."""
    cmd = ["systemd-run", "--quiet", "--collect", "--unit", UNIT, "--description", "Kiboto SFTP"]
    cmd += ["-p", "Restart=always", "-p", "RestartSec=3"]
    if user:
        cmd += ["-p", f"User={user}", "-p", "Group=users", "-p", f"SupplementaryGroups={user}"]
        cmd += ["-p", "UMask=0002", "-p", "NoNewPrivileges=yes", "-p", "PrivateTmp=yes"]
    return [*cmd, "--setenv", f"DATA_DIR={DATA_DIR}", sys.executable, FRONT_SCRIPT, str(port), cache_dir]


def start_unit_here(port: int) -> bool:
    """The host door's operation (ADR 0006): (re)starts the front as a service of the machine, as
    Kiboto's own user. The web process made the cache folder; nothing of its folder is read here."""
    from backend.services.host_basics import run
    from backend.services.web_user import USER

    if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:  # as SFTP's settings allow
        raise ValueError("Not starting SFTP: that is not a port.")
    if run(["systemctl", "is-active", UNIT], timeout=30)[1].strip() == "active":
        run(["systemctl", "stop", UNIT], timeout=30)
    run(["systemctl", "reset-failed", UNIT], timeout=30)
    code, said = run(unit_command(port, os.path.join(SFTP_DIR, "cache"), USER), timeout=30)
    if code != 0:
        logger.warning("[SFTP] The SFTP service could not be started: %s", said)
    return code == 0


def stop_unit_here() -> bool:
    """The host door's operation: stops the front's service."""
    from backend.services.host_basics import run

    return run(["systemctl", "stop", UNIT], timeout=30)[0] == 0


def _same_image(sidecar: dict[str, Any], docker: Any) -> bool:
    """Whether the sidecar runs Kiboto's own image. One made before an update keeps that version's
    programs, its rclone among them (SFTP-1), so it is made again. True when Kiboto's own container
    can't be read (nothing to compare with)."""
    theirs = str(sidecar.get("Image") or "")
    for ref in runtime.own_container_refs():
        code, info = docker("GET", f"/containers/{ref}/json")
        if code == 200 and isinstance(info, dict):
            mine = str(info.get("Image") or "")
            return not mine or not theirs or mine == theirs
    return True


def _front_cmd(port: int) -> list[str]:
    """The sidecar's command: the front on the SFTP port, rclone behind it on loopback."""
    return ["python3", SIDECAR_FRONT, str(port), "/app/data/sftp/cache"]


class SFTPUser(BaseModel):
    username: str = Field(..., min_length=2, max_length=32)
    display_name: str = ""
    password: str | None = None
    pubkey: str | None = None
    shares: list[str] = Field(default_factory=list)
    read_only: bool = False
    enabled: bool = True


class SFTPConfig(BaseModel):
    enabled: bool = False
    port: int = Field(2222, ge=1024, le=65535)
    allow_password_auth: bool = True
    allow_pubkey_auth: bool = True
    banner: str = "Welcome to Kiboto Secure SFTP Storage"
    chroot_enabled: bool = True


class SFTPStatus(BaseModel):
    running: bool
    mode: str  # "native_sidecar", "host_sshd", "subprocess", "disabled", "configured"
    port: int
    port_open: bool
    shares_count: int
    users_count: int
    sidecar_detected: bool = False
    sidecar_status: str = "not_found"
    config_path: str = Field(default_factory=lambda: SFTP_CONFIG_FILE)  # not in the API schema: it depends on DATA_DIR
    quick_connect: str = ""


NO_POOL_FOR_OWN = (
    "Make a storage pool first: an SFTP account with no folders gets a folder of its own on a pool, "
    "and Kiboto keeps no shared folders on the system disk. Or choose its folders."
)
_SAID: set[str] = set()  # what _make_missing_own_folders said already, so each start doesn't repeat it


def make_own_folder(username: str, pool: str) -> str:
    """Makes the folder of its own that an SFTP account with no folders reaches (OS10-SEC-3).
    On Kiboto OS through the host door, as a shared folder is made; ValueError when it can't be."""
    from backend.services.rclone_auth_proxy import sftp_own_folder

    path = sftp_own_folder(pool, username)
    if not path:  # Kiboto OS before its first pool: no folder is made on the system disk
        raise ValueError(NO_POOL_FOR_OWN)
    if os.path.isdir(path):
        _served_can_write(path)  # one made before it was handed over gets it now
        return path
    try:
        if runtime.managed_host():
            from backend.hardware.pal_storage import get_storage_platform

            make = getattr(get_storage_platform(), "make_share_folder", None)
            if make is None:
                raise RuntimeError("this system's shared folders are not Kiboto's to make")
            make(path)
        else:
            os.makedirs(path, exist_ok=True)
    except (OSError, RuntimeError) as e:
        raise ValueError(f"The SFTP account's own folder could not be made: {e}") from e
    _served_can_write(path)
    return path


def _served_can_write(path: str) -> None:
    """The own folder is made root's (0755), and SFTP writes as Kiboto's own user in the shared
    folders' group: every upload was refused there, out of the client's sight. It goes to the file
    server's user and group as a shared folder does (owned.to_people, through the host door on
    Kiboto OS): the folder itself, nothing above or beside it."""
    from backend import owned

    if not owned.to_people(path, "nobody", "users"):
        logger.debug("[SFTP] %s was not handed over (it was before, or it is not Kiboto's)", path)


def person_named(name: str) -> bool:
    """Whether a person (a Kiboto account) has this name; True when that can't be read, so an old
    SFTP account is never handed a private folder on a guess."""
    try:
        return bool(name and _users_db.get_user_by_username(name.strip().lower()))
    except sqlite3.Error:
        return True


def _own_folder_accounts() -> list[tuple[str, str, bool]]:
    """SFTP accounts with no folders that land in a folder of their own, as (name, that folder,
    whether it is an account made before OS10-SEC-3 whose name a person has)."""
    from backend import config as _config
    from backend.services.rclone_auth_proxy import sftp_own_folder

    pool = getattr(_config, "POOL_PATH", "/mnt/user")
    raw = read_json(SFTP_USERS_FILE, [])
    found = []
    for u in raw if isinstance(raw, list) else []:
        name = str(u.get("username") or "") if isinstance(u, dict) else ""
        if not name or u.get("shares"):
            continue
        if u.get("own_folder"):
            found.append((name, sftp_own_folder(pool, name), False))
        elif person_named(name):
            found.append((name, sftp_own_folder(pool, name), True))
    return found


def own_folders_missing() -> list[tuple[str, bool]]:
    """SFTP accounts with no folders that land in a folder of their own which is missing, as (name,
    whether it is an account made before OS10-SEC-3 whose name a person has)."""
    return [(name, shadows) for name, own, shadows in _own_folder_accounts() if not (own and os.path.isdir(own))]


def _make_missing_own_folders() -> None:
    """At each start: an account that lands in a folder of its own gets it, so it still signs in.
    An account made before OS10-SEC-3 keeps homes/<name> unless a person has its name; then it
    lands in its own (empty) folder, its files stay where they are, and one line says so. An own
    folder made before it was handed over (_served_can_write) is handed over now."""
    from backend import config as _config

    for _name, own, _shadows in _own_folder_accounts():
        if own and os.path.isdir(own):  # made before it was handed over: SFTP could not write there
            _served_can_write(own)
    for name, shadows in own_folders_missing():
        try:
            path = make_own_folder(name, getattr(_config, "POOL_PATH", "/mnt/user"))
        except ValueError as e:
            # said once while Kiboto runs, not at every start of SFTP (each change to a person); the
            # account is refused at sign-in meanwhile, never served the whole storage
            said = f"{name}: {e}"
            if said not in _SAID:
                _SAID.add(said)
                logger.warning("[SFTP] SFTP account %s can't sign in until it has a folder: %s", name, e)
            continue
        if shadows:
            logger.warning(
                "[SFTP] a person is named %s: the SFTP account of that name now lands in %s, not in the "
                "person's private folder; its earlier files were not moved",
                name,
                path,
            )


class SFTPEngine:
    """
    Manages SFTP service configuration, user permissions, chroot environments,
    and sidecar container orchestration.
    """

    DEFAULT_CONFIG = {
        "enabled": False,
        "port": 2222,
        "allow_password_auth": True,
        "allow_pubkey_auth": True,
        "banner": "Welcome to Kiboto Secure SFTP Storage",
        "chroot_enabled": True,
    }

    def __init__(self):
        os.makedirs(SFTP_DIR, exist_ok=True)
        if not os.path.exists(SFTP_CONFIG_FILE):
            atomic_write_json(SFTP_CONFIG_FILE, self.DEFAULT_CONFIG)
        if not os.path.exists(SFTP_USERS_FILE):
            atomic_write_json(SFTP_USERS_FILE, [])
        self._proc: subprocess.Popen | None = None

    def get_config(self) -> dict[str, Any]:
        cfg = dict(self.DEFAULT_CONFIG)
        saved = read_json(SFTP_CONFIG_FILE, {})
        if isinstance(saved, dict):
            cfg.update(saved)
        return cfg

    def save_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        cfg = self.get_config()
        cfg.update(updates)
        atomic_write_json(SFTP_CONFIG_FILE, cfg)
        self._generate_sshd_config(cfg)
        return cfg

    def _generate_sshd_config(self, cfg: dict[str, Any]) -> str:
        """Generates hardened OpenSSH sshd_config with strict chroot and no shell access."""
        port = cfg.get("port", 2222)
        pw_auth = "yes" if cfg.get("allow_password_auth", True) else "no"
        pk_auth = "yes" if cfg.get("allow_pubkey_auth", True) else "no"

        content = f"""# Kiboto Secure Inbound SFTP Configuration
Port {port}
Protocol 2
HostKey {os.path.join(SFTP_DIR, "ssh_host_ed25519_key")}
HostKey {os.path.join(SFTP_DIR, "ssh_host_rsa_key")}

# Strict Subsystem isolation
Subsystem sftp internal-sftp

# Authentication
PasswordAuthentication {pw_auth}
PubkeyAuthentication {pk_auth}
ChallengeResponseAuthentication no
UsePAM yes

# Security Hardening
X11Forwarding no
AllowTcpForwarding no
AllowAgentForwarding no
PermitTunnel no
PermitUserEnvironment no

# Chroot Jail: user cannot escape /home/%u and has NO shell access
Match Group sftpusers
    ChrootDirectory /home/%u
    ForceCommand internal-sftp
    AllowTcpForwarding no
    X11Forwarding no
"""
        with open(SFTP_CONF_FILE, "w", encoding="utf-8") as f:
            f.write(content)
        return content

    @staticmethod
    def _gateway() -> str:
        """In a container the default gateway is the host, where the service may run. On a machine
        of Kiboto's own it is the home router, whose ports say nothing about this machine."""
        if runtime.managed_host():
            return ""
        try:
            with open("/proc/net/route") as f:
                for line in f:
                    fields = line.strip().split()
                    if len(fields) >= 3 and fields[1] == "00000000":
                        return socket.inet_ntoa(bytes.fromhex(fields[2])[::-1])
        except Exception:
            ignored("backend.services.sftp_engine.SFTPEngine._check_port")
        return ""

    def _check_port(self, port: int) -> bool:
        """Checks if SFTP port is actively listening locally, on host, or container gateway."""
        candidates = ["127.0.0.1"]
        gateway = self._gateway()
        if gateway and gateway not in candidates:
            candidates.append(gateway)

        # Check primary host IP
        try:
            from backend.hardware.network import get_network_topology

            primary_ip = get_network_topology().get("summary", {}).get("primary_ip")
            if primary_ip and primary_ip not in candidates:
                candidates.append(primary_ip)
        except Exception:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.connect(("1.1.1.1", 80))
                    hip = s.getsockname()[0]
                    if hip and hip not in candidates:
                        candidates.append(hip)
            except Exception:
                ignored("backend.services.sftp_engine.SFTPEngine._check_port")

        for ip in candidates:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.settimeout(0.35)
                    if s.connect_ex((ip, port)) == 0:
                        return True
            except Exception:
                continue
        return False

    def list_users(self, mask_passwords: bool = True) -> list[dict[str, Any]]:
        raw = read_json(SFTP_USERS_FILE, [])
        if not isinstance(raw, list):
            return []
        raw = self._clear_damaged_passwords(raw)
        if not mask_passwords:
            return raw
        masked = []
        for u in raw:
            item = dict(u)
            if item.get("password"):
                item["password"] = PASSWORD_MASK
            masked.append(item)
        return masked

    @staticmethod
    def _clear_damaged_passwords(raw: list[Any]) -> list[Any]:
        """An entry whose stored password is the mask has no password (SET-01).

        A delete used to save the list as it is shown, mask included, so the mask became the
        stored password of every other user. Such an entry is cleared and logged; the person
        needs a new password.
        """
        damaged = [str(u.get("username")) for u in raw if isinstance(u, dict) and u.get("password") == PASSWORD_MASK]
        if not damaged:
            return raw
        for u in raw:
            if isinstance(u, dict) and u.get("password") == PASSWORD_MASK:
                u["password"] = None
        atomic_write_json(SFTP_USERS_FILE, raw)
        logger.warning("[SFTP] the stored password of %s was damaged and has been cleared; set a new one", damaged)
        try:
            from backend.users_db import log_security_event

            log_security_event("sftp.password_cleared", "success", details={"users": damaged})
        except (ImportError, OSError, ValueError):
            ignored("backend.services.sftp_engine.SFTPEngine._clear_damaged_passwords")
        return raw

    def add_user(self, user_data: dict[str, Any]) -> dict[str, Any]:
        username = re.sub(r"[^a-zA-Z0-9_-]+", "", user_data.get("username", "").strip().lower())
        if len(username) < 2:
            raise ValueError("Username must be at least 2 alphanumeric characters.")

        users = self.list_users(mask_passwords=False)
        if any(u.get("username") == username for u in users):
            raise ValueError(f"SFTP user '{username}' already exists.")

        raw_pw = user_data.get("password")
        stored_pw = None
        if raw_pw:
            if raw_pw.startswith("$argon2"):
                stored_pw = raw_pw
            else:
                from backend.passwords import hash_password

                stored_pw = hash_password(raw_pw)

        from backend import config as _config
        from backend.fsutil import safe_serve_root
        from backend.hardware.pal import system_disk
        from backend.services.rclone_auth_proxy import sftp_share_path

        pool = getattr(_config, "POOL_PATH", "/mnt/user")
        from backend.services import share_homes

        for s in user_data.get("shares", []) or []:
            root = safe_serve_root(sftp_share_path(str(s), pool), pool)
            if root is None:
                raise ValueError(
                    f"'{s}' cannot be shared over SFTP: it is outside the shares or holds Kiboto's own data."
                )
            if share_homes.covers(root):
                raise ValueError(f"'{s}' holds people's private folders: choose a folder outside the homes folder.")
            if system_disk.new_share_problem(root):  # Kiboto OS: a folder on the system disk, as for SMB
                raise ValueError(f"'{s}': {system_disk.ON_SYSTEM_DISK[0]}")
        if not user_data.get("shares"):
            make_own_folder(username, pool)

        user_entry = {
            "username": username,
            "display_name": user_data.get("display_name", username),
            "password": stored_pw,
            "pubkey": user_data.get("pubkey"),
            "shares": user_data.get("shares", []),
            "read_only": bool(user_data.get("read_only", False)),
            "enabled": True,
            "created_at": user_data.get("created_at"),
            "own_folder": not user_data.get("shares"),  # lands in <storage>/sftp/<name> (OS10-SEC-3)
        }
        users.append(user_entry)
        atomic_write_json(SFTP_USERS_FILE, users)
        return_entry = dict(user_entry)
        if return_entry.get("password"):
            return_entry["password"] = PASSWORD_MASK
        return return_entry

    def delete_user(self, username: str) -> bool:
        # the stored list, not the one that is shown: what is written back keeps every password
        users = self.list_users(mask_passwords=False)
        filtered = [u for u in users if u.get("username") != username]
        if len(filtered) == len(users):
            return False
        atomic_write_json(SFTP_USERS_FILE, filtered)  # the route makes the servers forget it (file_sign_ins)
        return True

    def _start_sidecar(self, port: int) -> bool:
        """Starts or creates the kiboto-sftp sidecar container with host network mode."""
        sock_path = docker_sock()
        if not os.path.exists(sock_path):
            return False

        try:
            from backend.services.container_mutator import _docker_request

            # 1. Check if container already exists
            old = legacy_names.OLD_SFTP  # the sidecar made before the rebrand goes; kiboto-sftp replaces it
            if _docker_request("GET", f"/containers/{old}/json")[0] == 200:
                _docker_request("POST", f"/containers/{old}/stop?t=2")
                _docker_request("DELETE", f"/containers/{old}?force=true")
            code, c_data = _docker_request("GET", "/containers/kiboto-sftp/json")
            if code == 200:
                is_running = bool(c_data.get("State", {}).get("Running", False))
                # same port and command; an older sidecar ran rclone on the open port (SEC-34)
                current = c_data.get("Config", {}).get("Cmd", []) == _front_cmd(port) and _same_image(
                    c_data, _docker_request
                )
                if is_running and current:
                    logger.info("[SFTP] Sidecar kiboto-sftp already running on port %s", port)
                    return True

                if current:
                    code_st, _ = _docker_request("POST", "/containers/kiboto-sftp/start")
                    if code_st in (204, 200, 304):
                        logger.info(f"[SFTP] Existing sidecar kiboto-sftp started on port {port}")
                        return True

                # Port mismatch or failure: recreate cleanly
                _docker_request("POST", "/containers/kiboto-sftp/stop?t=2")
                _docker_request("DELETE", "/containers/kiboto-sftp?force=true")

            # 2. Inspect parent container for image and host volume bindings
            code_tk, tk_info = 0, {}
            for ref in runtime.own_container_refs():
                code_tk, tk_info = _docker_request("GET", f"/containers/{ref}/json")
                if code_tk == 200:
                    break
            image = product.IMAGE + ":latest"
            tk_binds = []
            if code_tk == 200:
                image = tk_info.get("Config", {}).get("Image") or image
                tk_binds = tk_info.get("HostConfig", {}).get("Binds", []) or []

            # 3. Determine host path for data directory
            host_data_dir = None
            for b in tk_binds:
                parts = b.split(":")
                if len(parts) >= 2 and parts[1] == "/app/data":
                    host_data_dir = parts[0]
                    break

            if not host_data_dir:
                for appdata in (product.HOST_APPDATA, legacy_names.OLD_HOST_APPDATA):
                    if os.path.exists(appdata + "/data"):
                        host_data_dir = appdata + "/data"
                        break
                else:
                    host_data_dir = DATA_DIR

            host_repo = os.path.dirname(host_data_dir) if host_data_dir else None

            # 4. Construct binds for the sidecar
            binds = [f"{host_data_dir}:/app/data:rw"]
            for b in tk_binds:
                if ":/mnt/user" in b or ":/mnt/storage" in b:
                    if b not in binds:
                        binds.append(b)

            if not any(":/mnt/user" in b for b in binds) and os.path.exists("/mnt/user"):
                binds.append("/mnt/user:/mnt/user:rw")
            if not any(":/mnt/storage" in b for b in binds) and os.path.exists("/mnt/storage"):
                binds.append("/mnt/storage:/mnt/storage:rw")

            if host_repo and any(
                os.path.exists(a + "/backend") for a in (product.HOST_APPDATA, legacy_names.OLD_HOST_APPDATA)
            ):
                binds.append(f"{host_repo}/backend:/app/backend:ro")

            payload = {
                "Image": image,
                # SEC-34: rclone on loopback, the front on the SFTP port refuses blocked addresses
                "Cmd": _front_cmd(port),
                "HostConfig": {
                    "NetworkMode": "host",
                    "Binds": binds,
                    "RestartPolicy": {"Name": "unless-stopped"},
                },
                "Labels": {
                    "app": "kiboto-sftp",
                    "managed-by": product.CONTAINER,
                },
            }

            code_cr, resp_cr = _docker_request("POST", "/containers/create?name=kiboto-sftp", body=payload)
            if code_cr in (201, 200):
                code_st, resp_st = _docker_request("POST", "/containers/kiboto-sftp/start")
                if code_st in (204, 200, 304):
                    logger.info("[SFTP] Sidecar container kiboto-sftp started on host port %s", port)
                    return True
                else:
                    logger.error(f"[SFTP] Failed to start sidecar container: {code_st} {resp_st}")
                    return False
            else:
                logger.error(f"[SFTP] Failed to create sidecar container: {code_cr} {resp_cr}")
                return False

        except Exception as e:
            logger.warning(f"[SFTP] Exception in _start_sidecar: {e}")
            return False

    # --- as a service of the machine (runtime.managed_host) ------------------------------------------
    @staticmethod
    def _unit(*args: str) -> tuple[int, str]:
        from backend.services.host_basics import run

        return run(list(args), timeout=30)

    def _unit_running(self) -> bool:
        return self._unit("systemctl", "is-active", UNIT)[1] == "active"

    def _start_unit(self, port: int) -> bool:
        """The front as a unit of the machine: it outlives a restart of Kiboto and comes back
        when it ends. Kiboto starts it again at its own start when SFTP is on."""
        cache_dir = os.path.join(SFTP_DIR, "cache")
        os.makedirs(cache_dir, exist_ok=True)
        if runtime.without_root():  # Kiboto OS: the host door starts it, as Kiboto's own user
            from backend import door

            return bool(door.via("sftp.start", start_unit_here, port=port))
        if self._unit_running():
            self._unit("systemctl", "stop", UNIT)
        self._unit("systemctl", "reset-failed", UNIT)
        code, said = self._unit(*unit_command(port, cache_dir))
        if code != 0:
            logger.warning("[SFTP] The SFTP service could not be started: %s", said)
        return code == 0

    def _start_subprocess(self, port: int) -> bool:
        """Starts the SFTP front and its rclone here, as a fallback (SEC-34)."""
        cache_dir = os.path.join(SFTP_DIR, "cache")
        os.makedirs(cache_dir, exist_ok=True)
        cmd = [sys.executable, FRONT_SCRIPT, str(port), cache_dir]
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            logger.info("[SFTP] Subprocess started (PID: %s) on port %s", self._proc.pid, port)
            return True
        except Exception as e:
            logger.warning(f"[SFTP] Subprocess start failed: {e}")
            return False

    def get_status(self) -> SFTPStatus:
        cfg = self.get_config()
        port = cfg.get("port", 2222)
        enabled = cfg.get("enabled", False)
        port_open = self._check_port(port)

        # Check sidecar container status if Docker socket exists
        sidecar_detected = False
        sidecar_status = "not_found"

        sock_path = docker_sock()
        # on Kiboto OS a service of the machine serves, never a helper container
        if os.path.exists(sock_path) and not runtime.without_root():
            try:
                from backend.services.container_mutator import _docker_request

                code, c_data = _docker_request("GET", "/containers/kiboto-sftp/json")
                if code == 200:
                    sidecar_detected = True
                    sidecar_status = "running" if c_data.get("State", {}).get("Running") else "stopped"
            except Exception:
                ignored("backend.services.sftp_engine.SFTPEngine.get_status")

        subprocess_running = bool(hasattr(self, "_proc") and self._proc and self._proc.poll() is None)
        if runtime.managed_host() and self._unit_running():
            sidecar_status = "running"  # a service of the machine stands where a helper container would
        running = enabled and (port_open or sidecar_status == "running" or subprocess_running)

        if not enabled:
            mode = "disabled"
        elif runtime.managed_host() and sidecar_status == "running":
            mode = "service"
        elif sidecar_status == "running":
            mode = "native_sidecar"
        elif subprocess_running:
            mode = "subprocess"  # Kiboto's own server answers on the port: not the host's
        elif port_open:
            mode = "host_sshd"
        else:
            mode = "configured"

        # Primary host IP heuristic
        host_ip = "127.0.0.1"
        try:
            from backend.hardware.network import get_network_topology

            host_ip = get_network_topology().get("summary", {}).get("primary_ip") or "127.0.0.1"
        except Exception:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.connect(("1.1.1.1", 80))
                    host_ip = s.getsockname()[0]
            except Exception:
                ignored("backend.services.sftp_engine.SFTPEngine.get_status")

        users = self.list_users()
        sample_user = users[0]["username"] if users else "username"
        quick_connect = f"sftp -P {port} {sample_user}@{host_ip}"

        # Total shares accessible across all SFTP users
        shares_set = set()
        for u in users:
            for s in u.get("shares", []):
                shares_set.add(s)

        return SFTPStatus(
            running=running,
            mode=mode,
            port=port,
            port_open=port_open,
            shares_count=len(shares_set),
            users_count=len(users),
            sidecar_detected=sidecar_detected,
            sidecar_status=sidecar_status,
            config_path=SFTP_CONFIG_FILE,
            quick_connect=quick_connect,
        )

    def _start(self) -> SFTPStatus:
        cfg = self.save_config({"enabled": True})
        port = cfg.get("port", 2222)
        logger.info(f"[SFTP] Starting SFTP service on port {port}...")
        _make_missing_own_folders()

        # 1. Try Docker sidecar first if Docker socket exists
        started_sidecar = False
        sock_path = docker_sock()
        if runtime.managed_host():  # the machine is Kiboto's: a service of its own, not a container
            started_sidecar = self._start_unit(port)
        elif os.path.exists(sock_path):
            try:
                started_sidecar = self._start_sidecar(port)
            except Exception as e:
                logger.warning(f"[SFTP] Could not start sidecar container: {e}")

        # 2. Fallback to subprocess if sidecar did not start and port is not listening
        if not started_sidecar and not self._check_port(port):
            try:
                self._start_subprocess(port)
            except Exception as e:
                logger.warning(f"[SFTP] Could not start fallback subprocess: {e}")

        # 3. Wait up to 2.5s for service to listen on port
        for _ in range(12):
            if self._check_port(port):
                break
            time.sleep(0.2)

        return self.get_status()

    def shutdown(self) -> None:
        """Kiboto is stopping: only the server running inside this process goes with it. The setting
        stays as it is, and a helper container or a service of the machine keeps serving."""
        if hasattr(self, "_proc") and self._proc:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2)
            except (OSError, subprocess.SubprocessError):
                self._proc.kill()
            self._proc = None

    def resume(self) -> bool:
        """At Kiboto's start: SFTP that is on is serving again (a machine that restarted has lost
        its service; the fallback process went with the Kiboto before)."""
        cfg = self.get_config()
        if not cfg.get("enabled") or self._check_port(int(cfg.get("port", 2222))):
            return False
        if _writes_frozen():  # stays stopped until the guard's freeze is lifted
            return False
        self.start()
        return True

    def _stop(self) -> SFTPStatus:
        self.save_config({"enabled": False})
        return self._halt()

    def pause(self) -> bool:
        """Stops serving while the setting stays on (the ransomware guard froze writes: SFTP has no
        read-only mode, so it stops until the freeze is lifted, then resume() starts it)."""
        with self._switch:
            if not self.get_config().get("enabled"):
                return False
            self._halt()
            return True

    def _halt(self) -> SFTPStatus:
        logger.info("[SFTP] Stopping SFTP service...")
        from backend import runtime

        if runtime.without_root():
            from backend import door

            door.via("sftp.stop", stop_unit_here)
        elif runtime.managed_host():
            self._unit("systemctl", "stop", UNIT)

        # 1. Stop Docker sidecar if Docker socket exists
        sock_path = docker_sock()
        if os.path.exists(sock_path):
            try:
                from backend.services.container_mutator import _docker_request

                for name in ("kiboto-sftp", legacy_names.OLD_SFTP):  # one made before the rebrand, too
                    code, _ = _docker_request("GET", f"/containers/{name}/json")
                    if code == 200:
                        _docker_request("POST", f"/containers/{name}/stop?t=2")
            except Exception as e:
                logger.warning("[SFTP] Failed to stop sidecar: %s", e)

        # 2. Terminate subprocess if active
        if hasattr(self, "_proc") and self._proc:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    ignored("backend.services.sftp_engine.SFTPEngine.stop")
            self._proc = None

        time.sleep(0.3)
        return self.get_status()

    _switch = threading.RLock()  # start, stop and forgetting sign-ins, one at a time

    def start(self) -> SFTPStatus:
        with self._switch:
            return self._start()

    def stop(self) -> SFTPStatus:
        with self._switch:
            return self._stop()

    def forget_sign_ins(self) -> bool:
        """rclone keeps a sign-in for minutes, keyed on the name: a server that is on starts again,
        which forgets them (file_sign_ins). Its setting stays, and turning it on or off waits for
        this, so it never comes back on after someone turned it off."""
        with self._switch:
            if not self.get_config().get("enabled") or not self.get_status().running:
                return False
            self._stop()
            self._start()
            return True

    def restart(self) -> SFTPStatus:
        self.stop()
        return self.start()


def _writes_frozen() -> bool:
    """The guard's saved state, read here so this module needs nothing from the guard."""
    from backend.fsutil import read_json

    state = read_json(os.path.join(DATA_DIR, "ransomware_guard.json"), {}) or {}
    return bool(isinstance(state, dict) and state.get("frozen"))


_SFTP_ENGINE: SFTPEngine | None = None


def get_sftp_engine() -> SFTPEngine:
    global _SFTP_ENGINE
    if _SFTP_ENGINE is None:
        _SFTP_ENGINE = SFTPEngine()
    return _SFTP_ENGINE


def _holds_name(name: str) -> str:
    """users_db's name check: a new person may not take an SFTP account's name (OS10-SEC-3)."""
    raw = read_json(SFTP_USERS_FILE, [])
    taken = isinstance(raw, list) and any(
        isinstance(u, dict) and str(u.get("username") or "").strip().lower() == name for u in raw
    )
    return "An SFTP account already has that name. Choose another, or delete the SFTP account first." if taken else ""


_users_db.on_name_check(_holds_name)
