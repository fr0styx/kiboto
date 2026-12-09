"""The systems Kiboto offers to download for virtual machines, each pinned to one file and its
checksum as the vendor publishes it (read from the vendor's own checksum file on 3 Dec 2026).

kind says how a file is used: "installer" (a disc to install from), "disk" (a ready-made disk the
machine starts from), "cloud" (a cloud image, started with a cloud-init seed), "drivers" (a second
disc, virtio-win for Windows) and "guided" (Windows: no download by Kiboto; the person saves the
file from Microsoft's page into the ISO folder, and the entry finds it there).

An address that moves when a newer build comes out is never used: an older point release moves to
an archive, so mirror_urls says where it goes.
"""

from __future__ import annotations

import fnmatch
from typing import Any

WINDOWS_GUIDED_URL = "https://www.microsoft.com/software-download/windows11"

CATALOG: list[dict[str, Any]] = [
    {
        "id": "ubuntu-2404",
        "name": "Ubuntu Server 24.04.5 LTS",
        "distribution": "Ubuntu",
        "version": "24.04.5",
        "kind": "installer",
        "category": "linux",
        "badge": "Long-term support",
        "architecture": "x86_64",
        "kernel": "Linux 6.8",
        "description": "Ubuntu's server system with five years of updates.",
        "download_url": "https://releases.ubuntu.com/24.04.5/ubuntu-24.04.5-live-server-amd64.iso",
        "mirror_urls": ["https://old-releases.ubuntu.com/releases/24.04.5/ubuntu-24.04.5-live-server-amd64.iso"],
        "filename": "ubuntu-24.04.5-live-server-amd64.iso",
        "size_bytes": 0,
        "size_formatted": "3.8 GB",
        "sha256": "97f3d7ffb032c3eb3b23d2c8be9cc76e60c2c1f2c0146ba5ba9fe01cafae0fd8",
        "recommended_specs": {"min_vcpus": 2, "min_ram_gb": 2.0, "min_disk_gb": 25, "recommended_bus": "virtio"},
    },
    {
        "id": "debian-13",
        "name": "Debian 13.8 (Trixie) network installer",
        "distribution": "Debian",
        "version": "13.8.0",
        "kind": "installer",
        "category": "linux",
        "badge": "Stable",
        "architecture": "x86_64",
        "kernel": "Linux 6.12 LTS",
        "description": "A small installer that fetches the rest of Debian while it installs.",
        "download_url": "https://cdimage.debian.org/cdimage/release/13.8.0/amd64/iso-cd/debian-13.8.0-amd64-netinst.iso",
        "mirror_urls": [
            "https://cdimage.debian.org/cdimage/archive/13.8.0/amd64/iso-cd/debian-13.8.0-amd64-netinst.iso"
        ],
        "filename": "debian-13.8.0-amd64-netinst.iso",
        "size_bytes": 0,
        "size_formatted": "758 MB",
        "sha256": "3770c7a54890f7574a68a8b402e553806a81d6bccfb379554caad3a9a857931e",
        "recommended_specs": {"min_vcpus": 1, "min_ram_gb": 1.0, "min_disk_gb": 10, "recommended_bus": "virtio"},
    },
    {
        "id": "fedora-45",
        "name": "Fedora Server 45",
        "distribution": "Fedora",
        "version": "45",
        "kind": "installer",
        "category": "linux",
        "badge": "Newest software",
        "architecture": "x86_64",
        "kernel": "Linux",
        "description": "Fedora's server system with Cockpit for running it from a browser.",
        "download_url": "https://download.fedoraproject.org/pub/fedora/linux/releases/45/Server/x86_64/iso/Fedora-Server-dvd-x86_64-45-1.4.iso",
        "mirror_urls": [
            "https://archives.fedoraproject.org/pub/archive/fedora/linux/releases/45/Server/x86_64/iso/Fedora-Server-dvd-x86_64-45-1.4.iso"
        ],
        "filename": "Fedora-Server-dvd-x86_64-45-1.4.iso",
        "size_bytes": 4100390912,
        "size_formatted": "3.8 GB",
        "sha256": "fcc0f623708ddbd7656df152510ba018bad618bfc99879e73809255fb11a48ff",
        "recommended_specs": {"min_vcpus": 2, "min_ram_gb": 2.0, "min_disk_gb": 20, "recommended_bus": "virtio"},
    },
    {
        "id": "alpine-324",
        "name": "Alpine Linux 3.24.4",
        "distribution": "Alpine",
        "version": "3.24.4",
        "kind": "installer",
        "category": "linux",
        "badge": "Very small",
        "architecture": "x86_64",
        "kernel": "Linux LTS",
        "description": "A very small system that needs little memory.",
        "download_url": "https://dl-cdn.alpinelinux.org/alpine/v3.24/releases/x86_64/alpine-standard-3.24.4-x86_64.iso",
        "mirror_urls": [],
        "filename": "alpine-standard-3.24.4-x86_64.iso",
        "size_bytes": 0,
        "size_formatted": "about 300 MB",
        "sha256": "92e3e4e4c6b8e265a889278de2a633c0f1456ca52820952666ecb395c3d23582",
        "recommended_specs": {"min_vcpus": 1, "min_ram_gb": 0.5, "min_disk_gb": 4, "recommended_bus": "virtio"},
    },
    {
        "id": "truenas-scale",
        "name": "TrueNAS Community Edition 25.10.8",
        "distribution": "TrueNAS",
        "version": "25.10.8",
        "kind": "installer",
        "category": "storage",
        "badge": "Storage system",
        "architecture": "x86_64",
        "kernel": "Linux",
        "description": "A storage system with ZFS pools, to try out or test with.",
        "download_url": "https://download.sys.truenas.net/TrueNAS-SCALE-Goldeye/25.10.8/TrueNAS-SCALE-25.10.8.iso",
        "mirror_urls": [],
        "filename": "TrueNAS-SCALE-25.10.8.iso",
        "size_bytes": 0,
        "size_formatted": "about 2 GB",
        "sha256": "af5c8cea73d6258429aa0cad4b1a30732bd85db36b1ce9ce14a55be8f419d7bc",
        "recommended_specs": {"min_vcpus": 2, "min_ram_gb": 8.0, "min_disk_gb": 32, "recommended_bus": "virtio"},
    },
    {
        "id": "virtio-win",
        "name": "VirtIO drivers for Windows 0.1.262",
        "distribution": "VirtIO",
        "version": "0.1.262",
        "kind": "drivers",
        "category": "drivers",
        "badge": "Windows drivers",
        "architecture": "x86_64 / x86",
        "kernel": "WHQL Signed",
        "description": "Drivers Windows needs for the machine's fast disk and network.",
        "download_url": "https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/archive-virtio/virtio-win-0.1.262-2/virtio-win-0.1.262.iso",
        "mirror_urls": [],
        "filename": "virtio-win-0.1.262.iso",
        "size_bytes": 725135360,  # measured 16 Nov 2026 with the pinned checksum (VMs report 19)
        "size_formatted": "692 MB",
        "sha256": "bdc2ad1727a08b6d8a59d40e112d930f53a2b354bdef85903abaad896214f0a3",
        "recommended_specs": {"min_vcpus": 1, "min_ram_gb": 0.5, "min_disk_gb": 1, "recommended_bus": "sata"},
    },
    {
        "id": "haos",
        "name": "Home Assistant OS 18.4",
        "distribution": "Home Assistant",
        "version": "18.4",
        "kind": "disk",
        "category": "appliance",
        "badge": "Ready-made disk",
        "architecture": "x86_64",
        "kernel": "UEFI",
        "description": "Home Assistant's own system as a ready-made disk: no installer, it starts straight away.",
        # it finds lights, speakers and sensors only on the home network: a new machine joins it
        "network": "home",
        "download_url": "https://github.com/home-assistant/operating-system/releases/download/18.4/haos_ova-18.4.qcow2.xz",
        "mirror_urls": [],
        "filename": "haos_ova-18.4.qcow2.xz",
        "unpack": "xz",
        "size_bytes": 508539728,  # GitHub's asset size and digest
        "size_formatted": "485 MB",
        "sha256": "756ec485b1b153099ca53e88a5eebd63a801d56b791afe5c6d63ef94a35dc02d",
        "recommended_specs": {"min_vcpus": 2, "min_ram_gb": 2.0, "min_disk_gb": 32, "recommended_bus": "virtio"},
    },
    {
        "id": "openwrt",
        "name": "OpenWrt 25.12.6",
        "distribution": "OpenWrt",
        "version": "25.12.6",
        "kind": "disk",
        "category": "appliance",
        "badge": "Router",
        "architecture": "x86_64",
        "kernel": "UEFI",
        "description": "A router system as a ready-made disk (x86-64, UEFI).",
        "download_url": "https://downloads.openwrt.org/releases/25.12.6/targets/x86/64/openwrt-25.12.6-x86-64-generic-squashfs-combined-efi.img.gz",
        "mirror_urls": [],
        "filename": "openwrt-25.12.6-x86-64-generic-squashfs-combined-efi.img.gz",
        "unpack": "gz",
        "size_bytes": 0,
        "size_formatted": "12 MB",
        "sha256": "61a550501581023f5f27817a5ec36edeb574e549483c47720e41d366be0bbf05",
        "recommended_specs": {"min_vcpus": 1, "min_ram_gb": 0.5, "min_disk_gb": 1, "recommended_bus": "virtio"},
    },
    {
        "id": "ubuntu-2404-cloud",
        "name": "Ubuntu 24.04 LTS cloud image",
        "distribution": "Ubuntu",
        "version": "24.04 (20261017)",
        "kind": "cloud",
        "category": "linux",
        "badge": "Ready in a minute",
        "architecture": "x86_64",
        "kernel": "Linux 6.8",
        "description": "Ubuntu without an installer: choose a user and an SSH key, and it is ready at its first start.",
        "download_url": "https://cloud-images.ubuntu.com/releases/noble/release-20261017/ubuntu-24.04-server-cloudimg-amd64.img",
        "mirror_urls": [],
        "filename": "ubuntu-24.04-server-cloudimg-amd64-20261017.img",
        "size_bytes": 0,
        "size_formatted": "about 600 MB",
        "sha256": "04e8f2461a16a44e78a370284471f29616cdd9baf1893df25807b71f985b6c94",
        "recommended_specs": {"min_vcpus": 1, "min_ram_gb": 1.0, "min_disk_gb": 10, "recommended_bus": "virtio"},
    },
    {
        "id": "debian-13-cloud",
        "name": "Debian 13 cloud image",
        "distribution": "Debian",
        "version": "13 (20261130-2678)",
        "kind": "cloud",
        "category": "linux",
        "badge": "Ready in a minute",
        "architecture": "x86_64",
        "kernel": "Linux 6.12 LTS",
        "description": "Debian without an installer: choose a user and an SSH key, and it is ready at its first start.",
        "download_url": "https://cloud.debian.org/images/cloud/trixie/20261130-2678/debian-13-genericcloud-amd64-20261130-2678.qcow2",
        "mirror_urls": [],
        "filename": "debian-13-genericcloud-amd64-20261130-2678.qcow2",
        "size_bytes": 0,
        "size_formatted": "about 350 MB",
        # Debian publishes SHA-512 only for its cloud images
        "sha512": (
            "f5bb8e84eb2b99de53f38b2cfaad68364bdcebace3007235c367678f03b628d1"
            "8b09fc20ee214c25c85a6f3e6eb4cdb68fce9978337e8939ca1f35d76ecf8407"
        ),
        "recommended_specs": {"min_vcpus": 1, "min_ram_gb": 1.0, "min_disk_gb": 10, "recommended_bus": "virtio"},
    },
    {
        "id": "windows-11",
        "name": "Windows 11",
        "distribution": "Windows",
        "version": "",
        "kind": "guided",
        "category": "windows",
        "badge": "From Microsoft",
        "architecture": "x86_64",
        "kernel": "",
        "description": "Microsoft offers the Windows 11 disc on its own page. Save it into the ISO folder and Kiboto finds it.",
        "download_url": "",
        "guided_url": WINDOWS_GUIDED_URL,
        "find": ["Win11*.iso", "Windows11*.iso", "Windows 11*.iso", "*win11*.iso"],
        "mirror_urls": [],
        "filename": "",
        "size_bytes": 0,
        "size_formatted": "about 7 GB",
        "recommended_specs": {"min_vcpus": 2, "min_ram_gb": 4.0, "min_disk_gb": 64, "recommended_bus": "sata"},
    },
]


