"""The guest tools inside a virtual machine (QEMU's guest agent; virtio-win's guest tools for Windows):
how to put them in, and a clean shutdown through them.

Linux: one line for the machine's family of systems (apt, dnf, zypper, apk, pacman) that installs the
agent and turns it on, for the person to paste into the machine's terminal. The family is read from what
the machine was made from: its catalog entry, its installer's or cloud image's file name, then its
name and description. A machine whose family is not known gets every family's line.

Windows: the virtio-win disc from the catalog goes into the machine's second CD drive (the driver
disc's place, vm_qemu._driver_disc_args): at once when the running machine has that drive or an empty
installer drive, and from its next start in any case. The person then runs TOOLS_EXE from the disc.

The SPICE agent (spice-vdagent; ADR 0031 B3): the line for the machine's family, or the same Windows
disc, for copy and paste in Remote Viewer and a screen that follows the viewer's window.

Shut down: when the guest tools answer, the system inside is asked to power off (guest-shutdown,
mode powerdown) before the power button is pressed; the caller presses the button when they don't.
"""

from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Callable
from typing import Any

from backend.services import vm_catalog, vm_guest

DISC_ID = "virtio-win"  # the catalog entry of the Windows drivers and guest tools disc
DISC_GLOB = "virtio-win*.iso"  # an older or newer copy the person saved by hand counts too
TOOLS_EXE = "virtio-win-guest-tools.exe"
_AGENT = "qemu-guest-agent"

# family -> (install, turn on). Debian's and Ubuntu's agent is started by udev whenever the machine's
# guest-agent channel appears (each boot), so "start" is the line that turns it on now; the others
# are enabled so it also comes up at boot. Alpine runs as root (no sudo) with OpenRC.
FAMILIES: dict[str, tuple[str, str]] = {
    "apt": (f"sudo apt install -y {_AGENT}", f"sudo systemctl start {_AGENT}"),
    "dnf": (f"sudo dnf install -y {_AGENT}", f"sudo systemctl enable --now {_AGENT}"),
    "zypper": (f"sudo zypper install -y {_AGENT}", f"sudo systemctl enable --now {_AGENT}"),
    "apk": (f"apk add {_AGENT}", f"rc-update add {_AGENT} && rc-service {_AGENT} start"),
    "pacman": (f"sudo pacman -S --needed --noconfirm {_AGENT}", f"sudo systemctl enable --now {_AGENT}"),
}
# the names a family is known by, first match wins (checked as whole words, lower case)
_NAMES: list[tuple[str, tuple[str, ...]]] = [
    ("apt", ("debian", "ubuntu", "kubuntu", "xubuntu", "mint", "pop_os", "pop-os", "kali", "raspbian", "devuan")),
    ("dnf", ("fedora", "rhel", "red hat", "redhat", "centos", "rocky", "almalinux", "oracle linux")),
    ("zypper", ("opensuse", "suse", "sles", "tumbleweed")),
    ("apk", ("alpine",)),
    ("pacman", ("arch", "archlinux", "manjaro", "endeavouros", "cachyos", "omarchy")),
]


def command(family: str) -> str:
    """The one line for a family: install, then turn on."""
    install, turn_on = FAMILIES[family]
    return f"{install} && {turn_on}"


def _words(vm: dict[str, Any]) -> str:
    entry = vm_catalog.entry(str(vm.get("catalog_id") or vm.get("cloud_image_id") or "")) or {}
    parts = [
        entry.get("distribution"),
        entry.get("name"),
        os.path.basename(str(vm.get("iso_path") or "")),
        vm.get("name"),
        vm.get("description"),
    ]
    return " ".join(str(p) for p in parts if p).lower().replace("_", " ")


def family_of(vm: dict[str, Any]) -> str:
    """ "apt", "dnf", "zypper", "apk" or "pacman" for a Linux machine whose system is known, else ""."""
    if str(vm.get("os_family") or "linux") != "linux":
        return ""
    entry = vm_catalog.entry(str(vm.get("catalog_id") or vm.get("cloud_image_id") or "")) or {}
    if "family" in entry:  # the catalog says it outright; "" when none fits (Silverblue, NixOS)
        return str(entry["family"]) if entry["family"] in FAMILIES else ""
    text = _words(vm)
    for family, names in _NAMES:
        if any(re.search(rf"(?<![a-z]){re.escape(n.replace('_', ' '))}(?![a-z])", text) for n in names):
            return family
    return ""


