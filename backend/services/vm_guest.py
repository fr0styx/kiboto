"""
Finding a running VM's IP address: ARP by MAC and the QEMU guest agent.

Split out of backend/api/vms.py (ARC-01); the API re-exports these names.
"""

import asyncio
import hashlib
import ipaddress
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import urllib.request
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import DATA_DIR, HOST_PROC, POOL_PATH, VM_ISO_DIR, logger
from backend.confirmations import require_confirmation
from backend.fsutil import atomic_write_json, read_json, resolve_within
from backend.ignored_errors import ignored
from backend.services.vm_engine import QmpEngine
from backend.settings import test_mode
from backend.state import Z_STATE, add_event


def _resolve_vm_ip_by_mac(mac: str) -> str | None:
    """Inspects host ARP tables to find guest IP address matching its MAC."""
    if test_mode():
        return f"192.168.1.{100 + (hash(mac) % 150)}" if mac else "192.168.1.100"
    clean_mac = (mac or "").lower().strip()
    if not clean_mac:
        return None
    arp_paths = ["/host/proc/net/arp", "/proc/net/arp"]
    for arp_file in arp_paths:
        if os.path.exists(arp_file):
            try:
                with open(arp_file, encoding="utf-8", errors="ignore") as f:
                    lines = f.readlines()
                for line in lines[1:]:
                    parts = line.split()
                    if len(parts) >= 4 and parts[3].lower() == clean_mac:
                        ip = parts[0]
                        if ip and ip != "0.0.0.0":
                            return ip
            except Exception:
                ignored("backend.api.vms._resolve_vm_ip_by_mac")
    return None


VM_IP_TTL_SECS = 30.0


_VM_IP_CACHE: dict[str, tuple[str | None, float]] = {}


_VM_IP_REFRESHING: set = set()


_VM_IP_LOCK = threading.Lock()


_VM_IP_BACKGROUND = True  # tests switch this off to refresh synchronously


def _qga_socket_path(vm_id: str) -> str:
    from backend.services import vm_unit

    return os.path.join(vm_unit.vm_socket_dir(vm_id), f"{vm_id}-qga.sock")


