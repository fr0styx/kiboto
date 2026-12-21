"""Copying machines: a clone beside the original, an export to take elsewhere (OVA or qcow2), and an
import of a machine made elsewhere (OVA/OVF, VMware vmdk, VirtualBox vdi, Hyper-V vhdx, qcow2, raw).

Each runs as a job with progress (qemu-img convert -p). A clone or export needs the machine off:
its disks must hold still while they are read.

A linked clone shares the original's system disk instead of copying it. A machine in a dataset or
subvolume of its own (Kiboto OS's default) is copied by the storage (vm_places.link): a ZFS clone of
a snapshot of its dataset, or a btrfs snapshot of its subvolume; a disk kept outside its folder is
copied as for a full clone. Elsewhere the system disk becomes a read-only base (in the machines'
folder, _bases), and the original and the clone each write to a small disk of their own on top of
it. Neither can then change what the other sees. A base is removed with the last machine that uses
it; a ZFS snapshot with its copy's dataset.

A copy shows the machine as it is when the copy is made. A machine already on a base (it has linked
copies, or is one) shares that base again only while nothing was written on top of it (a template
never is). Once it has changed, a fresh base is read from its whole disk in a job (as much room as
a full copy): the new copy and the machine itself go on top of it, and the machine can't start
until then. The old base is never rewritten; it goes when no machine uses it any more.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import stat
import tarfile
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any

from backend.config import DATA_DIR, logger
from backend.services import pool_places, vm_names, vm_nics, vm_places, vm_store, vm_tools

IMPORT_EXTS = (".ova", ".ovf", ".vmdk", ".vdi", ".vhdx", ".vhd", ".qcow2", ".img", ".raw")
QEMU_FORMATS = vm_tools.QEMU_FORMATS
BASES = "_bases"
_RASD = "{http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/CIM_ResourceAllocationSettingData}"
_OVF = "{http://schemas.dmtf.org/ovf/envelope/1}"


LINKED_PLACE = "A linked clone needs the system disk in the machine's own folder: make a full clone."


class CopyRefused(ValueError):
    def __init__(self, text: str, text_key: str, **params: Any):
        super().__init__(text)
        self.text_key = text_key
        self.params = params


Progress = Callable[[float, str], None]


def _vm_dir(vm_id: str) -> str:
    return os.path.dirname(vm_store.vm_file(vm_id, "x"))


def _mac() -> str:
    return "52:54:00:" + ":".join(f"{os.urandom(1)[0]:02x}" for _ in range(3))


def _job(
    kind: str,
    title: str,
    name: str,
    owner: str | None,
    work: Callable[[Progress, Callable[[], bool]], None],
    new_vm: str | None = None,
    hold: str | None = None,
) -> str:
    """Runs work(progress, cancelled) on a thread as a job of the Jobs centre; the job's id. A new
    machine whose disks the job fills is marked "cloning" with the job meanwhile, and taken away
    again when the job fails. The machine `hold` (whose disk the job reads and then replaces) is
    marked too, so it neither starts nor changes meanwhile."""
    from backend.services import vm_qemu
    from backend.services.jobs import job_manager

    stop = threading.Event()
    job = job_manager.register(
        kind, title, owner=owner, cancel=stop.set, title_id=f"jobs.t.{kind}", title_params={"name": name}
    )
    for vm_id in (new_vm, hold):
        if vm_id:
            vm_qemu.save_fields(vm_id, {"cloning": job.id})

    def run() -> None:
        try:
            work(lambda pct, what: job_manager.update(job.id, percent=round(pct, 1), detail=what), stop.is_set)
            if new_vm:
                vm_qemu.save_fields(new_vm, {}, ("cloning",))
            job_manager.finish(job.id, "done")
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[VM %s] %s: %s", kind, name, e)
            if new_vm:
                _forget_new(new_vm)
            job_manager.finish(
                job.id,
                "cancelled" if stop.is_set() else "error",
                error=str(e),
                error_id=f"srv.vmx_{kind}_failed",
                error_params={"error": str(e)},
            )
        finally:
            if hold:
                vm_qemu.save_fields(hold, {}, ("cloning",))

    threading.Thread(target=run, daemon=True, name=f"{kind}-{name}").start()
    return job.id


def _converter(progress: Progress, cancelled: Callable[[], bool], steps: list[tuple[str, int]]):
    """A convert() that reports the whole job's progress: each step weighted by its file's size."""
    total = float(sum(max(1, w) for _, w in steps)) or 1.0
    done = {"w": 0.0}

    def convert(src: str, dst: str, fmt: str, weight: int, label: str, **kw: Any) -> None:
        base = done["w"]
        vm_tools.convert(
            src,
            dst,
            fmt,
            on_progress=lambda p: progress((base + max(1, weight) * p / 100.0) / total * 100.0, label),
            cancelled=cancelled,
            **kw,
        )
        done["w"] += max(1, weight)

    return convert


def _unique(name: str, vms: list[dict[str, Any]]) -> str:
    try:
        name = vm_names.checked(name)
    except vm_names.NameRefused as e:
        raise CopyRefused(str(e), e.text_key) from e
    if any(str(v.get("name") or "").lower() == name.lower() for v in vms):
        raise CopyRefused(f"Virtual machine '{name}' already exists.", "srv.vmx_name_taken", name=name)
    return name


def _disks(vm: dict[str, Any]) -> list[dict[str, Any]]:
    from backend.services.vm_backup import disks_of

    return disks_of(vm)


# ---- clone ----


# Fields a clone never takes over (OS10-APPSVM-7): the running state, notes about the original's
# own folder (a kept folder the copy's first good backup would remove, a restore cut off that would
# stop the copy from starting), and a linked clone's base, which a full copy no longer reads (_link
# sets it again for a linked one): every backup plan refused a full copy of a linked clone. A copy
# of a template is a machine, and a copy of a machine made from one is not linked to the template.
_NOT_COPIED = (
    "vnc_port", "start_again", "shutdown_asked_at", "loadvm_next_start", "cloning", "last_error",
    "place_kept", "replaced_kept", "restore_kept", "disk_base", "linked_clone", "place_link",
    "moved_from", "save_failed", "compact_kept", "reclaim", "template", "template_at", "template_link",
)  # fmt: skip


def clone(
    vm: dict[str, Any], vms: list[dict[str, Any]], name: str, linked: bool, running: bool, owner: str | None, save
) -> dict[str, Any]:
    """A copy of the machine with its own id, name and network address; {"vm_id", "job_id"}. The
    new machine is in the list at once; a full copy fills its disks in a job (it cannot start before
    the job is done: "cloning" stays set until then)."""
    if running:
        raise CopyRefused(
            "Shut the machine down first: its disks must hold still while they are copied.", "srv.vmx_must_be_off"
        )
    name = _unique(name, vms)
    new = {k: v for k, v in vm.items() if k not in _NOT_COPIED}
    new.update(
        id=f"vm-{uuid.uuid4().hex[:8]}", name=name, mac=_mac(), state="stopped", autostart=False, ip_address="",
        uptime_seconds=0, last_error=None, created_at=int(time.time()), cloned_from=vm.get("id"),
    )  # fmt: skip
    if new.get("more_nics"):  # its other adapters get addresses of their own too
        new["more_nics"] = vm_nics.fresh_macs(vm)
    disks = _disks(vm)
    main = next((d for d in disks if d["role"] == "main"), None)
    by_storage = linked and vm_places.can_link(str(vm["id"]))
    if linked and not by_storage:  # refused before the new machine's folder is made (OS10-APPSVM-5)
        _linked_ok(vm, main)
    new_dir = _vm_dir(new["id"])
    placed: dict[int, str] = {}
    if by_storage:  # the storage makes the copy's folder, with the files in it
        disks, placed = _link_by_storage(vm, new, disks, new_dir)
    else:
        vm_places.make_own(new["id"])  # a dataset or subvolume of its own on Kiboto OS (ADR 0015)
    fresh: dict[str, Any] | None = None
    if linked and main and not by_storage:
        try:
            fresh = _link(vm, new, main["path"], new_dir)
        except (CopyRefused, vm_tools.ToolError, OSError):
            _drop_new_place(new["id"])
            raise
        disks = [d for d in disks if d["role"] != "main"]
    new["secondary_disks"] = []
    copies: list[tuple[dict[str, Any], str]] = []
    for d in disks:
        dst = os.path.join(new_dir, "disk.qcow2" if d["role"] == "main" else f"extra-{d['index']}.qcow2")
        if os.path.exists(dst):  # a file of that name came with the storage's copy
            dst = os.path.join(new_dir, f"extra-{d['index']}-copy.qcow2")
        copies.append((d, dst))
    _place_extras(vm, new, copies, new_dir, placed)
    if main and not linked:
        new["disk_path"] = os.path.join(new_dir, "disk.qcow2")
        new["disk_format"] = "qcow2"
    save(new)
    if not copies and not fresh:
        if not by_storage:
            _copy_small_files(vm["id"], new_dir)
        return {"vm_id": new["id"], "job_id": None}
    steps = [(dst, os.path.getsize(d["path"])) for d, dst in copies]
    steps = ([(fresh["base"], fresh["weight"])] if fresh else []) + steps

    def work(progress: Progress, cancelled: Callable[[], bool]) -> None:
        convert = _converter(progress, cancelled, steps)
        if fresh:
            _fresh_base(str(vm["id"]), fresh, convert)
        for d, dst in copies:
            convert(
                d["path"], dst, "qcow2", os.path.getsize(d["path"]), os.path.basename(d["path"]), src_fmt=d["format"]
            )
        if not by_storage:
            _copy_small_files(vm["id"], new_dir)

    hold = str(vm["id"]) if fresh else None
    job_id = _job("vm_clone", f"Clone {vm.get('name')}", name, owner, work, new_vm=new["id"], hold=hold)
    return {"vm_id": new["id"], "job_id": job_id}


def _linked_ok(vm: dict[str, Any], main: dict[str, Any] | None) -> None:
    """CopyRefused when a linked clone can't be made: the system disk is not qcow2, or (unless the
    machine is a linked one already) it is not on the file system of the machines' folder, where the
    shared base goes. A machine in a dataset or subvolume of its own, Kiboto OS's default, never is."""
    if not main or main["format"] != "qcow2":
        raise CopyRefused("A linked clone needs a qcow2 system disk.", "srv.vmx_linked_format")
    if vm.get("disk_base"):
        return
    try:
        same = os.stat(main["path"]).st_dev == os.stat(pool_places.vms_root(DATA_DIR)).st_dev
    except OSError:
        same = False
    if not same:
        raise CopyRefused(LINKED_PLACE, "srv.vmx_linked_place")


