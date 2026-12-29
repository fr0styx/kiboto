"""
Kiboto - NFS Engine
Manages production-grade Network File System (NFSv3 / NFSv4) exports for Generic Linux.
Supports root squash control (root_squash, all_squash; never no_root_squash, see made_safe),
custom anonuid / anongid mapping for Kubernetes PersistentVolumeClaims (PostgreSQL / MySQL pods),
and atomic exports configuration reloading.
"""

import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import time
from collections.abc import Callable
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator

from backend import door, legacy_names
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_data_file
from backend.ignored_errors import ignored

NFS_DIR = os.path.join(DATA_DIR, "nfs")
NFS_EXPORTS_FILE = os.path.join(NFS_DIR, "exports.json")
SYSTEM_EXPORTS_D_DIR = "/etc/exports.d"
SYSTEM_EXPORTS_FILE = "/etc/exports"
EXPORTS_D_FILE = os.path.join(SYSTEM_EXPORTS_D_DIR, "kiboto.exports")


def can_serve() -> bool:
    """True when this system has the tool that hands exports to an NFS server. Kiboto's container
    has none, so there an export is only a saved setting and nothing serves it."""
    return shutil.which("exportfs") is not None


_NFS_CTRL = re.compile(r"[\x00-\x1f\x7f]")
_NFS_UNSAFE = re.compile(r'[\x00-\x1f\x7f"]')
_NFS_CLIENT_RE = re.compile(r"[A-Za-z0-9.*?:/\[\]_-]{1,255}")


def home_network() -> str:
    """This NAS's own IPv4 network as a /24 (e.g. 192.168.1.0/24); "127.0.0.1" when unknown."""
    try:
        from backend.hardware.net.topology import read_ip

        ip = str(read_ip() or "")
    except Exception:
        ip = ""
    parts = ip.split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts) and not ip.startswith("127."):
        return ".".join(parts[:3]) + ".0/24"
    return "127.0.0.1"


# The shared folders belong to the file server's user (nobody:users, see backend/owned.py). An NFS
# client writes as its own user number, which owns nothing there, so a new export maps every
# client to that user, as SMB writes; the other choices stay for those who need them.
FILE_SERVER_UID, FILE_SERVER_GID = 65534, 100


# An NFS client never acts as root, or as a system account, on the storage (Samba refuses the same:
# samba_trusted.py): no_root_squash is refused, and so is an anonymous user or group number below
# 1000 other than the file server's own (nobody:users). Exports saved before are made safe.
SAFE_ID_FLOOR = 1000
UNSAFE_SAID = (
    "NFS clients may not act as root or as a system account. Choose root_squash or all_squash, and "
    "user and group numbers from 1000 (or the file server's own, 65534 and 100)."
)


def unsafe(squash: str, anonuid: int, anongid: int) -> list[str]:
    """What in these NFS settings would let a client act as root or a system account."""
    bad = ["no_root_squash"] if squash == "no_root_squash" else []
    if int(anonuid) < SAFE_ID_FLOOR and int(anonuid) != FILE_SERVER_UID:
        bad.append(f"anonuid={anonuid}")
    if int(anongid) < SAFE_ID_FLOOR and int(anongid) != FILE_SERVER_GID:
        bad.append(f"anongid={anongid}")
    return bad


def refuse_unsafe(squash: str, anonuid: int, anongid: int) -> None:
    """SaidError (a ValueError) when the settings would let a client act as root."""
    if unsafe(squash, anonuid, anongid):
        from backend.errors import SaidError

        raise SaidError(UNSAFE_SAID, "nfs_unsafe")


