"""Active NFSv4/v3 clients and live kernel NFS exports monitor.

Reads applied exports (`exportfs -v`), active NFSv4 client records from
`/proc/fs/nfsd/clients/*/info` + `states`, and NFSv3 mount records from
`/var/lib/nfs/rmtab`. On Kiboto OS runs through the host door (`nfs.sessions`).
"""

import os
import re
import shutil
from collections.abc import Callable
from typing import Any

from backend import door, machine_key, runtime
from backend.fsutil import resolve_within

Run = Callable[[list[str]], tuple[int, str, str]]

NFSD_CLIENTS_DIR = "/proc/fs/nfsd/clients"
RMTAB_PATH = "/var/lib/nfs/rmtab"
_EXPORT_ENTRY_RE = re.compile(r"^(\S+)\(([^)]*)\)$")


def _extract_ip(addr: str) -> str:
    s = (addr or "").strip().strip('"').strip("'")
    if s.startswith("[") and "]" in s:
        return s[1 : s.index("]")]
    if s.count(":") == 1:
        return s.split(":", 1)[0]
    return s


def parse_exportfs(raw: str) -> list[dict[str, Any]]:
    """Parses `exportfs -v` output (both single-line and wrapped two-line formats)."""
    rows: list[dict[str, Any]] = []
    pending_path = ""
    for line in (raw or "").splitlines():
        if not line.strip():
            pending_path = ""
            continue
        if line[0].isspace():
            spec = line.strip()
            path = pending_path
        else:
            parts = line.split(None, 1)
            if len(parts) == 1:
                pending_path = parts[0].strip()
                continue
            path = parts[0].strip()
            spec = parts[1].strip()
            pending_path = path
        if not path:
            continue
        m = _EXPORT_ENTRY_RE.match(spec)
        if not m:
            continue
        client = m.group(1)
        opts_raw = m.group(2)
        opts = [o.strip() for o in opts_raw.split(",") if o.strip()]
        opt_set = set(opts)
        access = "rw" if "rw" in opt_set else "ro"
        sync = "async" not in opt_set
        if "all_squash" in opt_set:
            squash = "all_squash"
        elif "no_root_squash" in opt_set:
            squash = "no_root_squash"
        else:
            squash = "root_squash"
        rows.append(
            {
                "path": path,
                "client": client,
                "access": access,
                "sync": sync,
                "squash": squash,
                "options": opts_raw,
            }
        )
    return rows


def parse_nfsd_client_info(text: str, client_id: str, open_states: int = 0) -> dict[str, Any]:
    """Parses `/proc/fs/nfsd/clients/<id>/info` YAML-like lines into a normalized client dict."""
    fields: dict[str, str] = {}
    for line in (text or "").splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        fields[k.strip().lower()] = v.strip().strip('"').strip("'")

    address = fields.get("address", "")
    minor = fields.get("minor version", "")
    proto = f"NFSv4.{minor}" if minor.isdigit() else "NFSv4"
    name = fields.get("implementation name") or fields.get("name") or ""
    return {
        "client_id": str(client_id),
        "address": address,
        "ip": _extract_ip(address),
        "protocol": proto,
        "status": fields.get("status", "confirmed"),
        "name": name,
        "open_states": max(0, int(open_states)),
    }


def parse_rmtab(text: str) -> list[dict[str, str]]:
    """Parses `/var/lib/nfs/rmtab` lines (`host:path:refcount`) for NFSv3 mounts."""
    mounts: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split(":")
        if len(parts) < 2:
            continue
        host, path = parts[0].strip(), parts[1].strip()
        if not host or not path or (host, path) in seen:
            continue
        seen.add((host, path))
        mounts.append({"client": host, "path": path, "protocol": "NFSv3"})
    return mounts


def _read_nfsd_clients(clients_dir: str = NFSD_CLIENTS_DIR) -> list[dict[str, Any]]:
    base = os.path.realpath(clients_dir)
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return []
    clients: list[dict[str, Any]] = []
    for entry in entries:
        if not entry.isdigit():
            continue
        cdir = resolve_within(os.path.join(base, entry), base)
        if not cdir or not cdir.startswith(base.rstrip(os.sep) + os.sep) or not os.path.isdir(cdir):
            continue
        info_path = resolve_within(os.path.join(cdir, "info"), base)
        if not info_path or not info_path.startswith(base.rstrip(os.sep) + os.sep):
            continue
        try:
            with open(info_path, encoding="utf-8", errors="replace") as f:
                info_text = f.read()
        except OSError:
            continue
        state_count = 0
        states_path = resolve_within(os.path.join(cdir, "states"), base)
        if states_path and states_path.startswith(base.rstrip(os.sep) + os.sep):
            try:
                with open(states_path, encoding="utf-8", errors="replace") as f:
                    state_count = sum(1 for ln in f if ln.startswith("- "))
            except OSError:
                state_count = 0
        clients.append(parse_nfsd_client_info(info_text, entry, open_states=state_count))
    return clients


def list_sessions_here(
    do: Run | None = None,
    clients_dir: str = NFSD_CLIENTS_DIR,
    rmtab_path: str = RMTAB_PATH,
) -> dict[str, Any]:
    """Reads live kernel NFS exports and active NFSv4/v3 clients on this host."""
    do = do or machine_key.run
    code, out, err = do(["exportfs", "-v"])
    if code == 127:
        return {
            "supported": False,
            "export_count": 0,
            "exports": [],
            "client_count": 0,
            "clients": [],
            "v3_mounts": [],
        }
    if code != 0:
        raise RuntimeError((err or out or "exportfs -v failed").strip())

    exports = parse_exportfs(out)
    clients = _read_nfsd_clients(clients_dir)
    v3_mounts: list[dict[str, str]] = []
    try:
        with open(rmtab_path, encoding="utf-8", errors="replace") as f:
            v3_mounts = parse_rmtab(f.read())
    except OSError:
        v3_mounts = []

    return {
        "supported": True,
        "export_count": len(exports),
        "exports": exports,
        "client_count": len(clients) + len(v3_mounts),
        "clients": clients,
        "v3_mounts": v3_mounts,
    }


def list_sessions() -> dict[str, Any]:
    """Returns active NFS clients & applied exports (via host door on Kiboto OS)."""
    if runtime.managed_host():
        return door.via("nfs.sessions", list_sessions_here)
    if shutil.which("exportfs"):
        return list_sessions_here()
    return {
        "supported": False,
        "export_count": 0,
        "exports": [],
        "client_count": 0,
        "clients": [],
        "v3_mounts": [],
    }