def _link_by_storage(
    vm: dict[str, Any], new: dict[str, Any], disks: list[dict[str, Any]], new_dir: str
) -> tuple[list[dict[str, Any]], dict[int, str]]:
    """The copy's folder made by the storage from the machine's own (vm_places.link). Its disks
    in that folder came along and keep their names and formats; (the disks outside it, still to be
    copied; {extra disk's index: its path in the copy}). Refused, with nothing made, when the system
    disk is not in the machine's folder."""
    src_dir = os.path.realpath(_vm_dir(str(vm["id"])))

    def inside(path: str) -> str:
        rel = os.path.relpath(os.path.realpath(path), src_dir)
        return "" if rel.startswith("..") or os.path.isabs(rel) else rel

    main = next((d for d in disks if d["role"] == "main"), None)
    if not main or not inside(main["path"]):
        raise CopyRefused(LINKED_PLACE, "srv.vmx_linked_place")
    on_base = vm_store.main_disk_base(vm, main["path"])[0] if main["format"] == "qcow2" else None
    try:
        made = vm_places.link(str(vm["id"]), str(new["id"]))
    except (OSError, RuntimeError, ValueError) as e:  # a refusal in the door is a ValueError
        logger.warning("[VM clone] linked copy of %s not made: %s", vm.get("id"), e)
        raise CopyRefused(f"The clone was not made: {e}", "srv.vmx_vm_clone_failed", error=str(e)) from e
    if made.get("snapshot"):  # the ZFS snapshot the copy needs: the original stays while it does
        new["place_link"] = str(made["snapshot"])
    if on_base:  # its system disk came along as it is, on the machine's qcow2 base: that stays for it
        new["disk_base"] = on_base
    rest: list[dict[str, Any]] = []
    placed: dict[int, str] = {}
    for d in disks:
        rel = inside(d["path"])
        if not rel:
            rest.append(d)
        elif d["role"] == "main":
            new["disk_path"], new["disk_format"] = os.path.join(new_dir, rel), d["format"]
        else:
            placed[d["index"]] = os.path.join(new_dir, rel)
    return rest, placed