def entry(catalog_id: str) -> dict[str, Any] | None:
    return next((c for c in CATALOG if c["id"] == catalog_id), None)


def kept_name(item: dict[str, Any]) -> str:
    """The file's name once downloaded and unpacked."""
    name = str(item.get("filename") or "")
    unpack = item.get("unpack")
    return name[: -len("." + unpack)] if unpack and name.endswith("." + unpack) else name


def found_guided(item: dict[str, Any], isos: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The file a person saved for a guided entry (Windows), newest first."""
    patterns = [p.lower() for p in item.get("find") or []]
    hits = [i for i in isos if any(fnmatch.fnmatch(str(i.get("name") or "").lower(), p) for p in patterns)]
    return max(hits, key=lambda i: i.get("mtime") or 0) if hits else None


def with_local_state(isos: list[dict[str, Any]], disks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each entry with "downloaded" and the file's path when it is in the installer folders."""
    by_name = {str(i["name"]).lower(): i for i in [*isos, *disks]}
    out = []
    for item in CATALOG:
        e = dict(item)
        if item["kind"] == "guided":
            hit = found_guided(item, isos)
        else:
            hit = by_name.get(kept_name(item).lower()) or by_name.get(str(item["filename"]).lower())
        e["downloaded"] = bool(hit)
        e["path"] = hit["path"] if hit else None
        out.append(e)
    return out


def find_local(catalog_id: str, files: list[dict[str, Any]]) -> str | None:
    item = entry(catalog_id)
    if not item:
        return None
    if item["kind"] == "guided":
        hit = found_guided(item, files)
        return hit["path"] if hit else None
    want = kept_name(item).lower()
    return next((f["path"] for f in files if str(f.get("name") or "").lower() == want), None)
