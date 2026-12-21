"""The disk tools the newer virtual machine work runs (qemu-img, an ISO maker), from one place.

None of them needs root: they read and write files in the machines' and installers' folders,
which belong to Kiboto's own user (ADR 0006). qemu-img convert reports its progress with -p as
"(12.34/100%)"; run() hands each percentage to on_progress, so a backup, a clone, an export or an
import shows how far it is in the Jobs centre.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from typing import Any

_PROGRESS = re.compile(rb"\((\d+(?:\.\d+)?)/100%\)")


class ToolError(RuntimeError):
    """A tool ended with an error; the message is its own last words."""


def qemu_img() -> str:
    return shutil.which("qemu-img") or "/usr/bin/qemu-img"


def _pump(stream: Any, sink: list[bytes], on_progress: Callable[[float], None] | None) -> None:
    buf = b""
    for chunk in iter(lambda: stream.read(256), b""):
        sink.append(chunk)
        if on_progress is None:
            continue
        buf = (buf + chunk)[-512:]
        found = _PROGRESS.findall(buf)
        if found:
            on_progress(float(found[-1]))
            buf = b""


def run(
    argv: list[str],
    timeout: float = 600.0,
    on_progress: Callable[[float], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> str:
    """Runs a tool and returns what it printed; ToolError when it fails, takes too long or is
    cancelled (it is ended then)."""
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out: list[bytes] = []
    err: list[bytes] = []
    readers = [
        threading.Thread(target=_pump, args=(proc.stdout, out, on_progress), daemon=True),
        threading.Thread(target=_pump, args=(proc.stderr, err, None), daemon=True),
    ]
    for t in readers:
        t.start()
    waited = 0.0
    while proc.poll() is None:
        if (cancelled and cancelled()) or waited >= timeout:
            proc.kill()
            proc.wait()
            raise ToolError("cancelled" if cancelled and cancelled() else f"{os.path.basename(argv[0])} took too long")
        try:
            proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            waited += 0.5
    for t in readers:
        t.join(timeout=5)
    text = b"".join(out).decode("utf-8", errors="replace")
    if proc.returncode != 0:
        said = b"".join(err).decode("utf-8", errors="replace").strip().splitlines()
        raise ToolError(said[-1] if said else f"{os.path.basename(argv[0])} exited {proc.returncode}")
    return text


def image_info(path: str, runner: Callable[..., str] | None = None) -> dict[str, Any]:
    """qemu-img's description of a disk image: format, virtual-size, backing file, snapshots."""
    text = (runner or run)([qemu_img(), "info", "-U", "--output=json", path], timeout=60)
    try:
        info = json.loads(text or "{}")
    except ValueError as e:
        raise ToolError("qemu-img gave no description of the image") from e
    return info if isinstance(info, dict) else {}


def written_on_top(path: str, runner: Callable[..., str] | None = None) -> bool:
    """A qcow2 disk on a backing file holds something of its own: qemu-img map names a range at
    depth 0 (data, zeros written over the base, or room past the base's end after a resize). True
    when qemu-img can't tell: the caller then reads the whole disk rather than trust the base alone."""
    try:
        text = (runner or run)([qemu_img(), "map", "-U", "-f", "qcow2", "--output=json", path], timeout=600)
        ranges = json.loads(text or "")
    except (ToolError, ValueError):
        return True
    if not isinstance(ranges, list):
        return True
    return any(not isinstance(r, dict) or r.get("depth", 0) == 0 for r in ranges)


class NotStandalone(ValueError):
    """An image file that names another file to read: a backing file, an external data file, or a
    VMDK extent or parent outside its own folder."""


# the disk formats Kiboto reads from elsewhere, named to qemu-img with -f: it never guesses
QEMU_FORMATS = {"vmdk", "vdi", "vhdx", "vpc", "qcow2", "raw"}

_EXTENT = re.compile(r'^\s*(?:RW|RDONLY|NOACCESS)\s+\d+\s+\w+(?:\s+"([^"]*)")?', re.M)
# QEMU looks for the parent's name anywhere in the descriptor, not only at a line's start
_PARENT_HINT = re.compile(r'parentFileNameHint\s*=\s*"([^"]*)"')
DESCRIPTOR_MAX = (1 << 20) - 1  # what QEMU reads of a VMDK descriptor (vmdk_read_desc)
_PROBE = 4096  # QEMU decides a text file is a VMDK descriptor from its first 2 KB (vmdk_probe)


def _vmdk_refs(text: str) -> list[tuple[str, str]]:
    out = [("extent", name) for name in _EXTENT.findall(text) if name]
    return out + [("parent", name) for name in _PARENT_HINT.findall(text) if name]


def is_descriptor(head: bytes) -> bool:
    """A VMDK text descriptor, as QEMU itself decides (vmdk_probe: comment and blank lines, then
    "version=N"), or one that says what it is. Looser than QEMU, never stricter."""
    if b"\0" not in head[:512] and (head.lstrip().startswith(b"# Disk DescriptorFile") or b"createType" in head[:512]):
        return True
    for line in head.split(b"\n"):
        if line.startswith(b"#") or not line.strip():
            continue
        return line.lstrip().startswith(b"version=")
    return False