def _drop_new_place(vm_id: str) -> None:
    """A clone refused after its folder was made: the empty folder, dataset or subvolume goes."""
    path = _vm_dir(vm_id)
    try:
        if vm_places.kind(path) in ("dataset", "subvolume"):
            vm_places.drop_after_delete(vm_id)
        elif os.path.isdir(path) and not os.listdir(path):
            os.rmdir(path)
    except OSError as e:
        logger.warning("[VMs] the empty folder of refused clone %s stays: %s", vm_id, e)


def _place_extras(
    vm: dict[str, Any], new: dict[str, Any], copies: list, new_dir: str, placed: dict[int, str] | None = None
) -> None:
    for i, d in enumerate(vm.get("secondary_disks") or []):
        d = dict(d)
        hit = next((dst for src, dst in copies if src["role"] == "extra" and src["index"] == i), None)
        if i in (placed or {}):  # came with the storage's copy, as it was
            d["path"] = (placed or {})[i]
        elif hit:
            d["path"], d["format"] = hit, "qcow2"
        else:
            d.pop("path", None)  # made empty at the first start, as for a new machine
        new["secondary_disks"].append(d)


def _copy_small_files(src_id: str, new_dir: str) -> None:
    """The UEFI variables and the TPM's state: the clone starts the way the original does."""
    src_dir = _vm_dir(src_id)
    for name in ("OVMF_VARS.qcow2", "OVMF_VARS.fd"):
        if os.path.exists(os.path.join(src_dir, name)):
            shutil.copyfile(os.path.join(src_dir, name), os.path.join(new_dir, name))
    if os.path.isdir(os.path.join(src_dir, "tpm")):
        from backend.services import vm_unit

        vm_unit.share_tpm_state(src_id)  # swtpm's own files, readable for Kiboto's group (OS9-APPSVM-2)
        try:
            shutil.copytree(
                os.path.join(src_dir, "tpm"),
                os.path.join(new_dir, "tpm"),
                ignore=shutil.ignore_patterns("*.sock"),
                dirs_exist_ok=True,
            )
        except PermissionError as e:
            raise CopyRefused(
                "The machine's TPM state could not be read, so the clone was not made. Start the machine "
                "once and try again.",
                "srv.vmx_tpm_unreadable",
            ) from e


