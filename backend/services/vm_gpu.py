"""A graphics card in a machine: the parts of ADR 0013 that waited for real hardware.

Three choices for a PCI entry of a machine, each off until chosen, so machines made before start as
they did (a plain entry keeps `-device vfio-pci,host=…` where QEMU puts it):

- **All functions** (`all_functions`): the card goes with the other functions of its slot (the
  sound part that carries HDMI and DisplayPort audio, a USB-C controller on some cards) as ONE
  multifunction device, laid out as it sits in the NAS: function 0 first, with multifunction=on.
- **Primary GPU** (`primary`): the card is the machine's screen. A VGA-compatible card (class 0300)
  gets x-vga=on, so the legacy VGA ranges go to it and the firmware's first picture comes out of
  the card; the machine gets no emulated screen (-vga none). The browser console then shows no
  picture: Remote Desktop, Sunshine with Moonlight, or a monitor on the card do.
- **Its own vBIOS** (`rom`): QEMU gives the machine a copy of the card's ROM (romfile=), which some
  cards need to start in a machine. Kiboto OS reads it from the card (root op vm.read_rom: the
  sysfs `rom` file enabled, read and disabled again), or the person uploads a .rom file. Either way
  it is checked (size, the 55 AA signature, the PCI data structure, the card's maker) and kept in the
  machine's folder as rom-<slot>.rom.

A card with any choice gets a place of its own: on q35 a PCIe root port (kbgpu<n>), on the older
i440fx chipset a slot of the root bus (0x18 + n), which QEMU never fills by itself first.
"""

from __future__ import annotations

import os
import secrets
from typing import Any

from backend.config import logger
from backend.errors import SaidError
from backend.services import dir_fds, vm_host, vm_store
from backend.services import vm_passthrough as vp

SYS = "/sys"
ROM_MIN = 16 * 1024
ROM_MAX = 4 * 1024 * 1024
_FIRST_SLOT = 0x18  # i440fx: the root bus slots cards with choices take
_PORT_CHASSIS = 40  # q35: Kiboto's own root ports, numbered past any QEMU gives itself


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _base(slot: str, sys_root: str) -> str:
    return os.path.join(sys_root, "bus", "pci", "devices", vp.full_slot(slot))


def card_class(slot: str, sys_root: str = SYS) -> str:
    """The device's class code without 0x ("030000" for a VGA-compatible card), "" when unknown."""
    return _read(os.path.join(_base(slot, sys_root), "class")).lower().removeprefix("0x")


def is_display(slot: str, sys_root: str = SYS) -> bool:
    return card_class(slot, sys_root).startswith("03")


# --- QEMU's arguments ------------------------------------------------------------------------------
def primary_card(target_vm: dict[str, Any], sys_root: str = SYS) -> bool:
    """A display card is the machine's screen: then it gets no emulated one."""
    entries = vm_host._sanitize_pci_list(target_vm.get("pci_passthrough"))
    return any(e.get("primary") and is_display(e["slot"], sys_root) for e in entries)


def _choices(vm_id: str, entry: dict[str, Any], sys_root: str) -> str:
    """romfile= and x-vga=on for the card the person chose."""
    out = ""
    if entry.get("rom"):
        path = vm_store.vm_file(vm_id, vm_host.rom_name(entry["slot"]))
        if os.path.isfile(path):
            out += f",romfile={path}"
    if entry.get("primary") and card_class(entry["slot"], sys_root).startswith("0300"):
        out += ",x-vga=on"  # a VGA-compatible card only: QEMU refuses it on a 3D controller
    return out


