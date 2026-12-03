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