def _link(vm: dict[str, Any], new: dict[str, Any], src_disk: str, new_dir: str, runner=None) -> dict[str, Any] | None:
    """Turns the original's system disk into a read-only base, with a disk of its own on top for the
    original and one for the clone. A machine on a base already shares it again while nothing was
    written on top (a template never is); else a fresh base is planned, made by the clone's job
    (_fresh_base): {"src", "old", "base", "clone", "weight"}, or None when the clone is ready."""
    run = runner or vm_tools.run
    if still_copying(vm):  # its disk is filled, moved, or read for another linked copy now
        raise CopyRefused(
            "Its disks are still being copied. It can start when the job is done.", "srv.vmx_still_copying"
        )
    info = vm_tools.image_info(src_disk, runner)
    if info.get("snapshots"):
        raise CopyRefused(
            "A linked clone cannot be made from a disk with snapshots: delete them, or make a full clone.",
            "srv.vmx_linked_snapshots",
        )
    bases = os.path.join(pool_places.vms_root(DATA_DIR), BASES)
    os.makedirs(bases, exist_ok=True)
    base = vm.get("disk_base") if vm.get("disk_base") and info.get("backing-filename") else None
    clone_disk = os.path.join(new_dir, "disk.qcow2")
    if base and not vm.get("template") and vm_tools.written_on_top(src_disk, runner):
        fresh = _base_name(bases, str(vm["id"]))
        new.update(disk_path=clone_disk, disk_format="qcow2", disk_base=fresh, linked_clone=True)
        weight = sum(os.path.getsize(p) for p in (src_disk, str(base)) if os.path.exists(p))
        return {"src": src_disk, "old": str(base), "base": fresh, "clone": clone_disk, "weight": weight}
    if not base:
        if os.stat(src_disk).st_dev != os.stat(bases).st_dev:
            raise CopyRefused(LINKED_PLACE, "srv.vmx_linked_place")
        base = _base_name(bases, str(vm["id"]))
        os.replace(src_disk, base)
        os.chmod(base, 0o440)
        try:
            run([vm_tools.qemu_img(), "create", "-f", "qcow2", "-b", base, "-F", "qcow2", src_disk], timeout=60)
        except vm_tools.ToolError:
            os.replace(base, src_disk)  # the original keeps its disk as it was
            raise
        from backend.services import vm_qemu

        vm_qemu.save_fields(vm["id"], {"disk_base": base})
    run([vm_tools.qemu_img(), "create", "-f", "qcow2", "-b", base, "-F", "qcow2", clone_disk], timeout=60)
    new.update(disk_path=clone_disk, disk_format="qcow2", disk_base=base, linked_clone=True)
    return None


def _base_name(bases: str, vm_id: str) -> str:
    """A free name for a new base in the bases folder: <machine>-<time>.qcow2 (-2, -3... when taken)."""
    stem = os.path.join(bases, f"{vm_id}-{time.strftime('%Y%m%d%H%M%S')}")
    path, n = stem + ".qcow2", 1
    while os.path.lexists(path) or os.path.lexists(path + ".part"):
        n += 1
        path = f"{stem}-{n}.qcow2"
    return path


def _fresh_base(vm_id: str, plan: dict[str, Any], convert, runner=None) -> None:
    """The clone's job, for a machine that changed since its base was made: its whole disk read into
    a fresh read-only base, the clone's disk on it, and the machine's own disk moved on top of it too
    (_onto). Nothing of it stays when it fails; the old base is never written."""
    run = runner or vm_tools.run
    part, done = plan["base"] + ".part", False
    try:
        convert(plan["src"], part, "qcow2", plan["weight"], os.path.basename(plan["src"]), src_fmt="qcow2")
        os.chmod(part, 0o440)
        os.replace(part, plan["base"])
        run(
            [vm_tools.qemu_img(), "create", "-f", "qcow2", "-b", plan["base"], "-F", "qcow2", plan["clone"]], timeout=60
        )
        done = True
    finally:
        if not done:
            for path in (part, plan["base"]):
                with contextlib.suppress(OSError):
                    os.remove(path)
    _onto(vm_id, plan, run)