def _qcow_refs(f: Any, head: bytes) -> list[tuple[str, str]]:
    out = []
    off, size = int.from_bytes(head[8:16], "big"), int.from_bytes(head[16:20], "big")
    if off and size:
        f.seek(off)
        out.append(("backing", f.read(min(size, 4096)).decode("utf-8", "replace")))
    if int.from_bytes(head[4:8], "big") >= 3 and len(head) >= 80 and int.from_bytes(head[72:80], "big") & 4:
        out.append(("data-file", ""))  # incompatible feature bit 2: the data lives in another file
    return out


def _qed_refs(f: Any, head: bytes) -> list[tuple[str, str]]:
    """A QED image's backing file: feature bit 0, its name at the offset and size the header gives."""
    features = int.from_bytes(head[16:24], "little")
    off, size = int.from_bytes(head[56:60], "little"), int.from_bytes(head[60:64], "little")
    if not (features & 1 or (off and size)):
        return []
    name = ""
    if off and size:
        f.seek(off)
        name = f.read(min(size, 4096)).decode("utf-8", "replace")
    return [("backing", name)]


def header_refs(path: str) -> list[tuple[str, str]]:
    """The other files an image's own header names, read from the file itself so that nothing else
    is opened: a qcow2's or QED's backing file, a qcow2's external data file, a VMDK descriptor's
    extents and parent (as much of the descriptor as QEMU reads).
    [(kind, name)], kind one of backing, data-file, extent, parent."""
    with open(path, "rb") as f:
        head = f.read(_PROBE)
        if head[:4] == b"QFI\xfb" and len(head) >= 20:
            return _qcow_refs(f, head)
        if head[:4] == b"QED\0" and len(head) >= 64:
            return _qed_refs(f, head)
        if head[:4] == b"KDMV" and len(head) >= 44:  # a sparse VMDK with its descriptor inside
            off, size = int.from_bytes(head[28:36], "little"), int.from_bytes(head[36:44], "little")
            if not off or not size:
                return []
            f.seek(off * 512)
            return _vmdk_refs(f.read(DESCRIPTOR_MAX).decode("utf-8", "replace"))
        if is_descriptor(head):
            f.seek(0)
            return _vmdk_refs(f.read(DESCRIPTOR_MAX).decode("utf-8", "replace"))
    return []


def _beside(name: str, folder: str, own: str) -> bool:
    """A file name that stays in `folder`: plain, no protocol, and a regular file when it is there."""
    if not name or ":" in name or (os.sep in name and not os.path.isabs(name)) or "\\" in name:
        return False
    real = os.path.realpath(name if os.path.isabs(name) else os.path.join(folder, name))
    if real == own:
        return True
    return os.path.dirname(real) == folder and (not os.path.lexists(real) or os.path.isfile(real))


def check_header(path: str, folder: str | None = None) -> tuple[str, str]:
    """NotStandalone when the image's header names a file other than a VMDK extent beside it in
    `folder` (by default its own folder); else (its real path, the folder's)."""
    own = os.path.realpath(path)
    folder = os.path.realpath(folder or os.path.dirname(own))
    for kind, name in header_refs(own):
        if kind != "extent" or not _beside(name, folder, own):
            raise NotStandalone(f"{os.path.basename(own)} reads another file ({kind}{': ' + name if name else ''}).")
    return own, folder


def standalone_info(path: str, folder: str | None = None, runner: Callable[..., str] | None = None) -> dict[str, Any]:
    """qemu-img's description of an image that reads nothing but itself (and, for a VMDK, extents
    that are plain files beside it in `folder`, by default its own folder); NotStandalone otherwise.
    The header is checked first, so qemu-img never opens a file the image names."""
    own, folder = check_header(path, folder)
    info = image_info(own, runner)
    data = (info.get("format-specific") or {}).get("data") or {}
    if info.get("backing-filename") or info.get("full-backing-filename") or data.get("data-file"):
        raise NotStandalone(f"{os.path.basename(own)} reads another file (backing).")
    if str(info.get("filename") or "").startswith("json:"):
        raise NotStandalone(f"{os.path.basename(own)} is not a plain file.")
    for ext in data.get("extents") or []:
        name = str((ext or {}).get("filename") or "") if isinstance(ext, dict) else ""
        if name and not _beside(name, folder, own):
            raise NotStandalone(f"{os.path.basename(own)} reads another file (extent: {name}).")
    return info


def convert(
    src: str,
    dst: str,
    out_fmt: str = "qcow2",
    *,
    src_fmt: str | None = None,
    snapshot: str | None = None,
    options: str | None = None,
    share: bool = False,
    on_progress: Callable[[float], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    runner: Callable[..., str] | None = None,
) -> None:
    """qemu-img convert with progress. share reads a disk a running machine holds (-U); snapshot
    reads one of its internal snapshots, which does not change while it is read."""
    argv = [qemu_img(), "convert", "-p"]
    if share:
        argv.append("-U")
    if src_fmt:
        argv += ["-f", src_fmt]
    if snapshot:
        argv += ["-l", f"snapshot.name={snapshot}"]
    argv += ["-O", out_fmt]
    if options:
        argv += ["-o", options]
    argv += [src, dst]
    (runner or run)(argv, timeout=6 * 3600, on_progress=on_progress, cancelled=cancelled)


def iso_maker() -> list[str]:
    """The first ISO maker the machine has, as the start of its command, or [] (vm_cloudinit then
    writes the image itself)."""
    for name in ("genisoimage", "mkisofs"):
        found = shutil.which(name)
        if found:
            return [found]
    found = shutil.which("xorriso")
    return [found, "-as", "mkisofs"] if found else []