def device_args(vm_id: str, target_vm: dict[str, Any], sys_root: str = SYS) -> list[str]:
    """The -device arguments of a machine's PCI entries."""
    entries = vm_host._sanitize_pci_list(target_vm.get("pci_passthrough"))
    whole = {s for e in entries if e.get("all_functions") for s in vm_host.pci_functions(e["slot"])}
    q35 = target_vm.get("machine") == "q35"
    out: list[str] = []
    for n, entry in enumerate(entries):
        slot = entry["slot"]
        if slot in whole and not entry.get("all_functions"):
            continue  # it goes with its card's other functions
        if not any(entry.get(k) for k in vm_host.PCI_OPTIONS):
            out += ["-device", f"vfio-pci,host={slot},id=vfio_pass_{n}"]
            continue
        funcs = vm_host.pci_functions(slot) if entry.get("all_functions") else [slot]
        if q35:
            port = _PORT_CHASSIS + n
            out += ["-device", f"pcie-root-port,id=kbgpu{n},chassis={port},slot={port},bus=pcie.0"]
            where = f"bus=kbgpu{n},addr=0x0"
        else:
            where = f"bus=pci.0,addr=0x{_FIRST_SLOT + n:x}"
        for i, func in enumerate(funcs):  # function 0 first: without it the machine sees none of them
            dev = f"vfio-pci,host={func},id=vfio_pass_{n}{f'_{i}' if i else ''},{where}.{i}"
            if i == 0 and len(funcs) > 1:
                dev += ",multifunction=on"
            if func == slot:
                dev += _choices(vm_id, entry, sys_root)
            out += ["-device", dev]
    return out


def with_rom(entries: Any, slot: str, on: bool) -> list[dict[str, Any]]:
    """The machine's PCI entries with the card's vBIOS mark set or taken off."""
    want = vp.full_slot(slot)
    out = vm_host._sanitize_pci_list(entries)
    for e in out:
        if vp.full_slot(e["slot"]) == want:
            if on:
                e["rom"] = True
            else:
                e.pop("rom", None)
    return out


def kept_marks(new: list[dict[str, Any]], old: Any) -> list[dict[str, Any]]:
    """A saved list keeps the vBIOS marks the machine had (only reading or uploading a file sets one)."""
    had = {e["slot"] for e in vm_host._sanitize_pci_list(old) if e.get("rom")}
    for e in new:
        e.pop("rom", None)
        if e["slot"] in had:
            e["rom"] = True
    return new


# --- the one-click Gaming PC -----------------------------------------------------------------------
def check_gaming(entries: list[dict[str, Any]], sys_root: str = SYS, run: vp.Run | None = None) -> None:
    """The Gaming PC's card: one graphics card a machine may have (the PCI page's refusals)."""
    if len(entries) != 1 or not is_display(entries[0]["slot"], sys_root):
        raise SaidError("Choose the graphics card for the Gaming PC.", "vmgpu_need_card")
    slot = vp.full_slot(entries[0]["slot"])
    why = vp.check_pci(slot, sys_root, run)
    if why:
        sentence, key = vp._PCI_WHY[why]
        raise SaidError(sentence.format(slot=slot), key, slot=slot)


# --- the card's vBIOS ------------------------------------------------------------------------------
def _pcir(data: bytes, at: int = 0) -> tuple[str, str] | None:
    """(vendor, device) from an expansion ROM image's PCI data structure starting at `at`."""
    if data[at : at + 2] != b"\x55\xaa" or len(data) < at + 0x1A:
        return None
    ptr = at + int.from_bytes(data[at + 0x18 : at + 0x1A], "little")
    if data[ptr : ptr + 4] != b"PCIR":
        return None
    vendor = int.from_bytes(data[ptr + 4 : ptr + 6], "little")
    device = int.from_bytes(data[ptr + 6 : ptr + 8], "little")
    return f"{vendor:04x}", f"{device:04x}"


