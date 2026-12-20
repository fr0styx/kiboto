"""A machine's copy proved, and brought back (ADR 0015).

Test start (a copy on this NAS): the replica's copy is opened where it is (a read-only ZFS clone,
or the received btrfs subvolume), and the machine starts from it as a hidden machine: its disks are
thin overlays in a scratch folder (the copy is never written), it has no network at all (-nic none),
no USB or PCI devices, its screen on its own socket, and memory only when the machine budget has
room (else the test is skipped and says so). It passes when the guest agent answers within
TEST_WAIT_S, or when its screen changed while it kept running (no agent to ask). A picture of its
screen is kept as proof. Then it is powered off and everything made for it is removed, whatever
happened.

Integrity check (a copy on another NAS): the copy there is the snapshot sent from here and that
pool is healthy; nothing is brought back.

Restore: a copy opened (here) or brought back (another NAS) is copied into a machine's folder, as
a new machine or over the machine while it is off; the disks it replaces are kept in the folder
until the next good backup.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.services import vm_places, vm_tools, vm_unit

TEST_WAIT_S = 300.0
TICK_S = 5.0
FIRST_SHOT_S = 20.0
MACHINE_FILE = "kiboto-machine.json"
Repl = Callable[..., Any]


def _record(folder: str) -> dict[str, Any]:
    """The machine's definition the copy holds (written by the plan before each snapshot)."""
    try:
        with open(os.path.join(folder, MACHINE_FILE), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise ValueError("The copy holds no description of the machine.") from e
    if not isinstance(data, dict) or not isinstance(data.get("vm"), dict) or not data.get("vm_dir"):
        raise ValueError("The copy holds no description of the machine.")
    return data


def _in_copy(folder: str, old_dir: str, path: str) -> str:
    """Where a file of the machine's folder is in the copy; ValueError for one outside it."""
    rel = os.path.relpath(os.path.realpath(path) if os.path.isabs(path) else path, os.path.realpath(old_dir))
    parts = rel.replace("\\", "/").split("/")
    if rel.startswith("/") or ".." in parts or not all(parts):
        raise ValueError(f"{os.path.basename(path)} is outside the machine's folder")
    return os.path.join(folder, rel)


def disks_in_copy(cfg: dict[str, Any], old_dir: str, folder: str) -> list[dict[str, str]]:
    """[{"src", "fmt", "bus", "id"}]: the system disk and each extra disk, found in the copy."""
    main = str(cfg.get("disk_path") or os.path.join(old_dir, "disk.qcow2"))
    rows = [(main, cfg.get("disk_format"), cfg.get("disk_bus") or "virtio", "drive0")]
    for i, d in enumerate(cfg.get("secondary_disks") or []):
        if isinstance(d, dict) and d.get("path"):
            rows.append((str(d["path"]), d.get("format"), d.get("bus") or "virtio", f"sdisk{i}"))
    out = []
    for path, fmt, bus, drive in rows:
        src = _in_copy(folder, old_dir, path)
        if not os.path.isfile(src):
            raise ValueError(f"The copy has no {os.path.basename(path)}.")
        out.append(
            {
                "src": src,
                "fmt": str(fmt or ("raw" if path.endswith((".raw", ".img")) else "qcow2")),
                "bus": str(bus),
                "id": drive,
            }
        )
    return out


# ---- the hidden machine ----


def test_id_of(vm_id: str) -> str:
    return f"kbtest-{vm_id}"[:64]


def _firmware(cfg: dict[str, Any], folder: str, scratch: str) -> list[str]:
    from backend.services import vm_host, vm_view

    if cfg.get("firmware", "seabios") != "uefi":
        return []
    code, _template = vm_host.ovmf_for(vm_view.secure_boot_on(cfg))
    if not code:
        return []
    out = ["-drive", f"if=pflash,format=raw,readonly=on,file={code}"]
    for name, fmt in (("OVMF_VARS.qcow2", "qcow2"), ("OVMF_VARS.fd", "raw")):
        if os.path.isfile(os.path.join(folder, name)):
            shutil.copyfile(os.path.join(folder, name), os.path.join(scratch, name))  # its own: the copy stays as it is
            return [*out, "-drive", f"if=pflash,format={fmt},file={os.path.join(scratch, name)}"]
    return out


def argv_for(cfg: dict[str, Any], old_dir: str, folder: str, scratch: str, test_id: str, kvm: bool) -> list[str]:
    """QEMU's command for the hidden machine: overlays on the copy's disks, no network, no devices."""
    from backend.services import vm_guest, vm_qemu

    qemu = shutil.which("qemu-system-x86_64") or "/usr/bin/qemu-system-x86_64"
    ram = int(float(cfg.get("ram_gb", 2) or 2) * 1024)
    c = [qemu, "-name", test_id, "-m", str(ram), "-smp", str(int(cfg.get("vcpus", 2) or 2))]
    c += vm_qemu._machine_args(cfg)
    c += ["-enable-kvm", "-cpu", "host"] if kvm else ["-accel", "tcg", "-cpu", "qemu64"]
    slots = iter(range(vm_qemu.ide_slots(cfg)))  # each SATA disk in its own IDE/AHCI place (vm_qemu.ide_bus)
    for d in disks_in_copy(cfg, old_dir, folder):
        overlay = os.path.join(scratch, f"{d['id']}.qcow2")
        vm_tools.run(
            [vm_tools.qemu_img(), "create", "-f", "qcow2", "-F", d["fmt"], "-b", d["src"], overlay], timeout=60
        )
        where = vm_qemu.ide_bus(cfg, next(slots, 0)) if d["bus"] == "sata" else ""
        c += vm_qemu.drive_args(overlay, d["bus"], "qcow2", d["id"], where)
    c += _firmware(cfg, folder, scratch)
    vga = {"none": "none", "qxl": "qxl", "vga": "std"}.get(str(cfg.get("video_adapter") or ""), "virtio")
    c += ["-boot", "order=c", "-vga", vga, "-vnc", f"unix:{vm_qemu.vnc_socket(test_id)}", "-display", "none"]
    c += ["-nic", "none"]  # never on a network: it can't clash with the real machine or send mail
    c += ["-chardev", f"socket,id=qmp0,path={vm_qemu._qmp_socket_path(test_id)},server=on,wait=off"]
    c += ["-mon", "chardev=qmp0,mode=control"]
    c += ["-chardev", f"socket,id=qga0,path={vm_guest._qga_socket_path(test_id)},server=on,wait=off"]
    c += ["-device", "virtio-serial-pci,id=qga-serial"]
    c += ["-device", "virtserialport,bus=qga-serial.0,chardev=qga0,name=org.qemu.guest_agent.0"]
    if cfg.get("tpm_enabled") and os.path.isdir(os.path.join(folder, "tpm")):
        try:
            shutil.copytree(
                os.path.join(folder, "tpm"), os.path.join(scratch, "tpm"), ignore=shutil.ignore_patterns("*.sock")
            )
        except PermissionError as e:  # a copy made while swtpm kept its state 0640 in its own group
            raise ValueError("The copy's TPM state can't be read; the next copy of the machine can.") from e
        c += vm_qemu._prepare_vtpm(test_id, scratch)
    return c


def _shot(test_id: str, scratch: str) -> bytes:
    """A PNG of the hidden machine's screen (b"" when there is none)."""
    from backend.services import vm_qemu

    png = os.path.join(scratch, "screen.png")
    res = vm_qemu._qmp_command(test_id, "screendump", {"filename": png, "format": "png"}, 10.0)
    if "error" in res or not os.path.isfile(png):
        return b""
    try:
        with open(png, "rb") as f:
            return f.read()
    finally:
        os.remove(png)


def _agent_answers(test_id: str) -> bool:
    from backend.services.vm_guest import qga_command

    res = qga_command(test_id, "guest-ping", 2.0)
    return isinstance(res, dict) and "return" in res


def _status(test_id: str) -> str:
    from backend.services import vm_qemu

    res = vm_qemu._qmp_command(test_id, "query-status", None, 5.0)
    return str((res.get("return") or {}).get("status") or "") if isinstance(res, dict) else ""


def watch(
    test_id: str, scratch: str, alive: Callable[[], bool], wait_s: float | None = None
) -> tuple[dict[str, Any], bytes]:
    """Waits for the hidden machine to show it started. ({"result", "said", "by"}, last screen)."""
    wait_s = TEST_WAIT_S if wait_s is None else wait_s
    began = time.monotonic()
    first = b""
    while time.monotonic() - began < wait_s:
        if not alive():
            return {"result": "failed", "said": "The machine from the copy stopped by itself as it started."}, b""
        if _agent_answers(test_id):
            return {"result": "passed", "said": "Started fine: its guest agent answered.", "by": "agent"}, _shot(
                test_id, scratch
            )
        if not first and time.monotonic() - began >= FIRST_SHOT_S:
            first = _shot(test_id, scratch)
        time.sleep(TICK_S)
    last = _shot(test_id, scratch)
    status = _status(test_id)
    if status in ("guest-panicked", "internal-error", "shutdown", ""):
        said = (
            "The system in the copy crashed as it started."
            if status == "guest-panicked"
            else "The machine from the copy did not keep running."
        )
        return {"result": "failed", "said": said}, last
    if first and last and first != last:
        return {
            "result": "passed",
            "said": "Started: its screen changed (no guest agent to ask).",
            "by": "screen",
        }, last
    return {"result": "failed", "said": "It did not answer in 5 minutes and its screen did not change."}, last


def _stop(test_id: str, proc: Any, pid: int) -> None:
    """Powered off at once (a throwaway copy), then whatever is left of it is ended."""
    from backend.services import vm_qemu

    vm_qemu._qmp_command(test_id, "quit", None, 5.0)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and _running(proc, pid):
        time.sleep(0.5)
    if proc is not None and proc.poll() is None:
        proc.kill()
        proc.wait(timeout=10)
    vm_qemu._sync_cleanup_qemu_process(test_id, force=True)


def _running(proc: Any, pid: int) -> bool:
    if proc is not None:
        return proc.poll() is None
    return bool(pid) and os.path.exists(f"/proc/{pid}")


def _room_for(cfg: dict[str, Any]) -> str:
    """Why the hidden machine can't have its memory now ("" when it can)."""
    from backend.services import vm_host, vm_qemu

    need = float(cfg.get("ram_gb", 2) or 2)
    free = float(vm_host.budget_now(vm_qemu.load_vms()).get("safe_headroom_gb") or 0)
    if need > free:
        return f"Skipped: the test start needs {need:g} GB of memory and {free:g} GB is free for machines now."
    return ""


def start_copy(job: dict[str, Any], snapshot: str, vm: dict[str, Any], shot_path: str, repl: Repl) -> dict[str, Any]:
    """The test start of a copy on this NAS; {"result": passed|failed|skipped, "said", "by"}."""
    from backend.services import vm_host, vm_qemu, vm_store

    try:
        folder = str(repl("replication.open_copy", job, snapshot=snapshot))
    except (OSError, RuntimeError, ValueError) as e:
        return {"result": "failed", "said": f"The copy could not be opened: {e}"[:300]}
    test_id = test_id_of(str(vm.get("id")))
    scratch = vm_store.vm_file(test_id, "")
    proc, pid = None, 0
    try:
        record = _record(folder)
        why = _room_for(record["vm"])
        if why:
            return {"result": "skipped", "said": why}
        shutil.rmtree(scratch, ignore_errors=True)
        os.makedirs(scratch)
        argv = argv_for(record["vm"], str(record["vm_dir"]), folder, scratch, test_id, vm_host._can_use_kvm())
        proc, pid = vm_qemu._spawn(test_id, argv)
        res, picture = watch(test_id, scratch, lambda: _running(proc, pid))
        if picture:
            with open(shot_path, "wb") as f:
                f.write(picture)
        return res
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
        return {"result": "failed", "said": f"The test start could not be made: {e}"[:300]}
    finally:
        if pid or proc is not None:
            _stop(test_id, proc, pid)
        shutil.rmtree(scratch, ignore_errors=True)
        vm_unit.drop_socket_dir(test_id)  # the hidden machine's emptied socket folder
        try:
            repl("replication.close_copy", job)
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[VM plans] the copy opened for the test stays open: %s", e)


def check_copy(job: dict[str, Any], snapshot: str, repl: Repl) -> dict[str, Any]:
    """The integrity check of a copy on another NAS; {"result", "said"}."""
    try:
        res = repl("replication.check_copy", job, snapshot=snapshot)
    except (OSError, RuntimeError, ValueError) as e:
        return {"result": "failed", "said": f"The other NAS could not be asked: {e}"[:300]}
    if not res.get("same"):
        return {"result": "failed", "said": "The copy on the other NAS is not the one sent from here."}
    if not res.get("ok"):
        return {"result": "failed", "said": f"The other NAS's pool is not healthy: {res.get('health')}"[:300]}
    return {"result": "passed", "said": "The copy on the other NAS is the one sent, and its pool is healthy."}


# ---- restore ----


def _copy_tree(src: str, dest: str) -> None:
    """src's files into dest, sharing blocks where the filesystem can (btrfs, ZFS block cloning)."""
    cp = shutil.which("cp") or "/bin/cp"
    vm_tools.run([cp, "-a", "--reflink=auto", "--", os.path.join(src, "."), dest + os.sep], timeout=6 * 3600)
    for left in ("qemu.pid", "screen.png"):
        if os.path.exists(os.path.join(dest, left)):
            os.remove(os.path.join(dest, left))


def _set_aside(home: str) -> str:
    """The machine's files moved into home/.replaced-<stamp> (same folder: a rename); when one
    can't be moved, those moved go back."""
    kept = os.path.join(home, f".replaced-{time.strftime('%Y%m%d-%H%M%S')}")
    os.makedirs(kept)
    try:
        for name in os.listdir(home):
            if not name.startswith(".replaced-"):
                os.rename(os.path.join(home, name), os.path.join(kept, name))
    except OSError:
        _move_back(kept, home)
        raise
    return kept


def _move_back(kept: str, home: str) -> None:
    for name in os.listdir(kept):
        os.rename(os.path.join(kept, name), os.path.join(home, name))
    os.rmdir(kept)


def _clear(home: str) -> None:
    """Everything in the machine's folder but the folders set aside: a partial copy."""
    for name in os.listdir(home):
        path = os.path.join(home, name)
        if name.startswith(".replaced-"):
            continue
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)