def _onto(vm_id: str, plan: dict[str, Any], run) -> None:
    """The machine's own disk becomes an empty one on the fresh base (which holds all it had), so a
    later linked copy shares that base while the machine does not change; then its old base goes if
    no machine uses it. When that fails, or the machine was started all the same, it keeps its own
    disk on the old base: the clone is right either way."""
    from backend.services import vm_qemu

    src, tag = plan["src"], uuid.uuid4().hex[:8]
    new_disk, old_disk = f"{src}.{tag}.new", f"{src}.{tag}.old"
    try:
        run([vm_tools.qemu_img(), "create", "-f", "qcow2", "-b", plan["base"], "-F", "qcow2", new_disk], timeout=60)
        os.chmod(new_disk, stat.S_IMODE(os.stat(src).st_mode))
        if vm_qemu.is_machine_running(vm_id):
            raise OSError("it was started")
        os.replace(src, old_disk)
        try:
            os.replace(new_disk, src)
            vm_qemu.save_fields(vm_id, {"disk_base": plan["base"]})
        except OSError:
            os.replace(old_disk, src)
            raise
    except (OSError, vm_tools.ToolError) as e:
        logger.warning("[VM clone] %s keeps its own disk on its old base: %s", vm_id, e)
        with contextlib.suppress(OSError):
            os.remove(new_disk)
        return
    with contextlib.suppress(OSError):
        os.remove(old_disk)
    _drop_if_unused(plan["old"])


def _drop_if_unused(base: str) -> None:
    """Removes one base in the bases folder when no machine names it any more."""
    from backend.services import vm_qemu

    real = os.path.realpath(base)
    if os.path.dirname(real) != os.path.realpath(os.path.join(pool_places.vms_root(DATA_DIR), BASES)):
        return
    if any(os.path.realpath(str(v["disk_base"])) == real for v in vm_qemu.load_vms() if v.get("disk_base")):
        return
    try:
        os.remove(real)
    except OSError as e:
        logger.warning("[VM clone] the base %s no machine uses stays: %s", os.path.basename(real), e)


def prune_bases(vms: list[dict[str, Any]]) -> list[str]:
    """Removes the bases no machine uses any more; the names removed."""
    folder = os.path.join(pool_places.vms_root(DATA_DIR), BASES)
    used = {os.path.realpath(str(v["disk_base"])) for v in vms if v.get("disk_base")}
    gone = []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for n in names:
        path = os.path.join(folder, n)
        if n.endswith(".qcow2") and os.path.realpath(path) not in used:
            os.remove(path)
            gone.append(n)
    return gone


# ---- export ----


def export_dir() -> str:
    from backend.services import vm_host

    path = os.path.join(vm_host._get_target_iso_dir(), "exports")
    os.makedirs(path, exist_ok=True)
    return path


def export(vm: dict[str, Any], fmt: str, running: bool, owner: str | None) -> dict[str, Any]:
    """Writes the machine as an OVA (VMware, VirtualBox, Proxmox) or as qcow2 disks into the ISO
    folder's exports; {"job_id", "path"}."""
    if running:
        raise CopyRefused(
            "Shut the machine down first: its disks must hold still while they are copied.", "srv.vmx_must_be_off"
        )
    disks = _disks(vm)
    if not disks:
        raise CopyRefused("This machine has no disk yet. Start it once, then shut it down.", "srv.vmx_no_disk")
    stem = f"{vm_names.file_stem(vm.get('name'), str(vm.get('id') or 'machine'))}-{time.strftime('%Y%m%d-%H%M%S')}"
    out = os.path.join(export_dir(), f"{stem}.{fmt}")

    def work(progress: Progress, cancelled: Callable[[], bool]) -> None:
        convert = _converter(progress, cancelled, [(d["path"], os.path.getsize(d["path"])) for d in disks])
        if fmt == "qcow2":
            for i, d in enumerate(disks):
                dst = out if i == 0 else os.path.join(export_dir(), f"{stem}-disk{i + 1}.qcow2")
                convert(
                    d["path"],
                    dst,
                    "qcow2",
                    os.path.getsize(d["path"]),
                    os.path.basename(d["path"]),
                    src_fmt=d["format"],
                )
            return
        _write_ova(vm, disks, out, stem, convert)

    return {"job_id": _job("vm_export", f"Export {vm.get('name')}", str(vm.get("name")), owner, work), "path": out}