def check_rom(data: bytes, vendor: str = "") -> dict[str, Any]:
    """A vBIOS file as a machine's firmware runs it, or SaidError saying what is wrong with it."""
    size = len(data)
    if not ROM_MIN <= size <= ROM_MAX:
        raise SaidError("A vBIOS file is 16 KB to 4 MB; this one is not.", "vmgpu_rom_size", size=size, low=16, high=4)
    found = _pcir(data)
    if found is None:
        later = data.find(b"\x55\xaa", 1, 1 << 20)
        while later > 0 and _pcir(data, later) is None:
            later = data.find(b"\x55\xaa", later + 1, 1 << 20)
        if later > 0:  # NVIDIA's flash tool and some sites save a header before the image
            raise SaidError(
                "The vBIOS starts after other bytes: remove everything before 55 AA.", "vmgpu_rom_header", skip=later
            )
        raise SaidError("This is not a vBIOS: it does not start with 55 AA.", "vmgpu_rom_signature")
    if not 0 < data[2] * 512 <= size:
        raise SaidError("The vBIOS's own size does not match the file: it is cut short.", "vmgpu_rom_short")
    if vendor and found[0] != vendor.lower().removeprefix("0x"):
        raise SaidError(
            "This vBIOS is for another maker's card.", "vmgpu_rom_vendor", rom=found[0], card=vendor.lower()[-4:]
        )
    return {"size": size, "vendor_id": found[0], "device_id": found[1]}


def card_vendor(slot: str, sys_root: str = SYS) -> str:
    return _read(os.path.join(_base(slot, sys_root), "vendor")).lower().removeprefix("0x")


def store_rom(vm_id: str, slot: str, data: bytes, owner: tuple[int, int] | None = None) -> str:
    """The file in the machine's folder, never through a link: the folder is walked with O_NOFOLLOW,
    the file is made new under a random name and renamed over the old one."""
    path = vm_store.vm_file(vm_id, vm_host.rom_name(slot))
    folder, name = os.path.split(path)
    fd = dir_fds.open_dir_nofollow(os.path.dirname(folder), os.path.basename(folder))
    try:
        tmp = f".{name}.{secrets.token_hex(4)}.new"
        # Kiboto's user and group only: QEMU (kiboto-vm, in Kiboto's group) reads it, nobody else
        out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640, dir_fd=fd)
        with os.fdopen(out, "wb") as f:
            f.write(data)
            os.fchmod(f.fileno(), 0o640)
            if owner:
                os.fchown(f.fileno(), *owner)
        os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
    finally:
        os.close(fd)
    return path


def drop_rom(vm_id: str, slot: str) -> bool:
    path = vm_store.vm_file(vm_id, vm_host.rom_name(slot))
    folder, name = os.path.split(path)
    fd = dir_fds.open_dir_nofollow(os.path.dirname(folder), os.path.basename(folder))
    try:
        if dir_fds.lstat_at(fd, name) is None:
            return False
        os.unlink(name, dir_fd=fd)
        return True
    finally:
        os.close(fd)


def _web_owner() -> tuple[int, int] | None:
    """Kiboto's web user, who keeps the machine's files, when root writes one for it."""
    import pwd

    from backend.services import web_user

    if os.geteuid() != 0:
        return None
    try:
        pw = pwd.getpwnam(web_user.USER)
    except KeyError:
        return None
    return pw.pw_uid, pw.pw_gid


def _sysfs_rom(base: str) -> bytes:
    """The card's ROM through sysfs: woken from its low-power state (a sleeping card reads as FF),
    the rom file enabled, read and disabled, the power setting put back."""
    rom, power = os.path.join(base, "rom"), os.path.join(base, "power", "control")
    if not os.path.exists(rom):
        raise SaidError("This card shows no vBIOS to read: upload its file instead.", "vmgpu_rom_none")
    was = _read(power)
    try:
        if was and was != "on":
            _write(power, "on")
        _write(rom, "1")
        try:
            with open(rom, "rb") as f:
                return f.read(ROM_MAX + 1)
        finally:
            _write(rom, "0")
    except OSError as e:
        raise SaidError(
            "The card did not give its vBIOS: upload its file instead.", "vmgpu_rom_unreadable", error=str(e)[:120]
        ) from e
    finally:
        if was and was != "on":
            try:
                _write(power, was)
            except OSError as e:
                logger.warning("[VM] the card's power setting could not be put back: %s", e)