def _put_back(home: str, kept: str) -> None:
    """A restore over the machine that failed or was cut off: the partial copy goes, the machine's
    own files come back from the folder they were set aside in."""
    real = os.path.realpath(kept)
    if os.path.dirname(real) != os.path.realpath(home) or not os.path.basename(real).startswith(".replaced-"):
        raise OSError(f"{kept} is not a folder set aside in {home}")
    if not os.path.isdir(real):
        raise OSError(f"{kept} is gone")
    _clear(home)
    _move_back(real, home)


def _copy_over(folder: str, home: str, vm_id: str) -> str:
    """The copy in place of the machine's files, which are set aside (and noted as restore_kept
    while the copy runs, so a restart puts them back); the folder they are kept in. A copy that
    fails puts them back before the error goes on."""
    from backend.services import vm_qemu

    os.makedirs(home, exist_ok=True)
    kept = _set_aside(home)
    try:
        vm_qemu.save_fields(vm_id, {"restore_kept": kept})
        _copy_tree(folder, home)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        try:
            _put_back(home, kept)
        except OSError as e:
            logger.error("[VM plans] the restore of %s failed; its own files stay in %s: %s", vm_id, kept, e)
            raise
        vm_qemu.save_fields(vm_id, {}, drop=("restore_kept",))
        raise
    return kept