class NfsExportRule(BaseModel):
    name: str = Field(..., description="Unique identifier or share name")
    path: str = Field(..., description="Filesystem directory path to export")
    clients: str = Field(default="*", description="Allowed client hosts, subnets (CIDR), or wildcard (*)")
    permission: str = Field(default="rw", description="'rw' (read-write) or 'ro' (read-only)")
    squash: str = Field(
        default="all_squash",
        description="Root squash policy: 'root_squash' or 'all_squash' ('no_root_squash' is refused)",
    )
    anonuid: int = Field(default=FILE_SERVER_UID, description="UID squashed clients write as (the file server's user)")
    anongid: int = Field(default=FILE_SERVER_GID, description="GID squashed clients write as (the file server's group)")
    sync_mode: str = Field(default="sync", description="'sync' (safe ACID persistence) or 'async' (maximum throughput)")
    no_subtree_check: bool = Field(
        default=True, description="Disable subtree checking for improved reliability and speed"
    )
    insecure: bool = Field(
        default=False, description="Permit NFS clients connecting on unprivileged ports > 1024 (macOS / K8s)"
    )
    fsid: int | None = Field(default=None, description="Optional unique numeric filesystem identifier for NFSv4")
    comment: str = Field(default="", description="Human-readable description")
    created_at: float = Field(default_factory=time.time)

    refuse_unsafe = staticmethod(refuse_unsafe)  # for the storage adapter, which can't import services

    @staticmethod
    def refuse_new_path(path: str) -> None:
        """For the storage adapter: SaidError when a new export would hold private folders."""
        from backend.services.share_homes import refuse_new_nfs

        refuse_new_nfs(path)

    # Every field ends up in exports(5) syntax, where a line break starts a new export.
    @field_validator("path")
    @classmethod
    def _plain_path(cls, v: str) -> str:
        if not v.startswith("/") or _NFS_UNSAFE.search(v):
            raise ValueError("NFS export path must be an absolute path without quotes or control characters")
        return v

    @field_validator("clients")
    @classmethod
    def _one_client(cls, v: str) -> str:
        v = (v or "").strip() or "*"
        if not _NFS_CLIENT_RE.fullmatch(v):
            raise ValueError("NFS clients must be one host, subnet (CIDR) or '*'")
        return v

    @field_validator("permission")
    @classmethod
    def _permission(cls, v: str) -> str:
        if v not in ("rw", "ro"):
            raise ValueError("NFS permission must be rw or ro")
        return v

    @field_validator("squash")
    @classmethod
    def _squash(cls, v: str) -> str:
        if v not in ("no_root_squash", "root_squash", "all_squash"):
            raise ValueError("NFS squash must be no_root_squash, root_squash or all_squash")
        return v

    @field_validator("sync_mode")
    @classmethod
    def _sync_mode(cls, v: str) -> str:
        if v not in ("sync", "async"):
            raise ValueError("NFS sync mode must be sync or async")
        return v

    @field_validator("comment")
    @classmethod
    def _one_line_comment(cls, v: str) -> str:
        return " ".join(_NFS_CTRL.sub(" ", v or "").split())


def made_safe(rule: NfsExportRule) -> tuple[NfsExportRule, list[str]]:
    """The rule as it may be served, and what was changed: no_root_squash becomes root_squash, a
    system user or group number the file server's own (nobody:users)."""
    bad = unsafe(rule.squash, rule.anonuid, rule.anongid)
    if not bad:
        return rule, []
    fixed: dict[str, Any] = {}
    if rule.squash == "no_root_squash":
        fixed["squash"] = "root_squash"
    if any(b.startswith("anonuid=") for b in bad):
        fixed["anonuid"] = FILE_SERVER_UID
    if any(b.startswith("anongid=") for b in bad):
        fixed["anongid"] = FILE_SERVER_GID
    return rule.model_copy(update=fixed), bad


def _tell_made_safe(changed: dict[str, list[str]]) -> None:
    """The web process, once: which exports were made safe, in the notifications and the security log."""
    from backend.services.notifications import alert_text, send_notification
    from backend.users_db import log_security_event

    names = ", ".join(sorted(changed))
    logger.warning("[NFS] Exports made safe (no root for NFS clients): %s", changed)
    try:
        log_security_event("nfs.exports_made_safe", "warning", actor_username="system", details={"exports": changed})
    except (OSError, ValueError, sqlite3.Error) as e:  # the notification below still says it
        logger.warning("[NFS] The security log did not take it: %s", e)
    send_notification(
        title="NFS shares changed for safety",
        message=f"NFS clients could act as root on: {names}. They now use root_squash and the file server's user.",
        level="warning",
        event_type="security",
        dedup_key=f"nfs-made-safe:{names}",
        text=alert_text("nfs_made_safe", names=names),
    )


