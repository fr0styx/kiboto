"""Interrupt a signed upgrade and revert on a private raw VM copy. See docs/OS_VM_DRILLS.md."""

import argparse
import json
import os
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path

if __package__:
    from .public_iso_check import TAG, verified_copy
else:
    from public_iso_check import TAG, verified_copy

STEPS = (
    ("update", "cut after update switch"),
    ("back", "cut during revert before switch"),
    ("recover", "recovered candidate and completed revert"),
    ("verify", "original release healthy"),
)


def run_vm(work, request, expected):
    # No SSH, host networking, shared folder or host device. Both release files are read-only.
    command = [
        "qemu-system-x86_64",
        "-accel",
        "tcg",
        "-cpu",
        "max",
        "-smp",
        "4",
        "-m",
        "4096",
        "-nic",
        "none",
        "-display",
        "none",
        "-no-reboot",
        "-smbios",
        "type=1,serial=KIBOTO-DISPOSABLE",
        "-drive",
        "file=guest.raw,format=raw,if=virtio,cache=writeback",
        "-device",
        "virtio-serial-pci",
        "-chardev",
        "stdio,id=lab,signal=off",
        "-device",
        "virtserialport,chardev=lab,name=org.kiboto.drill",
    ]
    for role in ("source", "target"):
        command.extend(
            [
                "-drive",
                f"if=none,id={role},format=raw,readonly=on,file={request[role]['name']}",
                "-device",
                f"virtio-blk-pci,drive={role},serial=LAB{role}",
            ]
        )
    client, guest = socket.socketpair()
    with client, guest, subprocess.Popen(command, cwd=work, stdin=guest, stdout=guest) as vm:
        guest.close()
        try:
            client.settimeout(2400)
            with client.makefile("rb") as stream:
                if stream.readline(128) != b"ready\n":
                    raise RuntimeError("The guest drill service did not start")
                client.sendall(json.dumps(request).encode() + b"\n")
                if stream.readline(128) != (expected + "\n").encode():
                    raise RuntimeError(f"Guest did not confirm: {expected}")
        finally:
            # Only this child. No QEMU monitor, host power action or guest shutdown at a cut.
            vm.kill()


def drill(source, target, releases, base, evidence, *, disposable=False):
    if not disposable or os.geteuid() == 0:
        raise ValueError("Run as an unprivileged user with --disposable-vm")
    if not all(TAG.fullmatch(tag) for tag in (source, target)):
        raise ValueError("Two release tags required")
    if tuple(map(int, source[1:].split("."))) >= tuple(map(int, target[1:].split("."))):
        raise ValueError("The candidate must be newer")
    if not base.is_file() or base.suffix != ".raw" or base.is_symlink():
        raise ValueError("A regular raw lab disk file is required")
    evidence.mkdir(mode=0o700, parents=True)
    report = {"passed": False, "stages": []}
    try:
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            work = Path(folder)
            request = {}
            for role, tag in (("source", source), ("target", target)):
                name = f"kiboto-{tag}-native-amd64.tar.zst"
                asset, digest = verified_copy(releases / tag, tag, name, work)
                request[role] = {"tag": tag, "name": name, "sha256": digest, "size": asset.stat().st_size}
                report[role] = request[role]
                # A raw virtual drive exposes whole sectors. Preserve the signed byte count above.
                with asset.open("ab") as f:
                    f.write(bytes(-f.tell() % 512))
            shutil.copyfile(base, work / "guest.raw")
            for phase, expected in STEPS:
                report["stage"] = phase
                run_vm(work, dict(request, phase=phase), expected)
                report["stages"].append(expected)
            report["passed"] = True
    finally:
        (evidence / "result.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("target")
    parser.add_argument("releases", type=Path)
    parser.add_argument("base", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--disposable-vm", dest="disposable", action="store_true")
    drill(**vars(parser.parse_args()))
