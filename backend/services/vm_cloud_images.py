"""More cloud images for the download catalog (vm_catalog adds them after its own entries): Fedora
Cloud, Rocky Linux, AlmaLinux, Alpine, Arch and openSUSE Leap, each started with cloud-init's
NoCloud seed disc (vm_cloudinit) like the Ubuntu and Debian ones.

Every address and checksum was read from the project's own download server in December 2026: the
image's build is in its file name (never a "latest" or "current" alias), and checksum_url is the
signed or published checksum file the pinned checksum is in. family is the package manager the
image's first start uses (vm_cloud_recipes), as in the catalog's other entries.
"""

from __future__ import annotations

from typing import Any

_FEDORA = "https://download.fedoraproject.org/pub/fedora/linux/releases/45/Cloud/x86_64/images/"
_FEDORA_ARCHIVE = "https://archives.fedoraproject.org/pub/archive/fedora/linux/releases/45/Cloud/x86_64/images/"
_ROCKY = "https://dl.rockylinux.org/pub/rocky/10.3/images/x86_64/"
_ROCKY_VAULT = "https://dl.rockylinux.org/vault/rocky/10.3/images/x86_64/"
_ALMA = "https://repo.almalinux.org/almalinux/10.3/cloud/x86_64/images/"
_ALMA_VAULT = "https://vault.almalinux.org/10.3/cloud/x86_64/images/"
_ALPINE = "https://dl-cdn.alpinelinux.org/alpine/v3.25/releases/cloud/"
_ARCH = "https://geo.mirror.pkgbuild.com/images/v20261215.640028/"
_LEAP = "https://download.opensuse.org/distribution/leap/16.1/appliances/"
_LEAP_CONTENT = "https://downloadcontent.opensuse.org/distribution/leap/16.1/appliances/"

_READY = "without an installer: choose a user and an SSH key, and it is ready at its first start."
_SPECS = {"min_vcpus": 1, "min_ram_gb": 1.0, "min_disk_gb": 10, "recommended_bus": "virtio"}

