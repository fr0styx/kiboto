"""A machine as the pages see it: its stored settings plus what is true right now.

Built on a copy, never written back: the list used to carry the address, uptime and error text
into vms.json, so a stopped machine kept its old address and the list and the connect dialog
disagreed (they read different fields). Here the address comes from one place (the guest agent,
then the ARP table, vm_guest) and only while the machine runs.
"""

from __future__ import annotations

import os
import re
import stat
from typing import Any

from backend.services import vm_guest, vm_host, vm_net, vm_nics, vm_pending, vm_stats, vm_store, vm_viewers

ALIVE = ("running", "paused", "shutting_down")
SRV = "srv."  # the server texts' key prefix in the locale files
LOG_TAIL_LINES = 20
_LIGHT_KEYS = (
    "id",
    "name",
    "state",
    "template",  # a template: the Templates section (vm_templates)
    "os_family",
    "acceleration",
    "uptime_seconds",
    "shutdown_waited_seconds",
    "turn_off_offered",
    "paused_at",
    "last_on_at",
    "save_failed",
    "moved_from",
    "compact_kept",
    "reclaim",
)
_ERROR_KINDS = (
    (re.compile(r"exited abnormally with return code (-?\d+)"), "srv.vmx_err_exit", "code"),
    (re.compile(r"core Kiboto image"), "srv.vmx_err_core", None),
    (re.compile(r"qemu-system-x86_64 binary not found"), "srv.vmx_err_no_qemu", None),
    (re.compile(r"(PCI device \S+ is on .*)"), "srv.vmx_err_pci", "text"),
    (
        re.compile(r"(The VM disk .*|The ready-made disk .*|Failed to initialize primary disk.*)"),
        "srv.vmx_err_disk",
        "text",
    ),
)


_LOG_STAMP = re.compile(r"^\[\d{4}-\d{2}-\d{2}[^\]]*\]\s*")