class NfsStatus(BaseModel):
    running: bool
    port_2049_open: bool
    exports_count: int
    exports_file: str
    kernel_nfs_supported: bool
    served: bool = True  # False: this install has no NFS server tools, so nothing serves the exports


class NfsEngine:
    """
    Manages NFS kernel server export lifecycle, /etc/exports.d persistence,
    and granular UID/GID security configurations for containerized and clustered workloads.
    """

    def __init__(self, exports_d_path: str | None = None):
        if not door.inside():  # the root service only reads the rules: the folder is the web process's
            os.makedirs(NFS_DIR, exist_ok=True)
        self._exports_d_file = exports_d_path or EXPORTS_D_FILE
        self._exports: dict[str, NfsExportRule] = {}
        self._load_exports()

    def _load_exports(self) -> None:
        """Loads configured exports from JSON persistent storage."""
        self._read_failed = False
        folder, name = os.path.split(NFS_EXPORTS_FILE)
        rel = os.path.join(os.path.basename(folder), name)
        try:
            raw = read_data_file(os.path.dirname(folder), rel, 16 * 1024 * 1024)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            self._read_failed = True
            logger.error("[NFS] Cannot read saved exports: %s", e)
            return
        try:
            data = json.loads(raw)
            if not isinstance(data, list):
                raise ValueError("Invalid list of exports")
            rules = [NfsExportRule(**item) for item in data]
        except (TypeError, ValueError) as e:
            self._read_failed = True
            logger.error("[NFS] Cannot load saved exports (%s)", type(e).__name__)
            return
        self._exports = {rule.name: rule for rule in rules}
        self._make_saved_rules_safe()

    def _make_saved_rules_safe(self) -> None:
        """Rules saved before that let a client act as root are switched to safe values. The web
        process saves them and tells it once; the door (root) only serves them safe and logs it,
        and never writes into the web process's folder."""
        changed: dict[str, list[str]] = {}
        for name, rule in list(self._exports.items()):
            safe, bad = made_safe(rule)
            if bad:
                self._exports[name], changed[name] = safe, bad
        if not changed:
            return
        if door.inside():
            logger.warning("[Door] NFS exports served safe (no root for NFS clients): %s", changed)
            return
        self._save_exports()
        # the kernel goes on serving what the older rules wrote to /etc/exports.d until they are
        # applied again: serve the safe ones now, or the notice below says what the machine doesn't do
        if not self.apply_exports():
            logger.warning("[NFS] The safe exports were saved but not served yet: %s", sorted(changed))
        try:
            _tell_made_safe(changed)
        except (OSError, ValueError, RuntimeError) as e:  # the exports are safe either way
            logger.warning("[NFS] Telling about the exports made safe failed: %s", e)

    def _save_exports(self) -> None:
        """Persists configured exports to JSON storage."""
        self._require_read()
        try:
            atomic_write_json(NFS_EXPORTS_FILE, [rule.model_dump() for rule in self._exports.values()], indent=2)
        except Exception as e:
            logger.error(f"[NFS] Failed writing {NFS_EXPORTS_FILE}: {e}")

    def _require_read(self) -> None:
        if self._read_failed:
            raise RuntimeError("The saved NFS rules could not be read. They have been left unchanged.")

    def list_exports(self) -> list[NfsExportRule]:
        """Returns all configured NFS export rules."""
        return list(self._exports.values())

    def get_export(self, name: str) -> NfsExportRule | None:
        """Retrieves a single export rule by name."""
        return self._exports.get(name)

    def add_or_update_export(self, rule: NfsExportRule) -> None:
        """Adds or updates an export rule and applies changes to host exportfs. SaidError for
        settings that would let a client act as root, or newly reach into private folders."""
        self._require_read()
        refuse_unsafe(rule.squash, rule.anonuid, rule.anongid)
        from backend.services import encrypted_share_state, share_homes

        encrypted_share_state.refuse_nfs(rule.path)  # an encrypted shared folder on gocryptfs: SMB only

        share_homes.refuse_nfs(rule, self._exports.get(rule.name), (FILE_SERVER_UID, FILE_SERVER_GID))  # FM-25a
        self._exports[rule.name] = rule
        self._save_exports()
        self.apply_exports()

    def remove_export(self, name: str) -> bool:
        """Removes an export rule by name and reloads exportfs."""
        self._require_read()
        if name in self._exports:
            del self._exports[name]
            self._save_exports()
            self.apply_exports()
            return True
        return False

    def generate_export_options(self, rule: NfsExportRule) -> str:
        """
        Builds the options string for /etc/exports entry according to RFC & Linux NFS kernel semantics.
        e.g. rw,sync,root_squash,anonuid=1000,anongid=1000,no_subtree_check,insecure
        """
        from backend.services.ransomware_guard import writes_frozen

        rule, _ = made_safe(rule)  # whatever the rules file says, a client never acts as root here
        opts = ["ro" if writes_frozen() else rule.permission]  # read-only while frozen (SEC-6)

        if rule.sync_mode == "async":
            opts.append("async")
        else:
            opts.append("sync")

        # Squash policy (never no_root_squash: made_safe)
        opts.append("all_squash" if rule.squash == "all_squash" else "root_squash")

        # Anonymous UID/GID mapping (critical for K8s PVCs & root squashing)
        opts.append(f"anonuid={rule.anonuid}")
        opts.append(f"anongid={rule.anongid}")

        if rule.no_subtree_check:
            opts.append("no_subtree_check")
        else:
            opts.append("subtree_check")

        if rule.insecure:
            opts.append("insecure")

        if rule.fsid is not None:
            opts.append(f"fsid={rule.fsid}")

        return ",".join(opts)

    def generate_export_line(self, rule: NfsExportRule, path: str = "") -> str:
        """
        Generates a standard exports(5) line:
        "/path/on/disk" client(opts)
        """
        opts = self.generate_export_options(rule)
        clients = rule.clients.strip() or "*"
        return f'"{path or rule.path}" {clients}({opts})'

    def generate_exports_file_content(self, inside_storage_only: bool = False) -> str:
        """Generates full /etc/exports.d/kiboto.exports content. With inside_storage_only (the host
        door), a rule for a folder outside the storage roots, or for Kiboto's own data, is left out
        whatever the rules file says."""
        lines = [
            "# ==============================================================================",
            "# Kiboto - Auto-Generated NFS Export Rules",
            "# DO NOT EDIT DIRECTLY - Managed via Kiboto PAL Storage Subsystem",
            f"# Last Generated: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}",
            "# ==============================================================================",
            "",
        ]

        from backend.services.encrypted_share_state import is_whole_share

        shut = _locked_test()
        for rule in self._exports.values():
            if shut(rule.path):  # an encrypted folder that is locked: not exported until it is open
                logger.info("[NFS] %s is not exported while its encrypted folder is locked", rule.path)
                continue
            path = held_path(rule.path) if inside_storage_only else rule.path
            if not path:
                logger.warning(
                    "[NFS] %s is not exported: it is outside the storage folders or a link leads there", rule.path
                )
                continue
            if is_whole_share(path):  # nfsd re-exporting gocryptfs gives stale handles; locked, it is empty
                logger.warning("[NFS] %s is not exported: it is an encrypted shared folder", rule.path)
                continue
            if rule.comment:
                lines.append(f"# {rule.comment}")
            lines.append(self.generate_export_line(rule, path))
            lines.append("")

        return "\n".join(lines)

    def _folders_to_file_server(self, inside_storage_only: bool = False) -> None:
        """On Kiboto's own file server, a writable export whose clients all write as the file
        server's user gets its folder handed to that user, as the SMB side does: a share exported
        over NFS only kept a folder of root's (755), and nothing could be written to it."""
        from backend import owned
        from backend.services.samba_engine import serves_files

        if not serves_files():
            return
        shut = _locked_test()
        for rule in self._exports.values():
            path = held_path(rule.path) if inside_storage_only else rule.path
            if not path or shut(rule.path):
                continue  # the door: a rule for /etc or Kiboto's own folders hands nothing to anyone
            if rule.permission == "rw" and rule.squash == "all_squash" and rule.anonuid == FILE_SERVER_UID:
                owned.to_people(path, "nobody", "users")

    def apply_exports(self, inside_storage_only: bool = False) -> bool:
        """
        Writes export rules to /etc/exports.d/kiboto.exports (or /etc/exports) and runs exportfs -ra.
        True only when exportfs took them: a file that no NFS server reads is not an applied export.
        Where the host door runs (ADR 0006) it does this from the saved rules (they are saved first).
        """
        if self._read_failed:
            logger.error("[NFS] Unable to apply unreadable rules. The active exports were left unchanged.")
            return False
        if door.available():
            try:
                return bool(door.via("nfs.apply", lambda: self.apply_exports(inside_storage_only=True)))
            except (ValueError, RuntimeError) as e:
                logger.warning("[NFS] The exports were not applied: %s", e)
                return False
        content = self.generate_exports_file_content(inside_storage_only)
        self._folders_to_file_server(inside_storage_only)
        written = False

        # 1. Try writing to /etc/exports.d/kiboto.exports
        try:
            d = os.path.dirname(self._exports_d_file)
            if not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            with open(self._exports_d_file, "w", encoding="utf-8") as f:
                f.write(content)
            written = True
            old = os.path.join(os.path.dirname(self._exports_d_file), legacy_names.OLD_EXPORTS_NAME)
            if old != self._exports_d_file and os.path.isfile(old):
                os.remove(old)  # else every folder is exported twice, and a removed one stays exported
        except Exception as e:
            logger.debug("[NFS] Could not write to %s: %s", self._exports_d_file, e)

        # 2. Fallback to /etc/exports if /etc/exports.d is unsupported
        if not written:
            try:
                with open(SYSTEM_EXPORTS_FILE, "a+", encoding="utf-8") as f:
                    # Append or write if writable
                    f.write(f"\n# Kiboto NFS\n{content}\n")
                written = True
            except Exception as e:
                logger.debug("[NFS] Could not write to %s: %s", SYSTEM_EXPORTS_FILE, e)

        # 3. A copy in DATA_DIR/nfs/exports.generated for auditing, by the web process only: the door
        # (inside_storage_only) runs as root, and that folder is the web process's, links and all
        try:
            if inside_storage_only:
                raise PermissionError("the door writes nothing into the web process's folder")
            audit_file = os.path.join(NFS_DIR, "exports.generated")
            with open(audit_file, "w", encoding="utf-8") as f:
                f.write(content)
        except Exception:
            ignored("backend.services.nfs_engine.NfsEngine.apply_exports")

        # 4. Invoke exportfs -ra or service reload
        try:
            res = subprocess.run(["exportfs", "-ra"], capture_output=True, text=True, timeout=10)
            if res.returncode == 0:
                logger.info("[NFS] exportfs -ra succeeded.")
                return True
            logger.debug(f"[NFS] exportfs returned {res.returncode}: {res.stderr.strip()}")
        except (FileNotFoundError, subprocess.SubprocessError) as ex:
            logger.debug("[NFS] exportfs execution skipped or unavailable: %s", ex)

        return False

    def get_status(self) -> NfsStatus:
        """Audits current host NFS server status and port 2049 availability."""
        import socket

        port_open = False
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(1.0)
            result = sock.connect_ex(("127.0.0.1", 2049))
            port_open = result == 0
            sock.close()
        except Exception:
            ignored("backend.services.nfs_engine.NfsEngine.get_status")

        kernel_supported = os.path.exists("/proc/fs/nfsd") or os.path.exists("/proc/net/rpc/nfsd")

        return NfsStatus(
            running=port_open,  # a saved export is not a running server
            served=can_serve(),
            port_2049_open=port_open,
            exports_count=len(self._exports),
            exports_file=self._exports_d_file,
            kernel_nfs_supported=kernel_supported,
        )


