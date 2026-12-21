"""One-click machines: what a preset sets, on top of what the person chose.

- windows11: UEFI with Secure Boot on the q35 chipset, a TPM, the disk on SATA (Windows Setup sees it
  without drivers; virtio is the faster choice once the driver disc is in), and the virtio-win driver
  disc attached when it is in the installer folders.
- home_assistant: Home Assistant OS's ready-made disk, UEFI without Secure Boot (HAOS does not
  start with it), a virtio disk and network on the home bridge, and the USB sticks chosen.
- cloud: one of the catalog's cloud images as the disk, started with a cloud-init seed disc
  (vm_cloudinit) that makes the user and puts the SSH keys in.
- router: a router and firewall (OPNsense from the catalog, or pfSense from a disc the person
  brings: Netgate's installer needs an account, so Kiboto downloads none). It must have two
  networks, two adapters (WAN and LAN) or a passed-through network card for the WAN; it starts
  with the NAS, at once and before every other machine (starts_first).
- android: an Android-x86 or BlissOS disc the person saved into the installer folders (Kiboto
  bundles and downloads none), UEFI without Secure Boot, a SATA disk (every Android-x86 installer
  sees it), the standard virtio screen (std VGA fallback inside) and a tablet pointer, so the mouse
  lands where it points on the console.
- gaming: Windows 11 as above, with a graphics card the person picks (one the PCI page lets machines
  have) handed over whole with its sound part (vm_gpu "all functions"), and Windows' speed settings
  on (vm_hyperv). The picture reaches the person through a game streamer they install in Windows
  (Sunshine, played with Moonlight); Kiboto bundles neither.

A setting the person sent is kept; a preset only fills what was left out.
"""

from __future__ import annotations

from typing import Any

from backend.services import vm_catalog

WINDOWS11 = {
    "os_family": "windows",
    "firmware": "uefi",
    "machine": "q35",
    "secure_boot": True,
    "tpm_enabled": True,
    "disk_bus": "sata",
    "video_adapter": "vga",
    "boot_order": "iso",
}
HOME_ASSISTANT = {
    "os_family": "linux",
    "firmware": "uefi",
    "machine": "q35",
    "secure_boot": False,
    "disk_bus": "virtio",
    "boot_order": "disk",
    "iso_path": None,
}
CLOUD = {
    "os_family": "linux",
    "firmware": "uefi",
    "machine": "q35",
    "secure_boot": False,
    "disk_bus": "virtio",
    "boot_order": "disk",
}
ANDROID = {
    "os_family": "linux",
    "firmware": "uefi",
    "machine": "q35",
    "secure_boot": False,
    "disk_bus": "sata",
    "video_adapter": "virtio-gpu",
    "boot_order": "iso",
    "tablet_input": True,
}
GAMING = {**WINDOWS11, "windows_speed": True}
ROUTER = {
    "os_family": "bsd",
    "firmware": "seabios",
    "disk_bus": "virtio",
    "video_adapter": "vga",
    "boot_order": "iso",
    "autostart": True,
    "autostart_order": 0,
    "autostart_delay_s": 0,
}
ROUTER_CATALOG_ID = "opnsense"  # the catalog's OPNsense installer (vm_catalog)
# the file names Android-x86, BlissOS and their kin publish their discs under
ANDROID_FIND = ["android-x86*.iso", "bliss*.iso", "*android*.iso"]
# The sizes a preset starts from when none was sent (the page starts from the same). A size the
# person sent is kept, a smaller one too, as every setting they send: these are starting points,
# not limits ("override_limits" is about this NAS's free memory, not about these).
MINIMUMS = {
    "windows11": {"vcpus": 2, "ram_gb": 4.0, "disk_size_gb": 64},
    "home_assistant": {"vcpus": 2, "ram_gb": 2.0, "disk_size_gb": 32},
    "cloud": {"vcpus": 1, "ram_gb": 1.0, "disk_size_gb": 10},
    "android": {"vcpus": 2, "ram_gb": 4.0, "disk_size_gb": 32},
    "gaming": {"vcpus": 4, "ram_gb": 8.0, "disk_size_gb": 128},
    "router": {"vcpus": 2, "ram_gb": 4.0, "disk_size_gb": 20},
}
BASES = {
    "windows11": WINDOWS11,
    "gaming": GAMING,
    "home_assistant": HOME_ASSISTANT,
    "cloud": CLOUD,
    "android": ANDROID,
    "router": ROUTER,
}
CLOUD_IMAGES = tuple(e["id"] for e in vm_catalog.CATALOG if e["kind"] == "cloud")  # Ubuntu's first


class PresetError(ValueError):
    def __init__(self, text: str, text_key: str, **params: Any):
        super().__init__(text)
        self.text_key = text_key
        self.params = params


