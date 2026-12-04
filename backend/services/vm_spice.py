"""A machine's screen with sound in a desktop app (virt-viewer / Remote Viewer) over SPICE (ADR 0017).

Off for every machine until someone turns it on for one (used from its next start). The machine
then starts with a SPICE server on its own port and a sound card, and with no password at all set:
QEMU refuses every SPICE connection until Kiboto sets one. "Open in a desktop app" sets a fresh
password that works for one minute (QMP set_password, expire_password) and hands out a .vv file
with it, which Remote Viewer opens and then deletes. The file is handed out only to someone on the
home network or the tailnet; the port carries no web page and no other machine.

Needs QEMU's SPICE module: Kiboto's container image has it, Kiboto OS installs it
(qemu-system-modules-spice). Without it the machine starts as before, without SPICE.
"""

from __future__ import annotations

import glob
import os
import re
import secrets
from collections.abc import Callable
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import read_json

Qmp = Callable[..., dict[str, Any]]  # the machine's QMP command: qmp(command, arguments) -> reply

SPICE_BASE = 61000  # the port is SPICE_BASE + the machine's screen number (1-99)
PASSWORD_SECS = 60
MODULE_GLOBS = (
    "/usr/lib/*/qemu/ui-spice-core.so",
    "/usr/lib/qemu/ui-spice-core.so",
    "/usr/lib64/qemu/ui-spice-core.so",
)
_HOST = re.compile(r"^(\[[0-9a-fA-F:.]+\]|[A-Za-z0-9.-]{1,253})$")


def settings_file() -> str:
    """What each machine keeps for its desktops (written by services/vm_desktop.py)."""
    return os.path.join(config.DATA_DIR, "vm_desktop.json")


def spice_on(vm_id: str) -> bool:
    data = read_json(settings_file(), {})
    machines = data.get("machines") if isinstance(data, dict) else None
    entry = machines.get(vm_id) if isinstance(machines, dict) else None
    return isinstance(entry, dict) and bool(entry.get("spice"))


def module_present(globs: tuple[str, ...] | None = None) -> bool:
    return any(glob.glob(g) for g in (MODULE_GLOBS if globs is None else globs))


def port(display: int) -> int:
    return SPICE_BASE + max(1, min(int(display), 99))


def args(vm_id: str, target_vm: dict[str, Any], display: int) -> list[str]:
    """QEMU's SPICE arguments for a machine that has the desktop app turned on, else none."""
    if not spice_on(vm_id):
        return []
    if not module_present():
        logger.warning("[VM-%s] SPICE is on for this machine but QEMU's SPICE module is missing", vm_id)
        return []
    hda = "ich9-intel-hda" if target_vm.get("machine") == "q35" else "intel-hda"
    out = [
        "-spice",
        f"port={port(display)},addr=0.0.0.0,seamless-migration=off",
        "-audiodev",
        "spice,id=kbsnd0",
        "-device",
        f"{hda},id=kbhda0",
        "-device",
        "hda-duplex,audiodev=kbsnd0",
    ]
    if not target_vm.get("clipboard_channel"):  # its port name is the clipboard channel's: one or the other
        out += [
            "-chardev",
            "spicevmc,id=kbspice0,name=vdagent",
            "-device",
            "virtserialport,bus=qga-serial.0,chardev=kbspice0,name=com.redhat.spice.0",
        ]
    return out


def running_port(qmp: Qmp) -> int:
    """The SPICE port of the running machine, 0 when it started without SPICE."""
    reply = qmp("query-spice")
    info = reply.get("return") if isinstance(reply, dict) else None
    if not isinstance(info, dict) or not info.get("enabled"):
        return 0
    return int(info.get("port") or 0)


def one_time_password(qmp: Qmp) -> str:
    """Sets a fresh SPICE password on the running machine that stops working after a minute."""
    password = secrets.token_urlsafe(18)
    for command, arguments in (
        ("set_password", {"protocol": "spice", "password": password, "connected": "keep"}),
        ("expire_password", {"protocol": "spice", "time": f"+{PASSWORD_SECS}"}),
    ):
        reply = qmp(command, arguments)
        if not isinstance(reply, dict) or "error" in reply:
            raise RuntimeError(f"QEMU refused {command}")
    return password


def safe_host(host: str) -> str:
    """The address the browser used, without its port, when it is a plain host name or address."""
    host = (host or "").strip()
    if host.startswith("["):
        host = host[: host.find("]") + 1] if "]" in host else ""
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host if _HOST.match(host) else ""


def vv_file(name: str, host: str, spice_port: int, password: str) -> str:
    """A virt-viewer connection file; Remote Viewer deletes it once it has read it."""
    title = re.sub(r"[\r\n]", " ", name)[:64]
    return (
        "[virt-viewer]\n"
        "type=spice\n"
        f"host={host}\n"
        f"port={spice_port}\n"
        f"password={password}\n"
        f"title={title} - Kiboto\n"
        "delete-this-file=1\n"
        "toggle-fullscreen=shift+f11\n"
        "release-cursor=shift+f12\n"
        "secure-attention=ctrl+alt+end\n"
    )