def _locked_test() -> Callable[[str], bool]:
    """Whether an export's folder is an encrypted folder that is locked (folder_zfs_state), or one
    being switched over to its encrypted copy (folder_convert_state)."""
    from backend.services import folder_convert_state, folder_zfs_state

    held = folder_convert_state.held_test()
    try:
        shut = folder_zfs_state.locked_test()
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[NFS] Could not tell which encrypted folders are locked: %s", e)
        shut = lambda _path: False  # noqa: E731
    return lambda path: held(path) or shut(path)


def exportable(path: str) -> bool:
    """A folder inside the storage roots that is not Kiboto's own data."""
    from backend import config
    from backend.fsutil import is_protected, resolve_within

    inside = resolve_within(path, config.ALLOWED_BROWSE_ROOTS)
    return bool(inside) and not is_protected(inside)


def held_path(path: str) -> str:
    """The folder the host door exports for a rule: its real path, a folder inside the storage roots
    that is not Kiboto's own data, and only when the rule names it as it is (no link on the way, no
    "..", no link in its place); "" otherwise. The exports file then names what the door checked,
    never a string that leads elsewhere once a folder on the way is swapped for a link."""
    from backend.fsutil import in_storage

    real = (in_storage(path) or "") if isinstance(path, str) and path.startswith("/") else ""
    if not real or real != os.path.normpath(path) or real != path.rstrip("/"):
        return ""
    try:
        return real if stat.S_ISDIR(os.lstat(real).st_mode) else ""
    except OSError:
        return ""