def _files(isos: list[dict[str, Any]], disks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [*isos, *disks]


def apply(
    preset: str | None, fields: dict[str, Any], sent: set[str], isos: list[dict[str, Any]], disks: list[dict[str, Any]]
) -> dict[str, Any]:
    """The new machine's fields with the preset's filled in. PresetError when a file it needs is
    not in the installer folders yet (the page offers the download)."""
    if not preset:
        return fields
    out = dict(fields)
    base = BASES[preset]
    for key, value in base.items():
        if key not in sent or key in ("machine", "firmware"):
            out[key] = value
    for key, least in MINIMUMS[preset].items():
        if key not in sent:
            out[key] = max(out.get(key) or 0, least)
    files = _files(isos, disks)
    if preset in ("windows11", "gaming"):
        _windows(out, sent, files)
        if preset == "gaming":  # the card goes whole: its sound part carries the HDMI and DisplayPort audio
            out["pci_passthrough"] = [{**p, "all_functions": True} for p in out.get("pci_passthrough") or []]
    elif preset == "home_assistant":
        _home_assistant(out, sent, files)
    elif preset == "android":
        _android(out, sent, isos)
    elif preset == "router":
        _router(out, sent, files)
    else:
        _cloud(out, files)
    out["preset"] = preset
    return out


def _windows(out: dict[str, Any], sent: set[str], files: list[dict[str, Any]]) -> None:
    if "iso_path" not in sent or not out.get("iso_path"):
        found = vm_catalog.find_local("windows-11", files)
        out["iso_path"] = found or out.get("iso_path")
    if "driver_iso_path" not in sent or not out.get("driver_iso_path"):
        drivers = [f for f in files if str(f.get("name") or "").lower().startswith("virtio-win")]
        out["driver_iso_path"] = max(drivers, key=lambda f: f.get("mtime") or 0)["path"] if drivers else None
    if not out.get("iso_path"):
        raise PresetError(
            "Save the Windows 11 disc from Microsoft's page into the ISO folder first.",
            "srv.vmx_preset_no_windows",
            url=vm_catalog.WINDOWS_GUIDED_URL,
        )


def _android(out: dict[str, Any], sent: set[str], isos: list[dict[str, Any]]) -> None:
    if "iso_path" not in sent or not out.get("iso_path"):
        found = vm_catalog.found_guided({"find": ANDROID_FIND}, isos)
        out["iso_path"] = found["path"] if found else None
    if not out.get("iso_path"):
        raise PresetError("Save an Android-x86 or BlissOS disc into the ISO folder first.", "srv.vmx_preset_no_android")


def _router(out: dict[str, Any], sent: set[str], files: list[dict[str, Any]]) -> None:
    """OPNsense from the catalog unless the person chose a disc of their own (pfSense); two
    networks, one of them may be a network card of its own; first in the start order."""
    from backend.services import vm_nics

    if "iso_path" not in sent or not out.get("iso_path"):
        out["iso_path"] = vm_catalog.find_local(ROUTER_CATALOG_ID, files)
    if not out.get("iso_path"):
        raise PresetError("Download OPNsense first.", "srv.vmx_preset_no_image", name="OPNsense")
    cards = [d for d in out.get("pci_passthrough") or [] if isinstance(d, dict) and d.get("slot")]
    if len(vm_nics.adapters(out)) + len(cards) < 2:
        raise PresetError(
            "A router needs two networks: one to your internet modem (WAN) and your home network (LAN).",
            "srv.vmx_preset_router_two",
        )
    out["starts_first"] = True  # before every other machine when the NAS starts (vm_qemu.autostart_plan)


def _home_assistant(out: dict[str, Any], sent: set[str], files: list[dict[str, Any]]) -> None:
    if "disk_image_path" not in sent or not out.get("disk_image_path"):
        out["disk_image_path"] = vm_catalog.find_local("haos", files)
    if not out.get("disk_image_path"):
        raise PresetError("Download Home Assistant OS first.", "srv.vmx_preset_no_image", name="Home Assistant OS")


def _cloud(out: dict[str, Any], files: list[dict[str, Any]]) -> None:
    image_id = str(out.get("cloud_image_id") or CLOUD_IMAGES[0])
    if image_id not in CLOUD_IMAGES:
        raise PresetError("Choose a cloud image from the catalog.", "srv.vmx_preset_bad_cloud")
    path = vm_catalog.find_local(image_id, files)
    if not path:
        name = (vm_catalog.entry(image_id) or {}).get("name") or image_id
        raise PresetError(f"Download {name} first.", "srv.vmx_preset_no_image", name=name)
    out["disk_image_path"] = path
    out["iso_path"] = None  # the seed disc is attached once the machine has its folder
    out["cloud_image_id"] = image_id