# The SPICE guest agent (ADR 0031 B3): copy and paste in Remote Viewer, and a screen that follows the
# viewer's window. The package is spice-vdagent in every family. Debian and Ubuntu start it with each
# desktop session (signing in again is enough); the others enable its system service. Windows: the
# same virtio-win disc as the guest tools (TOOLS_EXE installs the SPICE agent and the QXL driver).
_SPICE = "spice-vdagent"
SPICE_FAMILIES: dict[str, str] = {
    "apt": f"sudo apt install -y {_SPICE}",
    "dnf": f"sudo dnf install -y {_SPICE} && sudo systemctl enable --now spice-vdagentd",
    "zypper": f"sudo zypper install -y {_SPICE} && sudo systemctl enable --now spice-vdagentd",
    "apk": f"apk add {_SPICE} && rc-update add spice-vdagentd && rc-service spice-vdagentd start",
    "pacman": f"sudo pacman -S --needed --noconfirm {_SPICE} && sudo systemctl enable --now spice-vdagentd",
}


def spice_agent(vm: dict[str, Any]) -> dict[str, Any]:
    """How the SPICE agent goes into this machine: for Linux the one line for its family (every
    family's line when it is not known), for Windows the file to run from the guest tools disc, for
    any other system nothing to paste ("system" says which)."""
    system = str(vm.get("os_family") or "linux")
    out: dict[str, Any] = {"system": system, "command": "", "commands": [], "exe": ""}
    if system == "windows":
        out["exe"] = TOOLS_EXE
    elif system == "linux":
        family = family_of(vm)
        if family:
            out["command"] = SPICE_FAMILIES[family]
        else:
            out["commands"] = list(SPICE_FAMILIES.values())
    return out


def disc_file(isos: list[dict[str, Any]]) -> str:
    """The guest tools disc on this NAS: the catalog's own copy first, else the newest virtio-win
    disc saved by hand; "" when there is none (the page then downloads it through the catalog)."""
    own = vm_catalog.find_local(DISC_ID, isos)
    if own:
        return own
    hits = [i for i in isos if fnmatch.fnmatch(str(i.get("name") or "").lower(), DISC_GLOB)]
    return str(max(hits, key=lambda i: i.get("mtime") or 0)["path"]) if hits else ""


def how(vm: dict[str, Any], isos: Callable[[], list[dict[str, Any]]]) -> dict[str, Any]:
    """What the machine's page offers to put the guest tools in: for Linux the line to copy (or every
    family's line when its family is not known), for Windows the disc and the file to run on it."""
    system = str(vm.get("os_family") or "linux")
    out: dict[str, Any] = {"system": system, "family": "", "command": "", "commands": [], "disc": "", "exe": ""}
    if system == "windows":
        found = disc_file(isos())
        out.update(disc=os.path.basename(found), exe=TOOLS_EXE)
        out["disc_in"] = bool(found) and os.path.realpath(str(vm.get("driver_iso_path") or "")) == os.path.realpath(
            found
        )
        return out
    family = family_of(vm)
    if family:
        out.update(family=family, command=command(family))
    else:
        out["commands"] = [command(f) for f in FAMILIES]
    return out


def _drive_for_disc(blocks: list[dict[str, Any]]) -> str:
    """The CD drive of a running machine the disc can go into now: the driver disc's own drive, else
    an empty installer drive. "" when there is none (a drive can't be added to a running machine)."""
    for d in blocks:
        if str(d.get("device") or "") == "drivercd":
            return "drivercd"
    for d in blocks:
        name = str(d.get("device") or "")
        if d.get("removable") and not d.get("inserted") and "-cd" in name:
            return name
    return ""


def insert_now(vm_id: str, path: str, qmp: Callable[..., dict[str, Any]]) -> bool:
    """Puts the disc into the running machine's CD drive. True when it is in now."""
    blocks = qmp(vm_id, "query-block", None, 5.0).get("return") or []
    drive = _drive_for_disc(blocks if isinstance(blocks, list) else [])
    if not drive:
        return False
    args = {"device": drive, "filename": path, "format": "raw", "read-only-mode": "read-only"}
    return "return" in qmp(vm_id, "blockdev-change-medium", args, 10.0)


def ask_shutdown(vm_id: str) -> bool:
    """Asks the system inside to power off through the guest tools. True when they took it: they
    answer a ping and send no refusal (the agent says nothing when it takes guest-shutdown, so a
    wait that ends without an answer is the answer). False when they don't answer, refuse, or are
    not there: the caller presses the power button (ACPI) instead."""
    if "return" not in vm_guest.qga_command(vm_id, "guest-ping", 1.0):
        return False
    res = vm_guest.qga_command(vm_id, "guest-shutdown", 2.0, {"mode": "powerdown"})
    err = res.get("error")
    if isinstance(err, dict):  # the agent's own refusal: {"class": ..., "desc": ...}
        return False
    return "socket not found" not in str(err or "")