def _copy_new(folder: str, home: str) -> None:
    try:
        _copy_tree(folder, home)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        shutil.rmtree(home, ignore_errors=True)  # a new machine's folder: nothing in it but the copy
        raise


def put_back_interrupted() -> list[str]:
    """After Kiboto started again: a restore over a machine that a restart or crash cut off left
    a partial copy in its folder; the machine's own files come back. The machines put back."""
    from backend.services import vm_qemu

    done = []
    for vm in vm_qemu.load_vms():
        vm_id, kept = str(vm.get("id") or ""), str(vm.get("restore_kept") or "")
        if not kept or vm_places.busy(vm_id):
            continue
        try:
            _put_back(vm_places.path_of(vm_id), kept)
        except OSError as e:
            logger.error("[VM plans] %s: a restore was cut off and could not be undone: %s", vm_id, e)
            continue
        vm_qemu.save_fields(vm_id, {}, drop=("restore_kept",))
        logger.warning("[VM plans] %s: a restore was cut off; the machine's own files are back", vm_id)
        done.append(vm_id)
    return done


def _repoint(cfg: dict[str, Any], old_dir: str, home: str) -> None:
    """The machine's disk paths in its own folder."""
    cfg["disk_path"] = os.path.join(
        home, os.path.relpath(str(cfg.get("disk_path") or os.path.join(old_dir, "disk.qcow2")), old_dir)
    )
    extras = []
    for d in cfg.get("secondary_disks") or []:
        d = dict(d)
        if d.get("path"):
            d["path"] = os.path.join(home, os.path.relpath(str(d["path"]), old_dir))
        extras.append(d)
    cfg["secondary_disks"] = extras