MORE_CLOUD_IMAGES: list[dict[str, Any]] = [
    {
        "id": "fedora-45-cloud",
        "name": "Fedora Cloud 45",
        "distribution": "Fedora",
        "version": "45 (1.4)",
        "kind": "cloud",
        "category": "linux",
        "section": "server",
        "family": "dnf",
        "aliases": ["fedora", "red hat", "cloud-init", "cloud"],
        "badge": "Ready in a minute",
        "architecture": "x86_64",
        "kernel": "Linux",
        "description": f"Fedora {_READY}",
        "download_url": _FEDORA + "Fedora-Cloud-Base-Generic-45-1.4.x86_64.qcow2",
        "mirror_urls": [_FEDORA_ARCHIVE + "Fedora-Cloud-Base-Generic-45-1.4.x86_64.qcow2"],
        "filename": "Fedora-Cloud-Base-Generic-45-1.4.x86_64.qcow2",
        "size_bytes": 606732288,
        "size_formatted": "about 580 MB",
        "sha256": "50bdc5e70f6a24f540932d15411c1c6ae9fcfa40fb990d876d83c5cc823b2ad0",
        "checksum_url": _FEDORA + "Fedora-Cloud-45-1.4-x86_64-CHECKSUM",
        "recommended_specs": dict(_SPECS),
    },
    {
        "id": "rocky-10-cloud",
        "name": "Rocky Linux 10.3 cloud image",
        "distribution": "Rocky Linux",
        "version": "10.3 (20261112.0)",
        "kind": "cloud",
        "category": "linux",
        "section": "server",
        "family": "dnf",
        "aliases": ["rocky", "rhel", "red hat", "centos", "enterprise", "cloud-init", "cloud"],
        "badge": "Ready in a minute",
        "architecture": "x86_64",
        "kernel": "Linux",
        "description": f"Rocky Linux {_READY}",
        "download_url": _ROCKY + "Rocky-10-GenericCloud-Base-10.3-20261112.0.x86_64.qcow2",
        "mirror_urls": [_ROCKY_VAULT + "Rocky-10-GenericCloud-Base-10.3-20261112.0.x86_64.qcow2"],
        "filename": "Rocky-10-GenericCloud-Base-10.3-20261112.0.x86_64.qcow2",
        "size_bytes": 568000512,
        "size_formatted": "about 540 MB",
        "sha256": "68eae06d402c8b19e7dca06e85bdc43a3476089afa3ee20d93d0d43cf9871e9e",
        "checksum_url": _ROCKY + "Rocky-10-GenericCloud-Base-10.3-20261112.0.x86_64.qcow2.CHECKSUM",
        "recommended_specs": dict(_SPECS),
    },
    {
        "id": "almalinux-10-cloud",
        "name": "AlmaLinux 10.3 cloud image",
        "distribution": "AlmaLinux",
        "version": "10.3 (20261207.0)",
        "kind": "cloud",
        "category": "linux",
        "section": "server",
        "family": "dnf",
        "aliases": ["alma", "almalinux", "rhel", "red hat", "centos", "enterprise", "cloud-init", "cloud"],
        "badge": "Ready in a minute",
        "architecture": "x86_64",
        "kernel": "Linux",
        "description": f"AlmaLinux {_READY}",
        "download_url": _ALMA + "AlmaLinux-10-GenericCloud-10.3-20261207.0.x86_64.qcow2",
        "mirror_urls": [_ALMA_VAULT + "AlmaLinux-10-GenericCloud-10.3-20261207.0.x86_64.qcow2"],
        "filename": "AlmaLinux-10-GenericCloud-10.3-20261207.0.x86_64.qcow2",
        "size_bytes": 520749056,
        "size_formatted": "about 500 MB",
        "sha256": "b8efabfc602bc911b9345a004906b4bcc42e8ef164f9f207076ccd3305020c78",
        "checksum_url": _ALMA + "CHECKSUM",
        "recommended_specs": dict(_SPECS),
    },
    {
        "id": "alpine-325-cloud",
        "name": "Alpine Linux 3.25 cloud image",
        "distribution": "Alpine",
        "version": "3.25.1",
        "kind": "cloud",
        "category": "linux",
        "section": "server",
        "family": "apk",
        "aliases": ["alpine", "musl", "small", "cloud-init", "cloud"],
        "badge": "Very small",
        "architecture": "x86_64",
        "kernel": "Linux LTS",
        "description": f"A very small Alpine Linux {_READY}",
        # the cloud-init build ("cloudinit"; "tiny" builds use Alpine's own Tiny Cloud instead)
        "download_url": _ALPINE + "alpine-3.25.1-x86_64-cloudinit-r0.qcow2",
        "mirror_urls": [],
        "filename": "alpine-3.25.1-x86_64-cloudinit-r0.qcow2",
        "size_bytes": 172359680,
        "size_formatted": "about 165 MB",
        "sha512": (
            "4d63904efaf98fa2ac46b15a5ba5260e961e8638c328705ff410aa7246211d4c"
            "68c91b736d2a442b562cf3521ea7428b107a08d97b7de60db2610db8fd5bf641"
        ),
        "checksum_url": _ALPINE + "alpine-3.25.1-x86_64-cloudinit-r0.qcow2.sha512",
        "recommended_specs": {"min_vcpus": 1, "min_ram_gb": 0.5, "min_disk_gb": 2, "recommended_bus": "virtio"},
    },
    {
        "id": "arch-cloud",
        "name": "Arch Linux cloud image",
        "distribution": "Arch Linux",
        "version": "20261215.640028",
        "kind": "cloud",
        "category": "linux",
        "section": "server",
        "family": "pacman",
        "aliases": ["arch", "archlinux", "arch linux", "pacman", "cloud-init", "cloud"],
        "badge": "Rolling release",
        "architecture": "x86_64",
        "kernel": "Linux",
        "description": f"Arch Linux {_READY}",
        # Arch keeps about three months of image builds; the weekly catalog check says when to move on
        "download_url": _ARCH + "Arch-Linux-x86_64-cloudimg-20261215.640028.qcow2",
        "mirror_urls": [],
        "filename": "Arch-Linux-x86_64-cloudimg-20261215.640028.qcow2",
        "size_bytes": 569732096,
        "size_formatted": "about 545 MB",
        "sha256": "3de1de012f79d1a1f7b06be245563f37074f02502361016419e3dcb35e64cb29",
        "checksum_url": _ARCH + "Arch-Linux-x86_64-cloudimg-20261215.640028.qcow2.SHA256",
        "recommended_specs": dict(_SPECS),
    },
    {
        "id": "opensuse-leap-161-cloud",
        "name": "openSUSE Leap 16.1 cloud image",
        "distribution": "openSUSE",
        "version": "16.1 (Build4.15)",
        "kind": "cloud",
        "category": "linux",
        "section": "server",
        "family": "zypper",
        "aliases": ["opensuse", "suse", "leap", "cloud-init", "cloud"],
        "badge": "Ready in a minute",
        "architecture": "x86_64",
        "kernel": "Linux",
        "description": f"openSUSE Leap {_READY}",
        # the redirector picks a mirror, and a few refuse Kiboto: openSUSE's own server then
        "download_url": _LEAP + "Leap-16.1-Minimal-VM.x86_64-Cloud-Build4.15.qcow2",
        "mirror_urls": [_LEAP_CONTENT + "Leap-16.1-Minimal-VM.x86_64-Cloud-Build4.15.qcow2"],
        "filename": "Leap-16.1-Minimal-VM.x86_64-Cloud-Build4.15.qcow2",
        "size_bytes": 343408640,
        "size_formatted": "about 328 MB",
        "sha256": "676271de2bbdf4844edf577fb9e6614e3fb08e5756a36ede2075b08e5647236a",
        "checksum_url": _LEAP + "Leap-16.1-Minimal-VM.x86_64-Cloud-Build4.15.qcow2.sha256",
        "recommended_specs": dict(_SPECS),
    },
]