def _cause_line(text: str) -> str:
    """The line that says why: the log's "[date]" stamp dropped, and a header such as
    "QEMU start failure:" (a line that only introduces the next ones) skipped."""
    lines = [_LOG_STAMP.sub("", line.strip()).strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    return next((line for line in lines if not line.endswith(":")), lines[0] if lines else "")


def _tail(path: str, lines: int = LOG_TAIL_LINES) -> list[str]:
    """The last lines of a log, reading only its end (a machine's qemu.log grows for months)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 16384))
            text = f.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    return [line for line in text.splitlines()[-lines:] if line.strip()]


def error_view(vm: dict[str, Any]) -> dict[str, Any] | None:
    """{"text_key", "params", "log_tail"} from the machine's last error, or None."""
    vm_id = str(vm.get("id") or "")
    text = str(vm.get("last_error") or "").strip()
    try:
        tail = _tail(vm_store.vm_file(vm_id, "qemu_last_error.log"))
        if text and not tail:
            tail = _tail(vm_store.vm_file(vm_id, "qemu.log"))
    except ValueError:
        tail = []
    if not text and not tail:
        return None
    text = text or tail[-1]
    for pattern, key, param in _ERROR_KINDS:
        m = pattern.search(text)
        if m:
            return {"text_key": key, "params": {param: m.group(1)} if param else {}, "log_tail": tail, "text": text}
    first = _cause_line(text)[:300]
    return {"text_key": "srv.vmx_err_other", "params": {"text": first}, "log_tail": tail, "text": text}


def secure_boot_on(vm: dict[str, Any]) -> bool:
    """Secure Boot as chosen; machines made before the switch keep what they booted with (the
    secure-boot UEFI firmware on q35)."""
    if vm.get("firmware") != "uefi":
        return False
    if "secure_boot" in vm:
        return bool(vm["secure_boot"])
    return vm.get("machine") == "q35"


def tpm_state(vm: dict[str, Any]) -> str:
    if not vm.get("tpm_enabled"):
        return "off"
    return "ok" if vm_host._swtpm_binary() else "missing"


def boot_view(vm: dict[str, Any]) -> dict[str, Any]:
    order = vm.get("boot_order") or ("iso" if vm.get("iso_path") else "disk")
    if order == "iso" and not vm.get("iso_path"):
        order = "disk"  # no disc in it: it starts from its disk (vm_qemu gives -boot order=c)
    return {
        "order": order,
        "firmware": vm.get("firmware") or "seabios",
        "secure_boot": secure_boot_on(vm),
        "tpm": tpm_state(vm),
        "machine": vm.get("machine") or "pc",
        "iso_attached": bool(vm.get("iso_path")),
        "loadvm_next_start": vm.get("loadvm_next_start") or None,
    }


def autostart_view(vm: dict[str, Any]) -> dict[str, Any]:
    raw = vm.get("autostart")
    on = bool(raw.get("on")) if isinstance(raw, dict) else bool(raw)
    return {
        "on": on,
        "order": int(vm.get("autostart_order") or 0),
        "delay_s": int(vm.get("autostart_delay_s") or 0),
    }


def ssh_command(vm: dict[str, Any], ip: str | None) -> str:
    """ssh <ip>, or <user>@<ip> when the machine was made with a cloud-init user. No user is
    assumed: copying "ssh root@..." failed on every system that has no root sign-in."""
    if not ip:
        return ""
    user = str(vm.get("cloud_init_user") or "").strip()
    return f"ssh {user}@{ip}" if user else f"ssh {ip}"


def _ip(vm: dict[str, Any], running: bool) -> str | None:
    if not running:
        return None
    # the guest agent's answer (refreshed in the background), meanwhile the host's ARP table (a file read)
    mac = str(vm.get("mac") or "")
    return vm_guest._cached_vm_ip(vm) or (vm_guest._resolve_vm_ip_by_mac(mac) if mac else None) or None


def restart_view(vm_id: str, now: float | None = None) -> dict[str, Any]:
    """While a clean restart runs (vm_restart): {"restarting", "restart_how", "restart_late"}; late
    once it has waited RESTART_GRACE seconds, when the page offers "Force restart". {} otherwise."""
    import time

    wait = vm_store.RESTARTING.get(vm_id)
    if not wait:
        return {}
    waited = (time.time() if now is None else now) - float(wait.get("asked_at") or 0)
    return {
        "restarting": True,
        "restart_how": wait.get("how") or "power_button",
        "restart_late": bool(wait.get("late")) or waited >= vm_store.RESTART_GRACE,
    }


def light(vm: dict[str, Any], running: bool) -> dict[str, Any]:
    """What a refresh of the list needs, cheaply."""
    ip = _ip(vm, running)
    out = {k: vm.get(k) for k in _LIGHT_KEYS if k in vm}
    out.update(
        ip=ip,
        ip_address=ip or "",
        network=vm_net.view(vm, running),
        stats=vm_stats.stats(vm) if running else None,
        pending=vm_pending.changes(vm) if running else [],  # "Changes apply after a restart"
        viewers=vm_viewers.names(str(vm.get("id") or "")) if running else [],  # "used by Ana and Sam"
    )
    out.update(restart_view(str(vm.get("id") or "")))
    return out


def launcher(vm: dict[str, Any], console: bool) -> dict[str, Any]:
    """What a launcher (the Start menu) shows of a machine: name, the state vms.json keeps (Kiboto
    writes it on every start and stop), its OS kind for the icon, and whether this person may open
    its console. Nothing else is read: no guest agent, no process or machine folder, no disk."""
    return {
        "id": str(vm.get("id") or ""),
        "name": str(vm.get("name") or ""),
        "state": str(vm.get("state") or "stopped"),
        "os_family": str(vm.get("os_family") or ""),
        "console": console,
    }


def disk_used(vm: dict[str, Any], running: bool) -> int | None:
    """What the machine's disk takes on its pool now (the blocks its file holds; a qcow2 or sparse
    disk grows up to its size), or None. Read only while it runs, when its pool is awake: a page
    of a stopped machine must not wake a sleeping drive. A disk that is not a plain file (a block
    device) has no such number."""
    path = str(vm.get("disk_path") or "")
    if not running or not path:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    return int(st.st_blocks) * 512 if stat.S_ISREG(st.st_mode) else None


def full(vm: dict[str, Any], running: bool) -> dict[str, Any]:
    """The machine with everything the pages show."""
    out = dict(vm)
    out.update(light(vm, running))
    agent = vm_guest.agent_info(str(vm.get("id") or ""), running)
    out["agent"] = {"connected": bool(agent.get("connected")), "version": agent.get("version")}
    out["last_error"] = error_view(vm)
    out["boot"] = boot_view(vm)
    out["autostart"] = autostart_view(vm)
    out["ssh_command"] = ssh_command(vm, out["ip"])
    out["clipboard"] = {"channel": bool(vm.get("clipboard_channel"))}
    out["disk_bus"] = vm.get("disk_bus") or "virtio"
    # the machine's network adapters (vm_nics), first one first; one that did not get its bridge
    # while it runs says so (adapter 0 in "network")
    fell = set(vm.get("more_nics_fell_back") or []) if running else set()
    out["adapters"] = [{**a, "fell_back": a["index"] in fell} for a in vm_nics.adapters(vm)]
    out["disk_used_bytes"] = disk_used(vm, running)  # "41 of 128 GB used" on the machine's page
    # the readings kept while Kiboto runs, so a machine's page draws its graphs at once
    out["stats_history"] = vm_stats.history(str(vm.get("id") or "")) if running else None
    return out


def is_running(vm: dict[str, Any], alive) -> bool:
    return vm.get("state") in ALIVE and bool(alive(str(vm.get("id") or "")))


def strip_for_store(vm: dict[str, Any]) -> dict[str, Any]:
    """A machine as vms.json keeps it: none of the view's fields."""
    view = ("ip", "network", "stats", "agent", "boot", "clipboard", "held", "pending", "adapters")
    out = {k: v for k, v in vm.items() if k not in view}
    if isinstance(out.get("autostart"), dict):
        out["autostart"] = bool(out["autostart"].get("on"))
    if isinstance(out.get("last_error"), dict):
        out["last_error"] = out["last_error"].get("text")
    out.pop("ssh_command", None)
    return out


def refusal(status: int, detail: str, slug: str, key: str, params: dict[str, Any] | None = None):
    """An API error the VM page words itself: text_key and params beside the English detail (and
    the usual text, for the rest of the app's pages)."""
    from backend.errors import ApiError

    p = dict(params or {})
    return ApiError(status, detail, slug, text={"msg_key": key, "params": p}, extra={"text_key": key, "params": p})
