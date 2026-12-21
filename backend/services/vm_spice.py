"""A machine's screen with sound in a desktop app (virt-viewer / Remote Viewer) over SPICE (ADR 0017,
ADR 0031).

Off for every machine until someone turns it on for one (used from its next start). The machine
then starts with a SPICE server on a unix socket of its own (next to its VNC socket, never a TCP
port: a guest on private networking reaches the host's loopback as 10.0.2.2) and a sound card, and
with no password at all set: QEMU refuses every SPICE connection until Kiboto sets one. "Open in a
desktop app" hands out a .vv file whose `proxy=` is Kiboto's own web port: Remote Viewer asks it for
`CONNECT kb-<ticket>`, Kiboto speaks TLS with its own certificate authority's SPICE certificate and
pipes the stream to that machine's socket (services/spice_gate.py). The file is handed out only to
someone on the home network or the tailnet. A machine still running from before (a TCP port) gets
the old direct file until it restarts.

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
from backend.services import vm_unit

Qmp = Callable[..., dict[str, Any]]  # the machine's QMP command: qmp(command, arguments) -> reply

SPICE_BASE = 61000  # machines started before ADR 0031: SPICE_BASE + the machine's screen number (1-99)
PASSWORD_SECS = 60
SUBJECT = "Kiboto SPICE"  # the common name of the certificate Kiboto's SPICE side shows (local_tls)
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


def spice_socket(vm_id: str) -> str:
    """Where a machine's SPICE server listens (next to its VNC socket; reachable by Kiboto only)."""
    return os.path.join(vm_unit.vm_socket_dir(vm_id), f"{vm_id}-spice.sock")


# The screen as LZ pictures (what the browser view decodes; it has no GLZ), JPEG over slow links, sound
# compressed (ADR 0031 B2): the same for Remote Viewer and the browser.
COMPRESSION = (
    "image-compression=auto_lz,jpeg-wan-compression=auto,zlib-glz-wan-compression=never,playback-compression=on"
)


def wants_tablet(vm_id: str) -> bool:
    """A machine with SPICE on gets an absolute pointer (a USB tablet): the browser view and Remote
    Viewer point where the mouse is, with no pointer capture."""
    return spice_on(vm_id) and module_present()


def args(vm_id: str, target_vm: dict[str, Any]) -> list[str]:
    """QEMU's SPICE arguments for a machine that has the desktop app turned on, else none."""
    if not spice_on(vm_id):
        return []
    if not module_present():
        logger.warning("[VM-%s] SPICE is on for this machine but QEMU's SPICE module is missing", vm_id)
        return []
    hda = "ich9-intel-hda" if target_vm.get("machine") == "q35" else "intel-hda"
    out = [
        "-spice",
        f"unix=on,addr={spice_socket(vm_id)},seamless-migration=off,{COMPRESSION}",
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


def running_spice(qmp: Qmp) -> dict[str, Any]:
    """How the running machine serves SPICE: {"mode": "unix"} (started since ADR 0031), {"mode":
    "tcp", "port": n} (started before, until it restarts) or {"mode": ""} (no SPICE)."""
    reply = qmp("query-spice")
    info = reply.get("return") if isinstance(reply, dict) else None
    if not isinstance(info, dict) or not info.get("enabled"):
        return {"mode": "", "port": 0}
    if info.get("family") == "unix" or str(info.get("host") or "").startswith("/"):
        return {"mode": "unix", "port": 0}
    spice_port = int(info.get("port") or 0)
    return {"mode": "tcp" if spice_port else "", "port": spice_port}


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


def keep_password(qmp: Qmp) -> None:
    """The session's main channel is open: its later channels (sound, USB) still need the password."""
    qmp("expire_password", {"protocol": "spice", "time": "never"})


def drop_password(qmp: Qmp) -> None:
    """The session ended: a password nobody knows, already expired."""
    qmp("set_password", {"protocol": "spice", "password": secrets.token_urlsafe(24), "connected": "keep"})
    qmp("expire_password", {"protocol": "spice", "time": "now"})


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


def host_port(host: str) -> int:
    """The port in a Host header ("nas.local:8082", "[fd00::5]:8082"), 0 when it names none."""
    tail = (host or "").strip().rsplit("]", 1)[-1]
    if tail.count(":") != 1:
        return 0
    digits = tail.split(":", 1)[1]
    return int(digits) if digits.isdigit() and 0 < int(digits) < 65536 else 0


def vv_through_kiboto(name: str, ticket_hex: str, password: str, proxy: str, ca_pem: str, tls_port: int) -> str:
    """A virt-viewer file that reaches the machine through Kiboto's web port (ADR 0031): Remote
    Viewer asks `proxy` for CONNECT kb-<ticket>, then speaks TLS, checked against Kiboto's own
    certificate authority (`ca`, newlines written as \\n) and the certificate's name."""
    title = re.sub(r"[\r\n]", " ", name)[:64]
    ca = "\\n".join(line for line in ca_pem.strip().splitlines() if line)
    return (
        "[virt-viewer]\n"
        "type=spice\n"
        f"host=kb-{ticket_hex}\n"
        f"tls-port={tls_port}\n"
        f"password={password}\n"
        f"proxy={proxy}\n"
        f"ca={ca}\n"
        f"host-subject=CN={SUBJECT}\n"
        "secure-channels=all\n"
        f"title={title} - Kiboto\n"
        "delete-this-file=1\n"
        "toggle-fullscreen=shift+f11\n"
        "release-cursor=shift+f12\n"
        "secure-attention=ctrl+alt+end\n"
    )
