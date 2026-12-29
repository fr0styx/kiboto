"""
Kiboto - Universal WebDAV Engine
Runs rclone's WebDAV server on a loopback port; clients reach it through Kiboto, on the
WebDAV port (8084) and on the web app's /webdav path, so IP blocks apply there (SEC-34).
"""

import ipaddress
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from typing import Any, Optional

import backend.config as config
from backend.fsutil import atomic_write_json, json_locked, protected_rclone_excludes, read_json, resolve_within

logger = logging.getLogger("Kiboto.WebDAV")


def ensure_fuse_device() -> bool:
    """Ensure /dev/fuse is available in the container for FUSE operations."""
    if os.path.exists("/dev/fuse") and os.access("/dev/fuse", os.R_OK | os.W_OK):
        return True
    if os.path.exists("/host/dev/fuse"):
        try:
            if os.path.exists("/dev/fuse"):
                os.remove("/dev/fuse")
            os.symlink("/host/dev/fuse", "/dev/fuse")
            logger.info("Symlinked /host/dev/fuse to /dev/fuse successfully.")
            return True
        except OSError as e:
            logger.warning(f"Could not symlink /host/dev/fuse to /dev/fuse: {e}")
    return False


def gate() -> Any:
    """How the WebDAV front reaches the rest of Kiboto (backend.services.webdav_front.Gate):
    looked up on each call, so a test can stand in for any of them."""
    from backend import auth
    from backend.incoming import Incoming
    from backend.services import home_address, ip_block, login_lockout, ransomware_guard, webdav_activity
    from backend.services.webdav_front import Gate

    return Gate(
        client_ip=lambda request: auth.client_ip(request),
        blocked=lambda ip: ip_block.is_blocked(ip),
        failed=lambda ip: ip_block.record_auth_failure(ip, "WebDAV"),
        observe=lambda *a, **k: ransomware_guard.get_guard().observe(*a, **k),
        changed=lambda **k: webdav_activity.changed(**k),  # the activity log (share_activity)
        before=lambda *a: webdav_activity.before(*a),
        # one budget per account, every door's; a lock from outside doesn't hold at home (OS10-SEC-10)
        wait=lambda name, from_home=False: login_lockout.door_wait(name, from_home=from_home),
        user_failed=_wrong_password,
        home=lambda request: home_address.request_from_home(request, auth.client_ip(request)),
        around=Incoming,  # whether another device sends files now (a restart at night waits)
    )


def _wrong_password(name: str, from_home: bool | None = None) -> None:
    """A wrong WebDAV password for `name`, counted where the other doors count it (login_lockout)."""
    from backend.services import login_lockout
    from backend.users_db import get_user_by_username

    login_lockout.door_failure(name, bool(get_user_by_username(name)), from_home=from_home)


def _serves_files() -> bool:
    """Whether the shared folders are Kiboto's own to make (not Unraid's or another host's)."""
    from backend.hardware.pal_storage import get_storage_platform

    try:
        plat = get_storage_platform()
        if not hasattr(plat, "get_capabilities"):
            return False
        return bool(plat.get_capabilities().can_manage_shares)
    except (OSError, RuntimeError, ValueError):
        return False


def _listen_address() -> str:
    """Only the administrator's IPv4 listener address. Never fall back to a wider bind."""
    address = ipaddress.IPv4Address(config.WEBDAV_BIND_ADDRESS)
    if address.is_multicast or int(address) == 0xFFFFFFFF:
        raise ValueError("WebDAV needs a local address")
    return str(address)


