"""
Kiboto - NFS Engine
Manages production-grade Network File System (NFSv3 / NFSv4) exports for Generic Linux.
Supports granular root squash control (no_root_squash, root_squash, all_squash),
custom anonuid / anongid mapping for Kubernetes PersistentVolumeClaims (PostgreSQL / MySQL pods),
and atomic exports configuration reloading.
"""

import json
import os
import re
import shutil
import subprocess
import time
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator

from backend import door, legacy_names
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json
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


class NfsExportRule(BaseModel):
    name: str = Field(..., description="Unique identifier or share name")
    path: str = Field(..., description="Filesystem directory path to export")
    clients: str = Field(default="*", description="Allowed client hosts, subnets (CIDR), or wildcard (*)")
    permission: str = Field(default="rw", description="'rw' (read-write) or 'ro' (read-only)")
    squash: str = Field(
        default="all_squash",
        description="Root squash policy: 'no_root_squash', 'root_squash', or 'all_squash'",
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
        os.makedirs(NFS_DIR, exist_ok=True)
        self._exports_d_file = exports_d_path or EXPORTS_D_FILE
        self._exports: dict[str, NfsExportRule] = {}
        self._load_exports()

    def _load_exports(self) -> None:
        """Loads configured exports from JSON persistent storage."""
        if os.path.isfile(NFS_EXPORTS_FILE):
            try:
                with open(NFS_EXPORTS_FILE, encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        for item in data:
                            try:
                                rule = NfsExportRule(**item)
                                self._exports[rule.name] = rule
                            except Exception as ex:
                                logger.warning(f"[NFS] Skipping invalid export item: {ex}")
            except Exception as e:
                logger.error(f"[NFS] Failed reading {NFS_EXPORTS_FILE}: {e}")

    def _save_exports(self) -> None:
        """Persists configured exports to JSON storage."""
        try:
            atomic_write_json(NFS_EXPORTS_FILE, [rule.model_dump() for rule in self._exports.values()], indent=2)
        except Exception as e:
            logger.error(f"[NFS] Failed writing {NFS_EXPORTS_FILE}: {e}")

    def list_exports(self) -> list[NfsExportRule]:
        """Returns all configured NFS export rules."""
        return list(self._exports.values())

    def get_export(self, name: str) -> NfsExportRule | None:
        """Retrieves a single export rule by name."""
        return self._exports.get(name)

    def add_or_update_export(self, rule: NfsExportRule) -> None:
        """Adds or updates an export rule and applies changes to host exportfs."""
        self._exports[rule.name] = rule
        self._save_exports()
        self.apply_exports()

    def remove_export(self, name: str) -> bool:
        """Removes an export rule by name and reloads exportfs."""
        if name in self._exports:
            del self._exports[name]
            self._save_exports()
            self.apply_exports()
            return True
        return False

    def generate_export_options(self, rule: NfsExportRule) -> str:
        """
        Builds the options string for /etc/exports entry according to RFC & Linux NFS kernel semantics.
        e.g. rw,sync,no_root_squash,anonuid=1000,anongid=1000,no_subtree_check,insecure
        """
        from backend.services.ransomware_guard import writes_frozen

        opts = ["ro" if writes_frozen() else rule.permission]  # read-only while frozen (SEC-6)

        if rule.sync_mode == "async":
            opts.append("async")
        else:
            opts.append("sync")

        # Squash policy
        if rule.squash == "no_root_squash":
            opts.append("no_root_squash")
        elif rule.squash == "all_squash":
            opts.append("all_squash")
        else:
            opts.append("root_squash")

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

    def generate_export_line(self, rule: NfsExportRule) -> str:
        """
        Generates a standard exports(5) line:
        "/path/on/disk" client(opts)
        """
        opts = self.generate_export_options(rule)
        clients = rule.clients.strip() or "*"
        return f'"{rule.path}" {clients}({opts})'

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

        for rule in self._exports.values():
            if inside_storage_only and not exportable(rule.path):
                logger.warning("[NFS] %s is not exported: it is outside the storage folders", rule.path)
                continue
            if rule.comment:
                lines.append(f"# {rule.comment}")
            lines.append(self.generate_export_line(rule))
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
        for rule in self._exports.values():
            if inside_storage_only and not exportable(rule.path):
                continue  # the door: a rule for /etc or Kiboto's own folders hands nothing to anyone
            if rule.permission == "rw" and rule.squash == "all_squash" and rule.anonuid == FILE_SERVER_UID:
                owned.to_people(rule.path, "nobody", "users")

    def apply_exports(self, inside_storage_only: bool = False) -> bool:
        """
        Writes export rules to /etc/exports.d/kiboto.exports (or /etc/exports) and runs exportfs -ra.
        True only when exportfs took them: a file that no NFS server reads is not an applied export.
        Where the host door runs (ADR 0006) it does this from the saved rules (they are saved first).
        """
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


def exportable(path: str) -> bool:
    """A folder inside the storage roots that is not Kiboto's own data."""
    from backend import config
    from backend.fsutil import is_protected, resolve_within

    inside = resolve_within(path, config.ALLOWED_BROWSE_ROOTS)
    return bool(inside) and not is_protected(inside)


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
