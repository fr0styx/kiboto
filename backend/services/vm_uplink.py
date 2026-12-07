"""The network port the NAS reaches its network through (OS10-APPSVM-6): handed to a virtual machine,
the NAS drops off the network and only its own screen can bring it back. The PCI rule
(vm_passthrough.check_pci, "network") and the USB rule (a USB network adapter, vm_passthrough.grant_here
and vm_host.usb_nas_use) both start here. Reads only /sys and `ip route`; imports nothing of Kiboto's,
so the device code on either side can use it. It also holds the device code's one way of starting a
program (run), which vm_passthrough uses as its own."""

from __future__ import annotations

import glob
import os
import subprocess
from collections.abc import Callable

SYS = "/sys"
Run = Callable[..., subprocess.CompletedProcess[str]]


def run(cmd: list[str], timeout: float = 30) -> subprocess.CompletedProcess[str]:
    """A program's run for the device code (vm_passthrough's `_run` too): never through a shell."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603


def _run(cmd: list[str], timeout: float = 30) -> subprocess.CompletedProcess[str]:
    return run(cmd, timeout)  # the default here, which the tests' shared fixture replaces


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def ports_under(dev: str, sys_root: str = SYS, seen: set[str] | None = None) -> list[str]:
    """The physical ports under a network device: itself, or what a bridge (brif), a bond (slaves)
    or a VLAN (lower_*) is made of. The default route is on Kiboto's own VM bridge when one exists,
    and a bridge has no device of its own (the port under it is what must stay)."""
    seen = seen if seen is not None else set()
    if dev in seen or len(seen) > 32 or "/" in dev:
        return []
    seen.add(dev)
    base = os.path.join(sys_root, "class", "net", dev)
    under = [os.path.basename(p) for p in glob.glob(os.path.join(base, "brif", "*"))]
    under += _read(os.path.join(base, "bonding", "slaves")).split()
    under += [os.path.basename(p)[len("lower_") :] for p in glob.glob(os.path.join(base, "lower_*"))]
    if not under:
        return [dev]
    return [port for u in under for port in ports_under(u, sys_root, seen)]


def uplink_ports(sys_root: str = SYS, run: Run | None = None) -> list[str]:
    """The physical ports under the devices of the default routes (IPv4 and IPv6)."""
    found: list[str] = []
    for family in ([], ["-6"]):
        try:
            done = (run or _run)(["ip", *family, "-o", "route", "show", "default"], timeout=10)
        except (OSError, subprocess.SubprocessError):
            continue
        for words in (done.stdout or "").split("\n"):
            parts = words.split()
            dev = parts[parts.index("dev") + 1] if "dev" in parts[:-1] else ""
            for port in ports_under(dev, sys_root) if dev else []:
                if port not in found:
                    found.append(port)
    return found


def uplink_devices(sys_root: str = SYS, run: Run | None = None) -> set[str]:
    """Where those ports' devices sit under /sys/devices (a USB adapter's interface is below the
    USB device's own folder)."""
    out = set()
    for port in uplink_ports(sys_root, run):
        link = os.path.join(sys_root, "class", "net", port, "device")
        if os.path.exists(link):
            out.add(os.path.realpath(link))
    return out


def carries_uplink(device_dir: str, uplinks: set[str]) -> bool:
    """A device (its folder under /sys) holds one of the uplink ports."""
    top = os.path.realpath(device_dir).rstrip("/")
    return bool(top) and any(u == top or u.startswith(top + "/") for u in uplinks)
