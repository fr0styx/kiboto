"""Which machines use each disc image (Disc images page, VMDiscs board): read from the machines'
saved settings only, never from a disk, so the list wakes nothing.

how says the use: "cd" (in the machine's CD drive), "drivers" (its second CD drive, the driver
disc) or "copy" (the machine was made from this ready-made disk or machine copy; its own disk is a
copy, so the file may go). A disc in a CD drive can't be deleted: the machine would lose it at its
next start, or while it runs.
"""

from __future__ import annotations

import os
from typing import Any

from backend.fsutil import read_json

CD_KEYS = (("iso_path", "cd"), ("driver_iso_path", "drivers"))


def _machines() -> list[dict[str, Any]]:
    from backend.services import vm_store

    saved = read_json(vm_store.VMS_CONFIG_FILE, default=None)
    return [v for v in saved or [] if isinstance(v, dict) and v.get("id")]


def _real(path: Any) -> str:
    return os.path.realpath(str(path)) if path else ""


def uses(vms: list[dict[str, Any]] | None = None) -> dict[str, list[dict[str, str]]]:
    """{real path or "name:<file name>": [{"id", "name", "how"}]} for every image a machine names."""
    out: dict[str, list[dict[str, str]]] = {}

    def add(key: str, vm: dict[str, Any], how: str) -> None:
        if key:
            out.setdefault(key, []).append({"id": str(vm["id"]), "name": str(vm.get("name") or vm["id"]), "how": how})

    for vm in _machines() if vms is None else vms:
        for field, how in CD_KEYS:
            add(_real(vm.get(field)), vm, how)
        add(_real(vm.get("disk_image_path")), vm, "copy")
        if vm.get("imported_from"):  # an import keeps only the file's name
            add(f"name:{os.path.basename(str(vm['imported_from']))}", vm, "copy")
    return out


def used_by(path: str, table: dict[str, list[dict[str, str]]]) -> list[dict[str, str]]:
    """The machines using one image, CD drives first."""
    found = [*table.get(_real(path), []), *table.get(f"name:{os.path.basename(path)}", [])]
    seen, out = set(), []
    for u in sorted(found, key=lambda u: u["how"] == "copy"):
        if (u["id"], u["how"]) not in seen:
            seen.add((u["id"], u["how"]))
            out.append(u)
    return out


def in_a_drive(path: str, vms: list[dict[str, Any]] | None = None) -> list[str]:
    """The names of the machines that have this image in a CD drive."""
    return [u["name"] for u in used_by(path, uses(vms)) if u["how"] != "copy"]