def _write_ova(vm: dict[str, Any], disks: list[dict[str, Any]], out: str, stem: str, convert) -> None:
    tmp = out + ".parts"
    os.makedirs(tmp, exist_ok=True)
    try:
        files = []
        for i, d in enumerate(disks):
            name = f"{stem}-disk{i + 1}.vmdk"
            convert(
                d["path"], os.path.join(tmp, name), "vmdk", os.path.getsize(d["path"]), name,
                src_fmt=d["format"], options="subformat=streamOptimized",
            )  # fmt: skip
            size = int(vm_tools.image_info(d["path"]).get("virtual-size") or 0)
            files.append((name, size))
        ovf = ovf_text(vm, files)
        with open(os.path.join(tmp, f"{stem}.ovf"), "w", encoding="utf-8") as f:
            f.write(ovf)
        names = [f"{stem}.ovf", *[n for n, _ in files]]
        with open(os.path.join(tmp, f"{stem}.mf"), "w", encoding="utf-8") as f:
            for n in names:
                f.write(f"SHA256({n})= {_sha256(os.path.join(tmp, n))}\n")
        with tarfile.open(out + ".writing", "w", format=tarfile.USTAR_FORMAT) as tar:  # the .ovf comes first
            for n in [*names, f"{stem}.mf"]:
                tar.add(os.path.join(tmp, n), arcname=n)
        os.replace(out + ".writing", out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if os.path.exists(out + ".writing"):
            os.remove(out + ".writing")


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _x(s: Any) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def ovf_text(vm: dict[str, Any], files: list[tuple[str, int]]) -> str:
    """A plain OVF 1.0 description: CPUs, memory, disks, one network card, the firmware."""
    refs = "".join(f'<File ovf:href="{_x(n)}" ovf:id="file{i}"/>' for i, (n, _) in enumerate(files, 1))
    disk_sec = "".join(
        f'<Disk ovf:capacity="{size}" ovf:diskId="vmdisk{i}" ovf:fileRef="file{i}" '
        'ovf:format="http://www.vmware.com/interfaces/specifications/vmdk.html#streamOptimized"/>'
        for i, (_, size) in enumerate(files, 1)
    )
    items = [
        f"<Item><rasd:ElementName>{int(vm.get('vcpus') or 1)} virtual CPU(s)</rasd:ElementName><rasd:InstanceID>1</rasd:InstanceID>"
        f"<rasd:ResourceType>3</rasd:ResourceType><rasd:VirtualQuantity>{int(vm.get('vcpus') or 1)}</rasd:VirtualQuantity></Item>",
        f"<Item><rasd:AllocationUnits>byte * 2^20</rasd:AllocationUnits><rasd:ElementName>Memory</rasd:ElementName>"
        f"<rasd:InstanceID>2</rasd:InstanceID><rasd:ResourceType>4</rasd:ResourceType>"
        f"<rasd:VirtualQuantity>{int(float(vm.get('ram_gb') or 1) * 1024)}</rasd:VirtualQuantity></Item>",
        "<Item><rasd:Address>0</rasd:Address><rasd:ElementName>SCSI controller</rasd:ElementName>"
        "<rasd:InstanceID>3</rasd:InstanceID><rasd:ResourceSubType>lsilogic</rasd:ResourceSubType>"
        "<rasd:ResourceType>6</rasd:ResourceType></Item>",
    ]
    for i in range(1, len(files) + 1):
        items.append(
            f"<Item><rasd:AddressOnParent>{i - 1}</rasd:AddressOnParent><rasd:ElementName>Disk {i}</rasd:ElementName>"
            f"<rasd:HostResource>ovf:/disk/vmdisk{i}</rasd:HostResource><rasd:InstanceID>{3 + i}</rasd:InstanceID>"
            "<rasd:Parent>3</rasd:Parent><rasd:ResourceType>17</rasd:ResourceType></Item>"
        )
    items.append(
        f"<Item><rasd:AutomaticAllocation>true</rasd:AutomaticAllocation><rasd:Connection>VM Network</rasd:Connection>"
        f"<rasd:ElementName>Network</rasd:ElementName><rasd:InstanceID>{4 + len(files)}</rasd:InstanceID>"
        "<rasd:ResourceSubType>E1000</rasd:ResourceSubType><rasd:ResourceType>10</rasd:ResourceType></Item>"
    )
    efi = (
        '<vmw:Config ovf:required="false" vmw:key="firmware" vmw:value="efi"/>' if vm.get("firmware") == "uefi" else ""
    )
    os_id = "103" if vm.get("os_family") == "windows" else "101"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Envelope xmlns="http://schemas.dmtf.org/ovf/envelope/1" xmlns:ovf="http://schemas.dmtf.org/ovf/envelope/1" '
        'xmlns:rasd="http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/CIM_ResourceAllocationSettingData" '
        'xmlns:vssd="http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/CIM_VirtualSystemSettingData" '
        'xmlns:vmw="http://www.vmware.com/schema/ovf">'
        f"<References>{refs}</References>"
        f"<DiskSection><Info>Virtual disks</Info>{disk_sec}</DiskSection>"
        '<NetworkSection><Info>Networks</Info><Network ovf:name="VM Network"><Description>Network</Description></Network></NetworkSection>'
        f'<VirtualSystem ovf:id="{_x(vm.get("name"))}"><Info>A virtual machine from Kiboto</Info><Name>{_x(vm.get("name"))}</Name>'
        f'<OperatingSystemSection ovf:id="{os_id}"><Info>Guest system</Info></OperatingSystemSection>'
        "<VirtualHardwareSection><Info>Virtual hardware</Info>"
        "<System><vssd:ElementName>Virtual Hardware Family</vssd:ElementName><vssd:InstanceID>0</vssd:InstanceID>"
        "<vssd:VirtualSystemType>vmx-14</vssd:VirtualSystemType></System>"
        f"{''.join(items)}{efi}</VirtualHardwareSection></VirtualSystem></Envelope>\n"
    )


# ---- import ----