def _qga_command(
    vm_id: str, command: str, timeout: float = 1.0, arguments: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Runs one QEMU Guest Agent command over the VM's virtio-serial channel.

    The agent has no greeting, so a guest-sync with a random id is sent first and
    replies are skipped until that id comes back; this drops stale output left by
    an earlier, timed-out client. Returns {"error": ...} when the agent is not
    running in the guest or does not answer within `timeout`.
    """
    import random
    import socket

    sock_path = _qga_socket_path(vm_id)
    if not os.path.exists(sock_path):
        return {"error": "guest agent socket not found"}

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    buf = bytearray()

    def read_json() -> dict[str, Any]:
        # answers can be a megabyte or more (a file read): read in big pieces into one growing buffer
        searched = 0
        while (end := buf.find(b"\n", searched)) < 0:
            searched = len(buf)
            chunk = sock.recv(65536)
            if not chunk:
                raise ConnectionError("guest agent closed the connection")
            buf.extend(chunk)
        line = bytes(buf[:end])
        del buf[: end + 1]
        return json.loads(line.decode("utf-8", errors="replace") or "{}")

    try:
        sock.connect(sock_path)
        sync_id = random.randint(1, 2**31 - 1)
        sock.sendall(json.dumps({"execute": "guest-sync", "arguments": {"id": sync_id}}).encode() + b"\n")
        while read_json().get("return") != sync_id:
            pass
        message: dict[str, Any] = {"execute": command}
        if arguments:
            message["arguments"] = arguments
        sock.sendall(json.dumps(message).encode() + b"\n")
        return read_json()
    except (OSError, ValueError, ConnectionError) as e:
        return {"error": str(e) or e.__class__.__name__}
    finally:
        sock.close()


def _is_ipv4(text: str) -> bool:
    try:
        ipaddress.IPv4Address(text)
    except ValueError:
        return False
    return True


def _qga_guest_ipv4(vm_id: str, mac: str = "") -> str | None:
    """Guest's IPv4 address from the agent, preferring the NIC with the VM's MAC."""
    res = _qga_command(vm_id, "guest-network-get-interfaces")
    ifaces = res.get("return")
    if not isinstance(ifaces, list):
        return None
    want_mac = (mac or "").lower().strip()
    candidates: list[tuple[bool, str]] = []
    for iface in ifaces:
        if not isinstance(iface, dict) or iface.get("name") == "lo":
            continue
        same_nic = bool(want_mac) and str(iface.get("hardware-address", "")).lower() == want_mac
        for addr in iface.get("ip-addresses") or []:
            ip = str(addr.get("ip-address", ""))
            if addr.get("ip-address-type") != "ipv4" or not ip:
                continue
            if ip.startswith("127.") or ip.startswith("169.254.") or not _is_ipv4(ip):
                continue  # loopback, link-local, or not an address at all (a name the guest made up)
            candidates.append((same_nic, ip))
    if not candidates:
        return None
    candidates.sort(key=lambda c: not c[0])
    return candidates[0][1]


def _refresh_vm_ip(vm_id: str, mac: str) -> None:
    try:
        ip = _qga_guest_ipv4(vm_id, mac) or (_resolve_vm_ip_by_mac(mac) if mac else None)
    except Exception as e:
        logger.debug(f"[VM-{vm_id}] IP refresh failed: {e}")
        ip = None
    with _VM_IP_LOCK:
        _VM_IP_CACHE[vm_id] = (ip, time.monotonic() + VM_IP_TTL_SECS)
        _VM_IP_REFRESHING.discard(vm_id)


def _cached_vm_ip(vm: dict[str, Any]) -> str | None:
    """Last known guest IP; refreshes in the background once older than VM_IP_TTL_SECS."""
    vm_id = vm.get("id")
    if not vm_id:
        return None
    with _VM_IP_LOCK:
        entry = _VM_IP_CACHE.get(vm_id)
        start = (entry is None or entry[1] <= time.monotonic()) and vm_id not in _VM_IP_REFRESHING
        if start:
            _VM_IP_REFRESHING.add(vm_id)
    if start:
        mac = vm.get("mac") or ""
        if _VM_IP_BACKGROUND:
            threading.Thread(target=_refresh_vm_ip, args=(vm_id, mac), daemon=True, name=f"vm-ip-{vm_id}").start()
        else:
            _refresh_vm_ip(vm_id, mac)
        with _VM_IP_LOCK:
            entry = _VM_IP_CACHE.get(vm_id, entry)
    return entry[0] if entry else None


def _forget_vm_ip(vm_id: str) -> None:
    with _VM_IP_LOCK:
        _VM_IP_CACHE.pop(vm_id, None)


qga_command = _qga_command

AGENT_TTL_SECS = 10.0
_AGENT_CACHE: dict[str, tuple[dict[str, Any], float]] = {}
_AGENT_REFRESHING: set[str] = set()
_AGENT_BACKGROUND = True  # tests switch this off to ask synchronously


def _ask_agent(vm_id: str, qga=None) -> dict[str, Any]:
    res = (qga or _qga_command)(vm_id, "guest-info", 1.0)
    ret = res.get("return") if isinstance(res, dict) else None
    if isinstance(ret, dict):
        cmds = sorted(
            str(c.get("name")) for c in ret.get("supported_commands") or [] if isinstance(c, dict) and c.get("enabled")
        )
        info = {"connected": True, "version": str(ret.get("version") or "") or None, "commands": cmds}
    else:
        info = {"connected": False, "version": None}
    with _VM_IP_LOCK:
        before = _AGENT_CACHE.get(vm_id)
        _AGENT_CACHE[vm_id] = (info, time.monotonic() + AGENT_TTL_SECS)
        _AGENT_REFRESHING.discard(vm_id)
    if info["connected"] and not (before and before[0].get("connected")):
        from backend.services import vm_unattend

        vm_unattend.setup_done(vm_id)  # Install Windows for me: its disc (and password) goes once Setup is done
    return info


def agent_info(vm_id: str, running: bool, qga=None) -> dict[str, Any]:
    """{"connected", "version", "commands"}: whether the guest agent answers in the machine. Asked in
    the background at most every AGENT_TTL_SECS: an agent that does not answer costs a second, and
    a list of machines must not wait for each."""
    if not running:
        _AGENT_CACHE.pop(vm_id, None)
        return {"connected": False, "version": None}
    with _VM_IP_LOCK:
        hit = _AGENT_CACHE.get(vm_id)
        start = (hit is None or hit[1] <= time.monotonic()) and vm_id not in _AGENT_REFRESHING
        if start:
            _AGENT_REFRESHING.add(vm_id)
    if start and not _AGENT_BACKGROUND:
        return dict(_ask_agent(vm_id, qga))
    if start:
        threading.Thread(target=_ask_agent, args=(vm_id, qga), daemon=True, name=f"vm-agent-{vm_id}").start()
    return dict(hit[0]) if hit else {"connected": False, "version": None}


def forget_agent(vm_id: str) -> None:
    _AGENT_CACHE.pop(vm_id, None)