def _open_for_restore(job: dict[str, Any], snapshot: str, repl: Repl) -> tuple[str, Callable[[], None]]:
    """The copy's folder, and what puts things back afterwards."""
    if job.get("target_type", "local") == "local":
        folder = str(repl("replication.open_copy", job, snapshot=snapshot))
        return folder, lambda: repl("replication.close_copy", job)
    got = repl("replication.bring_back", job, snapshot=snapshot)
    folder = str(got.get("path") if isinstance(got, dict) else got)
    return folder, lambda: vm_places.drop_restored(folder)


def restore_copy(
    plan: dict[str, Any], job: dict[str, Any], vm_id: str, snapshot: str, as_new: bool, name: str | None, repl: Repl
) -> dict[str, Any]:
    """A copy back as a new machine, or over the machine (off). {"vm_id", "vm_name", "kept"}."""
    folder, done = _open_for_restore(job, snapshot, repl)
    try:
        return _restore_from(folder, vm_id, as_new, name)
    finally:
        try:
            done()
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[VM plans] after restoring from %s, the copy stays open: %s", plan.get("name"), e)


def _restore_from(folder: str, vm_id: str, as_new: bool, name: str | None) -> dict[str, Any]:
    from backend.services import vm_backup, vm_qemu
    from backend.services.app_backup import VmIsRunning

    record = _record(folder)
    cfg, old_dir = dict(record["vm"]), str(record["vm_dir"])
    for left in ("place_kept", "replaced_kept", "restore_kept"):  # notes about the original machine's folder
        cfg.pop(left, None)
    if as_new:
        cfg = vm_backup._new_identity(cfg, name, {str(v.get("name") or "").lower() for v in vm_qemu.load_vms()})
    else:
        cfg["id"] = vm_id
    with vm_backup.held(cfg["id"]):  # the machine can't start while its files are copied
        if not as_new and vm_qemu.is_machine_running(vm_id):
            raise VmIsRunning(vm_id)
        home = vm_places.path_of(cfg["id"])
        _repoint(cfg, old_dir, home)
        vm_backup._check(cfg)
        kept = ""
        if as_new or not os.path.exists(home):  # new, or deleted since: its own dataset again (ADR 0015)
            vm_places.make_own(cfg["id"])
        if as_new:
            _copy_new(folder, home)
        else:
            kept = cfg["replaced_kept"] = _copy_over(folder, home, vm_id)
        with vm_qemu.VMS_LOCK:
            vm_qemu.save_vms([v for v in vm_qemu.load_vms() if v.get("id") != cfg["id"]] + [cfg])
    vm_backup._restore_desktop(cfg["id"], record.get("desktop"))
    return {"vm_id": cfg["id"], "vm_name": cfg.get("name"), "as_new": as_new, "kept": kept}