class WebdavEngine:
    """Orchestrates the rclone WebDAV server process and lifecycle."""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._started_at: float | None = None
        self._last_error: str | None = None
        from backend.services.webdav_front import Front

        self._front = Front()
        self.ensure_config_defaults()

    def get_default_config(self) -> dict[str, Any]:
        root = config.POOL_PATH if os.path.exists(config.POOL_PATH) else "/mnt/user"
        return {
            "enabled": False,  # opt-in: exposes every share over the network (SEC-02)
            "port": config.WEBDAV_PORT,
            "root_path": root,
            "read_only": False,
            "username": "admin",
            "password": "",  # dedicated password for the no-proxy fallback mode only
            "auth_enabled": True,  # always: WebDAV never serves files without a sign-in (SEC-1)
        }

    @staticmethod
    def safe_root(root: Any) -> str | None:
        """The canonical folder if it is inside a browse root and not an app folder, else None."""
        from backend.services.path_access import ALLOWED_BROWSE_ROOTS

        return resolve_within(str(root or "").strip(), ALLOWED_BROWSE_ROOTS)

    def ensure_config_defaults(self):
        cfg_file = config.WEBDAV_CONFIG_FILE
        if not os.path.exists(cfg_file):
            cfg = self.get_default_config()
            try:
                os.makedirs(os.path.dirname(cfg_file), exist_ok=True)
                atomic_write_json(cfg_file, cfg)
            except OSError as e:
                logger.warning(f"Failed to initialize webdav config: {e}")
            return
        # Settings saved by older versions may turn sign-in off or serve any folder (SEC-1)
        stored = read_json(cfg_file, {})
        if not isinstance(stored, dict):
            return
        fixed = []
        if stored.get("auth_enabled") is False:
            fixed.append("sign-in turned back on")
        if "root_path" in stored and not self.safe_root(stored.get("root_path")):
            fixed.append("shared folder reset to the storage pool")
        if fixed:
            try:
                atomic_write_json(cfg_file, self.load_config())
            except OSError as e:
                logger.warning(f"Failed to update webdav config: {e}")
            logger.warning("[WEBDAV] Unsafe settings from an older version fixed: %s", ", ".join(fixed))
            try:
                from backend.state import add_event, event_text

                add_event(
                    "warning",
                    "WebDAV settings fixed",
                    "WebDAV settings were made safe: " + "; ".join(fixed) + ".",
                    event_text("webdav_fixed", changes="; ".join(fixed)),
                )
            except Exception:
                logger.debug("webdav_engine: could not record the settings event", exc_info=True)

    def load_config(self) -> dict[str, Any]:
        defaults = self.get_default_config()
        stored = read_json(config.WEBDAV_CONFIG_FILE, {})
        if not isinstance(stored, dict):
            stored = {}
        merged = {**defaults, **stored}
        # Keep port normalized
        try:
            merged["port"] = int(merged.get("port", config.WEBDAV_PORT))
        except (ValueError, TypeError):
            merged["port"] = config.WEBDAV_PORT
        merged["auth_enabled"] = True
        if not self.safe_root(merged.get("root_path")):
            merged["root_path"] = defaults["root_path"]
        return merged

    @json_locked(lambda self, *a, **k: config.WEBDAV_CONFIG_FILE)
    def save_config(self, new_cfg: dict[str, Any]) -> dict[str, Any]:
        """Saves settings. Raises ValueError for a shared folder outside the browse roots."""
        if "root_path" in new_cfg:
            real = self.safe_root(new_cfg.get("root_path"))
            if not real:
                raise ValueError("Choose a folder inside the storage pool for WebDAV.")
            new_cfg = {**new_cfg, "root_path": real}
        with self._lock:
            current = self.load_config()
            for k in ["enabled", "port", "root_path", "read_only", "username", "password"]:
                if k in new_cfg:
                    current[k] = new_cfg[k]
            try:
                os.makedirs(os.path.dirname(config.WEBDAV_CONFIG_FILE), exist_ok=True)
                atomic_write_json(config.WEBDAV_CONFIG_FILE, current)
            except OSError as e:
                logger.error(f"Failed to save webdav config: {e}")
                raise
            return current

    def is_running(self) -> bool:
        if self._proc is not None:
            if self._proc.poll() is None:
                return True
            else:
                self._proc = None
                self._started_at = None
        return False

    def _start(self) -> dict[str, Any]:
        """Starts the rclone serve webdav background process."""
        with self._lock:
            if self.is_running():
                return self.get_status()

            cfg = self.load_config()
            # Restart and config changes can reach here even when the service is off.
            if cfg.get("enabled") is not True:
                self._last_error = None
                return self.get_status()
            try:
                host = _listen_address()
            except ValueError:
                self._last_error = "Invalid WEBDAV_BIND_ADDRESS. Use a local IPv4 address."
                logger.error("[WEBDAV] %s", self._last_error)
                return self.get_status()

            ensure_fuse_device()

            from backend import rclone_bin as own_rclone

            rclone_bin = shutil.which(own_rclone.path())  # Kiboto's own rclone (SFTP-1)
            if not rclone_bin:
                msg = "rclone binary not found in container PATH."
                logger.error(f"[WEBDAV] {msg}")
                self._last_error = msg
                return self.get_status()

            port = int(cfg.get("port", config.WEBDAV_PORT))
            from backend.services.webdav_front import SERVE_CACHE_FLAGS, auth_proxy_command, internal_port

            internal = internal_port(port)
            root = str(cfg.get("root_path", config.POOL_PATH))

            if not os.path.exists(root):
                try:
                    os.makedirs(root, exist_ok=True)
                except OSError as e:
                    logger.warning(f"[WEBDAV] Could not create root path {root}: {e}")

            proxy_script = os.path.join(os.path.dirname(__file__), "rclone_auth_proxy.py")
            proc_env = None
            if os.path.exists(proxy_script):
                from backend.services.webdav_front import front_env

                proc_env = {**os.environ, **front_env()}  # sign-ins only through the front (OS10-SEC-17)
                cmd = [
                    rclone_bin,
                    "serve",
                    "webdav",
                    "--addr",
                    f"127.0.0.1:{internal}",
                    *SERVE_CACHE_FLAGS,
                    "--auth-proxy",
                    auth_proxy_command(proxy_script),
                ]
            else:
                cmd = [
                    rclone_bin,
                    "serve",
                    "webdav",
                    root,
                    "--addr",
                    f"127.0.0.1:{internal}",
                    *SERVE_CACHE_FLAGS,
                ]
                username = cfg.get("username", "admin") or "admin"
                password = str(cfg.get("password") or "")
                if len(password) < 8 or password.lower() == "admin":
                    self._last_error = "WebDAV needs a dedicated password of at least 8 characters."
                    logger.error(f"[WEBDAV] Not starting: {self._last_error}")
                    return self.get_status()
                # given to rclone through its environment, never on the command line (SEC-12)
                proc_env = {**os.environ, "RCLONE_USER": username, "RCLONE_PASS": password}

            from backend import encrypted_places

            # the app's own folders stay hidden whatever a user's root is (SEC-3), and so does every
            # shared folder encrypted as a whole: one serve answers everyone (decision 4)
            serve_root = config.POOL_PATH if os.path.exists(proxy_script) else root
            cmd += protected_rclone_excludes(serve_root, encrypted_places.roots())
            if proc_env is not None and os.path.exists(proxy_script):
                from backend.services import share_homes

                # the homes inside a pool hidden from everyone: an administrator keeps that pool
                hidden, hidden_env = share_homes.hidden_homes(config.POOL_PATH)
                cmd += hidden
                proc_env.update(hidden_env)
            from backend.services.ransomware_guard import writes_frozen

            if cfg.get("read_only") or writes_frozen():
                cmd.append("--read-only")

            logger.info("[WEBDAV] Launching: %s ... (proxy=%s)", " ".join(cmd[:5]), os.path.exists(proxy_script))
            from backend import owned

            served = config.POOL_PATH if os.path.exists(proxy_script) else root
            how = owned.for_helper(served, _serves_files())  # what it makes can be changed over SMB too
            try:
                self._proc = subprocess.Popen(
                    cmd,
                    env=proc_env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    umask=how["umask"],
                    group=how.get("group"),
                )
                self._started_at = time.time()
                self._last_error = None

                # Wait briefly to detect rapid crash / port conflict
                time.sleep(0.4)
                if self._proc.poll() is not None:
                    _, err = self._proc.communicate(timeout=1.0)
                    self._last_error = err.strip() if err else f"Exited with code {self._proc.returncode}"
                    logger.error(f"[WEBDAV] Failed to start daemon: {self._last_error}")
                    self._proc = None
                    self._started_at = None
                else:
                    self._start_front(port, internal, host)
            except Exception as e:
                logger.error(f"[WEBDAV] Exception launching daemon: {e}")
                self._last_error = str(e)
                self._proc = None
                self._started_at = None

            return self.get_status()

    def _start_front(self, port: int, internal: int, host: str) -> None:
        """Kiboto answers on the WebDAV port; without it rclone can't be reached, so it stops."""
        try:
            self._front.start(port, internal, gate(), host=host)
            logger.info("[WEBDAV] Running on port %s (rclone PID %s)", port, self._proc.pid if self._proc else None)
        except OSError as e:
            self._last_error = f"Cannot listen on {host}:{port}: {e}"
            logger.error("[WEBDAV] %s", self._last_error)
            if self._proc is not None:
                self._proc.terminate()
                self._proc = None
                self._started_at = None

    def internal_port(self) -> int:
        """Where rclone listens: a loopback port only Kiboto forwards to."""
        from backend.services.webdav_front import internal_port

        return internal_port(int(self.load_config().get("port", config.WEBDAV_PORT)))

    def _stop(self) -> dict[str, Any]:
        """Stops the rclone serve webdav background process."""
        with self._lock:
            self._front.stop()
            if self._proc is not None:
                pid = self._proc.pid
                logger.info("[WEBDAV] Stopping daemon (PID: %s)...", pid)
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    logger.warning(f"[WEBDAV] Daemon PID {pid} didn't exit in 3s; killing with SIGKILL")
                    self._proc.kill()
                    self._proc.wait()
                self._proc = None
                self._started_at = None
            return self.get_status()

    _switch = threading.RLock()  # start, stop and forgetting sign-ins, one at a time

    def start(self) -> dict[str, Any]:
        with self._switch:
            return self._start()

    def stop(self) -> dict[str, Any]:
        with self._switch:
            return self._stop()

    def forget_sign_ins(self) -> bool:
        """rclone keeps a sign-in for minutes, keyed on the name: a server that is on starts again,
        which forgets them (file_sign_ins). Its setting stays, and turning it on or off waits for
        this, so it never comes back on after someone turned it off."""
        with self._switch:
            if not self.load_config().get("enabled") or not self.is_running():
                return False
            self._stop()
            self._start()
            return True

    def restart(self) -> dict[str, Any]:
        self.stop()
        return self.start()

    def start_if_enabled(self):
        cfg = self.load_config()
        if cfg.get("enabled", False):
            self.start()

    def get_status(self) -> dict[str, Any]:
        cfg = self.load_config()
        running = self.is_running()
        port = int(cfg.get("port", config.WEBDAV_PORT))
        from backend.hardware.network import read_ip

        try:
            host_ip = _listen_address()
        except ValueError:
            host_ip = "127.0.0.1"
        if host_ip == "0.0.0.0":
            host_ip = read_ip() or "127.0.0.1"
        username = cfg.get("username", "admin")

        direct_url = f"http://{host_ip}:{port}/"
        proxy_url = "/webdav/"

        return {
            "enabled": cfg.get("enabled") is True,
            "running": running,
            "pid": self._proc.pid if running and self._proc else None,
            "uptime_seconds": round(time.time() - self._started_at, 1) if running and self._started_at else None,
            "port": port,
            "root_path": cfg.get("root_path", config.POOL_PATH),
            "read_only": bool(cfg.get("read_only", False)),
            "username": username,
            "auth_enabled": True,
            "direct_url": direct_url,
            "proxy_url": proxy_url,
            "last_error": self._last_error,
            "quick_connect": {
                "macos": f"open 'http://{username}@{host_ip}:{port}/'",
                "windows": f"net use Z: http://{host_ip}:{port}/ /user:{username}",
                "ios": direct_url,
                "linux": f"gio mount dav://{username}@{host_ip}:{port}/",
            },
        }


# Global singleton instance
_webdav_engine: WebdavEngine | None = None


def get_webdav_engine() -> WebdavEngine:
    global _webdav_engine
    if _webdav_engine is None:
        _webdav_engine = WebdavEngine()
    return _webdav_engine
