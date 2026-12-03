"""Shared pieces of the VMs rebuild tests (test_vmr_*)."""


def rec(vm_id, name, **kw):
    """A stored machine with every field the detail answer documents."""
    base = {
        "id": vm_id, "name": name, "description": "", "os_family": "linux", "state": "stopped", "vcpus": 1,
        "ram_gb": 1, "disk_size_gb": 10, "disk_format": "qcow2", "disk_bus": "virtio", "iso_path": None,
        "bridge": "nat", "mac": "52:54:00:00:00:0a", "autostart": False, "uptime_seconds": 0, "ip_address": "",
        "override_active": False, "host_shares": [], "secondary_disks": [], "boot_order": "disk",
        "firmware": "seabios", "machine": "pc", "video_adapter": "virtio-gpu", "tpm_enabled": False,
        "usb_passthrough": [], "pci_passthrough": [], "created_at": 1,
    }  # fmt: skip
    return {**base, **kw}