_OPTIONS = re.compile(r"\(([^)]*)\)")


def served_unsafe(path: str = "") -> bool:
    """Whether the exports file Kiboto wrote still lets a client act as root or a system account
    (written by a version before, or the safe rules were saved while the door was down)."""
    try:
        with open(path or EXPORTS_D_FILE, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return False
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        for group in _OPTIONS.findall(line):
            opts = [o.strip() for o in group.split(",")]
            ids = dict(o.split("=", 1) for o in opts if o.startswith(("anonuid=", "anongid=")))
            squash = "no_root_squash" if "no_root_squash" in opts else "root_squash"
            try:
                uid = int(ids.get("anonuid", FILE_SERVER_UID))
                gid = int(ids.get("anongid", FILE_SERVER_GID))
            except ValueError:
                return True  # nothing Kiboto writes: written again from the rules
            if unsafe(squash, uid, gid):
                return True
    return False


def serve_safe_at_start() -> bool:
    """The door, at its start: an exports file that still lets a client act as root is written again
    from the saved rules, served safe (generate_export_options). True when it was; exportfs runs
    only then, since it looks at every exported folder."""
    if not served_unsafe():
        return False
    logger.warning("[Door] The NFS exports served let a client act as root: they are served safe again")
    return NfsEngine().apply_exports(inside_storage_only=True)


_NFS_ENGINE_INSTANCE: NfsEngine | None = None


def get_nfs_engine() -> NfsEngine:
    """Singleton factory for NfsEngine."""
    global _NFS_ENGINE_INSTANCE
    if _NFS_ENGINE_INSTANCE is None:
        _NFS_ENGINE_INSTANCE = NfsEngine()
    return _NFS_ENGINE_INSTANCE


def _pal_nfs_engine() -> Any:
    return get_nfs_engine()


def _pal_nfs_can_serve() -> bool:
    return can_serve()


def _pal_nfs_home_network() -> str:
    return home_network()


from backend.hardware.pal import generic_linux as _pal_generic_linux_nfs  # noqa: E402

_pal_generic_linux_nfs.register_nfs_provider(
    get_engine=_pal_nfs_engine,
    can_serve=_pal_nfs_can_serve,
    home_network=_pal_nfs_home_network,
    export_rule_cls=NfsExportRule,
)