def parse_ovf(text: str) -> dict[str, Any]:
    """Name, CPUs, memory (GB), firmware, system family and disk files of an OVF description."""
    if len(text) > 1024 * 1024 or "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise CopyRefused("The OVF description is not one Kiboto reads.", "srv.vmx_import_ovf_bad")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise CopyRefused("The OVF description is not one Kiboto reads.", "srv.vmx_import_ovf_bad") from e
    files = {f.get(f"{_OVF}id"): f.get(f"{_OVF}href") for f in root.iter(f"{_OVF}File")}
    disk_files = [files.get(d.get(f"{_OVF}fileRef")) for d in root.iter(f"{_OVF}Disk")]
    out: dict[str, Any] = {"name": "", "vcpus": 2, "ram_gb": 2.0, "firmware": "seabios", "os_family": "linux"}
    vs = next(root.iter(f"{_OVF}VirtualSystem"), None)
    if vs is not None:
        name_el = vs.find(f"{_OVF}Name")
        out["name"] = (name_el.text if name_el is not None else None) or vs.get(f"{_OVF}id") or ""
    for item in root.iter(f"{_OVF}Item"):
        kind = (item.findtext(f"{_RASD}ResourceType") or "").strip()
        qty = (item.findtext(f"{_RASD}VirtualQuantity") or "").strip()
        if kind == "3" and qty.isdigit():
            out["vcpus"] = max(1, min(64, int(qty)))
        elif kind == "4" and qty.isdigit():
            units = (item.findtext(f"{_RASD}AllocationUnits") or "byte * 2^20").replace(" ", "")
            mb = int(qty) * (1024 if "2^30" in units else 1)
            out["ram_gb"] = max(0.5, round(mb / 1024, 1))
    for el in root.iter():
        if el.tag.endswith("Config") and any(v == "efi" for k, v in el.attrib.items() if k.endswith("value")):
            out["firmware"] = "uefi"
        if el.tag.endswith("OperatingSystemSection"):
            desc = " ".join([*el.attrib.values(), el.findtext(f"{_OVF}Description") or ""]).lower()
            if "windows" in desc or any(v.startswith(("windows", "win")) for v in el.attrib.values()):
                out["os_family"] = "windows"
    out["disks"] = [f for f in disk_files if f]
    return out


def detect(path: str) -> str:
    low = path.lower()
    if low.endswith(".ova"):
        return "ova"
    if low.endswith(".ovf"):
        return "ovf"
    return _disk_format(path, os.path.dirname(os.path.realpath(path)))


def _disk_format(path: str, folder: str) -> str:
    """The format of a disk to import, which must read nothing but itself (and a VMDK's extents
    beside it in `folder`): a backing file or extent elsewhere would copy a host file into the disk."""
    try:
        info = vm_tools.standalone_info(path, folder)
    except vm_tools.NotStandalone as e:
        logger.warning("[VM import] refused %s: %s", os.path.basename(path), e)
        raise CopyRefused(
            "The disk file points at other files outside the import, so Kiboto does not read it.",
            "srv.vmx_import_outside",
        ) from e
    fmt = str(info.get("format") or "")
    if fmt not in QEMU_FORMATS:
        raise CopyRefused(f"Kiboto does not read {fmt or 'this'} disks.", "srv.vmx_import_format", format=fmt)
    return fmt


def _safe_member(name: str) -> bool:
    return bool(name) and "/" not in name.strip("./") and ".." not in name and not name.startswith("/")


def plan_import(path: str) -> tuple[dict[str, Any], list[tuple[str, str]], str | None]:
    """(settings, [(disk source, its qemu-img format or "")], folder to unpack an OVA into)."""
    kind = detect(path)
    if kind in QEMU_FORMATS:
        stem = re.sub(r"[^A-Za-z0-9_-]", "-", os.path.splitext(os.path.basename(path))[0]).strip("-")
        return {"name": stem[:60] or "imported", "vcpus": 2, "ram_gb": 2.0, "firmware": "seabios"}, [(path, kind)], None
    if kind == "ovf":
        with open(path, encoding="utf-8", errors="replace") as f:
            info = parse_ovf(f.read(1024 * 1024 + 1))
        here = os.path.dirname(path)
        disks = [os.path.join(here, os.path.basename(d)) for d in info["disks"]]
        if any(not vm_store._confined(d, vm_store._vm_iso_roots(), "file") for d in disks):  # a link out of the folder
            raise CopyRefused(
                "The disk file points at other files outside the import, so Kiboto does not read it.",
                "srv.vmx_import_outside",
            )
        return info, [(d, "") for d in disks], None
    with tarfile.open(path, "r:") as tar:
        ovf = next((m for m in tar.getmembers() if m.isfile() and m.name.lower().endswith(".ovf")), None)
        if ovf is None:
            raise CopyRefused("The OVA holds no OVF description.", "srv.vmx_import_ovf_bad")
        f = tar.extractfile(ovf)
        info = parse_ovf(f.read(1024 * 1024 + 1).decode("utf-8", errors="replace") if f else "")
    return info, [(os.path.basename(d), "") for d in info["disks"] if _safe_member(d)], "unpack"


