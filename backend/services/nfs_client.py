"""Another machine's NFS share as a folder under /mnt/remotes, on Kiboto OS only (ADR 0021, F12).

rclone has no NFS client, so this is a kernel mount, made by the host door (`remote.nfs_mount`):
`soft,timeo=50,retrans=2` so a server that stops answering gives an error within seconds instead
of a hang, `nosuid,nodev,noexec` so nothing on it runs here, NFS 4.2 first and 3 when the server
has no version 4. Only servers on the home network (private, link-local addresses) are mounted.
Companion beside Unraid does not offer it: the Unassigned Devices plug-in mounts NFS there."""

from __future__ import annotations

import contextlib
import ipaddress
import os
import re
import socket
import subprocess
from typing import Any

from backend.proc import run_bounded
from backend.services import remote_meta

OPTIONS = "soft,timeo=50,retrans=2,nosuid,nodev,noexec"
VERSIONS = ("4.2", "3")
HOST = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,62})(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}))*$")
EXPORT = re.compile(r"^/[^\s,:\x00]{0,1023}$")
NAME = re.compile(r"^[a-zA-Z0-9_][a-zA-Z0-9_\-\.]{0,63}$")
SHOWMOUNT_SECS = 8


def available() -> bool:
    """NFS folders of other machines: Kiboto OS only."""
    from backend import runtime

    return runtime.managed_host()


def _home_address(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return (addr.is_private or addr.is_link_local) and not addr.is_loopback and not addr.is_multicast


def check_server(server: str, resolve: Any = None) -> str:
    """The server as given when it is on the home network: an address there, or a name that only
    leads to addresses there. ValueError otherwise."""
    host = str(server or "").strip()
    if _home_address(host):
        return host
    if not HOST.fullmatch(host) or len(host) > 253:
        raise ValueError("Give the other computer's name or its address on your home network.")
    lookup = resolve or socket.getaddrinfo
    try:
        found = {str(a[4][0]) for a in lookup(host, 2049, proto=socket.IPPROTO_TCP)}
    except (OSError, UnicodeError):
        raise ValueError(f"{host} could not be found on your network.") from None
    if not found or not all(_home_address(ip) for ip in found):
        raise ValueError(f"{host} is not on your home network.")
    return host


def check_export(export: str) -> str:
    path = str(export or "").strip()
    if not EXPORT.fullmatch(path) or "/../" in f"{path}/" or "/./" in f"{path}/":
        raise ValueError("Give the shared folder's path on that computer, starting with /.")
    return path


def check_name(name: str) -> str:
    if not NAME.fullmatch(str(name or "")) or name.lower() == remote_meta.PEOPLE:
        raise ValueError("Use letters, digits, dots, dashes or underscores for the name.")
    return name


def mount_path(name: str) -> str:
    return os.path.join(remote_meta.remotes_root(), check_name(name))


def is_mounted(name: str, mounts: str = "/proc/mounts") -> bool:
    """From the kernel's list of mounts: never a stat of the folder, which could hang."""
    target = mount_path(name)
    try:
        with open(mounts, encoding="utf-8") as f:
            return any(len(p) >= 3 and p[1] == target and p[2].startswith("nfs") for p in (ln.split() for ln in f))
    except OSError:
        return False


def _through_door() -> bool:
    from backend import door

    return os.geteuid() != 0 and door.available()


def mount(name: str, server: str, export: str, read_only: bool = False) -> dict[str, Any]:
    """Mounts server:/export at /mnt/remotes/<name> (through the host door when Kiboto is not root)."""
    if not available():
        raise ValueError("Folders of other computers by NFS need Kiboto OS.")
    check_name(name)
    if _through_door():
        from backend import door

        return dict(
            door.call(
                "remote.nfs_mount", name=name, server=server, export=export, read_only=bool(read_only), timeout=90
            )
        )
    return mount_here(name, server, export, read_only)


def mount_here(name: str, server: str, export: str, read_only: bool, run: Any = run_bounded) -> dict[str, Any]:
    """The mount itself, as root (in the door on Kiboto OS)."""
    host = check_server(server)
    path = check_export(export)
    target = mount_path(name)
    if is_mounted(name):
        return {"status": "already_mounted", "path": target}
    os.makedirs(target, exist_ok=True)
    spec = f"[{host}]:{path}" if ":" in host else f"{host}:{path}"
    err = ""
    for version in VERSIONS:
        opts = f"{OPTIONS},vers={version}" + (",ro" if read_only else "")
        res = run(["mount", "-t", "nfs", "-o", opts, "--", spec, target], timeout=60, capture_output=True, text=True)
        if res.returncode == 0:
            return {"status": "mounted", "name": name, "path": target, "version": version}
        err = (res.stderr or "").strip() or f"code {res.returncode}"
    with contextlib.suppress(OSError):  # something is in it (or it is gone): it stays as it is
        os.rmdir(target)
    raise RuntimeError(f"Could not connect to {host}: {err}")


def unmount(name: str) -> dict[str, Any]:
    check_name(name)
    if _through_door():
        from backend import door

        return dict(door.call("remote.nfs_unmount", name=name))
    return unmount_here(name)


def unmount_here(name: str, run: Any = run_bounded) -> dict[str, Any]:
    """Lets go of the mount; lazily, so a server that went away cannot keep it (it is soft)."""
    target = mount_path(name)
    if is_mounted(name):
        res = run(["umount", "-l", "--", target], timeout=30, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or "").strip() or f"Could not let go of {target}")
    with contextlib.suppress(OSError):  # not empty or gone: never removed with what is in it
        os.rmdir(target)
    return {"status": "unmounted", "name": name}


def exports(server: str, run: Any = subprocess.run) -> list[str]:
    """The folders a machine shares by NFS, as it lists them (showmount); [] when it does not say
    (an NFS 4-only server lists nothing: the path is typed then)."""
    host = check_server(server)
    try:
        res = run(["showmount", "-e", "--no-headers", host], capture_output=True, text=True, timeout=SHOWMOUNT_SECS)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if res.returncode != 0:
        return []
    out = []
    for line in (res.stdout or "").splitlines():
        path = line.split()[0] if line.split() else ""
        if EXPORT.fullmatch(path):
            out.append(path)
    return sorted(set(out))