def _machine_slots(vm_id: str) -> set[str]:
    """The cards the machine's record names (read as root reads a file another user may change)."""
    from backend.fsutil import read_json

    vms = read_json(vm_store.VMS_CONFIG_FILE, default=[])
    vm = next((v for v in vms if isinstance(v, dict) and v.get("id") == vm_id), None) if isinstance(vms, list) else None
    return {vp.full_slot(e["slot"]) for e in vm_host._sanitize_pci_list((vm or {}).get("pci_passthrough"))}


def read_rom_here(vm_id: str, slot: str, sys_root: str = SYS, run: vp.Run | None = None) -> dict[str, Any]:
    """Root: the vBIOS of a card a machine has, kept for that machine. Only a graphics card the PCI
    page lets machines have, held by vfio-pci (the NAS has let go of it), while its machine is off."""
    from backend.services import vm_unit

    slot = vp.full_slot(slot)
    vm_store.checked_vm_id(vm_id)
    if slot not in _machine_slots(vm_id):
        raise SaidError("The machine does not have this card.", "vmgpu_not_its_card", slot=slot)
    if not is_display(slot, sys_root):
        raise SaidError("Only a graphics card has a vBIOS to read.", "vmgpu_not_graphics", slot=slot)
    why = vp.check_pci(slot, sys_root, run)
    if why:
        sentence, key = vp._PCI_WHY[why]
        raise SaidError(sentence.format(slot=slot), key, slot=slot)
    base = _base(slot, sys_root)
    link = os.path.join(base, "driver")
    if not os.path.exists(link) or os.path.basename(os.path.realpath(link)) != "vfio-pci":
        raise SaidError(
            "This Kiboto still uses this card: start its machine once, or keep the card for machines from the start.",
            "vmgpu_rom_not_vfio",
            slot=slot,
        )
    if vm_unit.main_pid(vm_id) > 0:
        raise SaidError("Stop the machine first.", "vmgpu_rom_running")
    data = _sysfs_rom(base)
    info = check_rom(data, card_vendor(slot, sys_root))
    store_rom(vm_id, slot, data, _web_owner())
    logger.warning("[VM] the vBIOS of %s was read for machine %s (%s bytes)", slot, vm_id, info["size"])
    return {**info, "slot": slot}


def _kiboto_os() -> None:
    from backend import runtime

    if not runtime.managed_host():
        raise SaidError("Only Kiboto OS reads a card's vBIOS itself: upload its file instead.", "vmgpu_rom_only_os")


def read_rom_with_password(vm_id: str, slot: str, user_id: str, password: str, code: str) -> dict[str, Any]:
    """Root (door op vm.read_rom): the admin's password against the root service's own copy first
    (never the accounts file), as for the PCI page's other root work."""
    from backend.services import ssh_admin

    _kiboto_os()
    if not ssh_admin._reauth(user_id, password, code):
        raise PermissionError("The password or the code is not right.")
    return read_rom_here(str(vm_id), str(slot))


def read_rom(vm_id: str, slot: str, user_id: str, password: str, code: str = "") -> dict[str, Any]:
    """The web side: through the root service on Kiboto OS (done here where there is none)."""
    from backend import door

    _kiboto_os()
    return door.via(
        "vm.read_rom",
        read_rom_with_password,
        vm_id=vm_id,
        slot=vp.full_slot(slot),
        user_id=user_id,
        password=password,
        code=code,
    )


def save_upload(vm_id: str, slot: str, data: bytes, sys_root: str = SYS) -> dict[str, Any]:
    """An uploaded .rom for the card: checked against the card's maker, then kept like a read one."""
    info = check_rom(data, card_vendor(slot, sys_root))
    store_rom(vm_id, slot, data)
    return {**info, "slot": vp.full_slot(slot)}