def import_vm(
    path: str,
    name: str | None,
    vms: list[dict[str, Any]],
    owner: str | None,
    save,
    defaults: dict[str, Any],
    sizes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A new machine from a file in the installer folders; {"vm_id", "job_id"}. The source stays."""
    real = vm_store._confined(path, vm_store._vm_iso_roots(), "file")
    if not real or not os.path.exists(real) or not real.lower().endswith(IMPORT_EXTS):
        raise CopyRefused("Choose an OVA, OVF or disk file in the ISO folders.", "srv.vmx_import_where")
    info, sources, unpack = plan_import(real)
    if not sources:
        raise CopyRefused("The machine description names no disk.", "srv.vmx_import_no_disk")
    name = _unique(name or str(info.get("name") or "imported").strip()[:60], vms)
    vm_id = f"vm-{uuid.uuid4().hex[:8]}"
    vm_dir = _vm_dir(vm_id)
    vm_places.make_own(vm_id)
    targets = [os.path.join(vm_dir, "disk.qcow2" if i == 0 else f"extra-{i - 1}.qcow2") for i in range(len(sources))]
    new = {
        **defaults,
        "id": vm_id, "name": name, "mac": _mac(), "vcpus": info["vcpus"], "ram_gb": info["ram_gb"],
        "firmware": info["firmware"], "machine": "q35" if info["firmware"] == "uefi" else "pc",
        "os_family": info.get("os_family") or "linux", "disk_path": targets[0], "disk_format": "qcow2",
        "boot_order": "disk", "iso_path": None, "imported_from": os.path.basename(real), "created_at": int(time.time()),
        "secondary_disks": [{"name": f"extra-{i}", "path": t, "format": "qcow2", "bus": "virtio"} for i, t in enumerate(targets[1:])],
    }  # fmt: skip
    new.update(sizes or {})  # what the person chose wins over the description's figures
    save(new)

    def work(progress: Progress, cancelled: Callable[[], bool]) -> None:
        from backend.services import vm_qemu

        try:
            srcs = _unpacked(real, sources, vm_dir) if unpack else [s for s, _ in sources]
            # every disk is checked where it lies (the unpack folder, the OVF's folder) and read
            # with the format found then, never guessed again by the conversion
            fmts = [_disk_format(src, os.path.dirname(src)) for src in srcs]
            convert = _converter(progress, cancelled, [(s, os.path.getsize(s)) for s in srcs])
            for src, fmt, dst in zip(srcs, fmts, targets, strict=False):
                convert(src, dst, "qcow2", os.path.getsize(src), os.path.basename(src), src_fmt=fmt)
            size = int(vm_tools.image_info(targets[0]).get("virtual-size") or 0)
            vm_qemu.save_fields(vm_id, {"disk_size_gb": max(1, -(-size // 1024**3))})
        finally:
            shutil.rmtree(os.path.join(vm_dir, "import-unpack"), ignore_errors=True)

    return {"vm_id": vm_id, "job_id": _job("vm_import", f"Import {name}", name, owner, work, new_vm=vm_id)}


def _unpacked(ova: str, sources: list[tuple[str, str]], vm_dir: str) -> list[str]:
    """The OVA's disks unpacked into the machine's folder for the conversion."""
    folder = os.path.join(vm_dir, "import-unpack")
    os.makedirs(folder, exist_ok=True)
    out = []
    with tarfile.open(ova, "r:") as tar:
        members = {os.path.basename(m.name): m for m in tar.getmembers() if m.isfile()}
        for name, _ in sources:
            m = members.get(name)
            if m is None:
                raise CopyRefused(f"The OVA does not hold {name}.", "srv.vmx_import_no_disk")
            dst = os.path.join(folder, name)
            src = tar.extractfile(m)
            if src is None:
                raise CopyRefused(f"The OVA does not hold {name}.", "srv.vmx_import_no_disk")
            with src, open(dst, "wb") as f:
                shutil.copyfileobj(src, f, 4 * 1024 * 1024)
            out.append(dst)
    return out


def _forget_new(vm_id: str) -> None:
    """A clone or import that failed leaves nothing behind: an empty disk would be made at its
    first start in place of the copy."""
    from backend.services import vm_qemu

    with vm_qemu.VMS_LOCK:
        vm_qemu.save_vms([v for v in vm_qemu.load_vms() if v.get("id") != vm_id])
    shutil.rmtree(_vm_dir(vm_id), ignore_errors=True)
    vm_places.drop_after_delete(vm_id)  # the emptied dataset or subvolume too (a linked copy's snapshot with it)


def still_copying(vm: dict[str, Any]) -> bool:
    """The machine's disks are still being filled by a clone or import job that runs now. A mark
    left by a job that ended with Kiboto does not count."""
    return vm_store.still_copying(vm)
