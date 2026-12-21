"""Starts one catalog system's network recipe in QEMU (Install on a PC, ADR 0032 N2; weekly in CI).

    python scripts/netboot_recipe_check.py <catalog id> [--work DIR] [--minutes 25]

It downloads the system's pinned disc (the catalog's SHA-256 checked while it comes), checks it along
its distribution's signed chain with Kiboto's own code (netboot_systems.check: the distribution's key,
its signature, the signed checksum), then serves it on a local port the way Kiboto serves a started
PC (each file inside the disc as byte ranges through disc_image, the whole disc for Ubuntu) and
starts the recipe's kernel and initrd in QEMU with the recipe's own command line, pointed at that
port through QEMU's user network (the host is 10.0.2.2 there).

It passes when the installer has fetched the last of the recipe's files whole (Ubuntu's disc,
Fedora's install.img or live image, Alpine's modloop, Arch's live system): the kernel and initrd
started, found the network and fetched the rest of themselves from Kiboto's addresses. It fails
after the time limit, printing the end of the serial console. Debian's recipe is N1's checked netboot
set started as Debian's own netboot starts it, so it is not run here. Needs the network, gpgv and
qemu-system-x86_64; nothing here runs in the test suite.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOKEN = "K" * 43  # the check's own job token: the recipe's addresses have the shape a PC's have
MAC = "52:54:00:12:34:56"


def download(url: str, dest: str, sha256: str) -> None:
    """The pinned disc, its SHA-256 checked while it comes; kept when it is already there."""
    if os.path.isfile(dest):
        return
    h = hashlib.sha256()
    req = urllib.request.Request(url, headers={"User-Agent": "Kiboto-Hypervisor/2.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(dest + ".part", "wb") as out:  # noqa: S310
        while chunk := resp.read(4 << 20):
            h.update(chunk)
            out.write(chunk)
    if h.hexdigest() != sha256:
        os.unlink(dest + ".part")
        raise SystemExit(f"{url}: not the pinned disc")
    os.replace(dest + ".part", dest)


class Served:
    """What the installer fetched: bytes per file, and the moment the last mark came whole."""

    def __init__(self, marks: tuple[str, ...]):
        self.marks = marks
        self.got: dict[str, int] = {}
        self.done = threading.Event()
        self.lock = threading.Lock()

    def add(self, name: str, n: int, size: int) -> None:
        with self.lock:
            self.got[name] = self.got.get(name, 0) + n
            if name == self.marks[-1] and self.got[name] >= size:
                self.done.set()


def handler(disc: str, served: Served) -> type[BaseHTTPRequestHandler]:
    from backend.services import disc_image
    from backend.services.dlna_server import byte_range

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:  # one line per request on stderr
            sys.stderr.write("http: " + (fmt % args) + "\n")

        def do_HEAD(self) -> None:  # noqa: N802
            self.do_GET(body=False)

        def do_GET(self, body: bool = True) -> None:  # noqa: N802
            prefix = f"/t/{TOKEN}/"
            if not self.path.startswith(prefix):
                return self.send_error(404)
            rest = self.path[len(prefix) :].split("?", 1)[0]
            if rest == "disc.iso":
                name, size = "disc", os.path.getsize(disc)
                extents = [[0, size]]
            elif rest.startswith("iso/"):
                try:
                    row, extents = disc_image.readable_file(disc, rest[4:], who="check")
                except disc_image.ImageError:
                    return self.send_error(404)
                name, size = rest[4:], int(row["size"])
            else:
                return self.send_error(404)
            span = byte_range(self.headers.get("Range"), size) if size else None
            if isinstance(span, str):
                return self.send_error(416)
            first, last = span if span else (0, size - 1)
            self.send_response(206 if span else 200)
            self.send_header("Content-Length", str(max(0, last - first + 1)))
            self.send_header("Accept-Ranges", "bytes")
            if span:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            self.end_headers()
            if not body or size == 0:
                return None
            for chunk in disc_image.read_span(disc, extents, first, last - first + 1):
                self.wfile.write(chunk)
                served.add(name, len(chunk), size)
            return None

    return Handler


def extract(disc: str, inner: str, dest: str) -> str:
    from backend.services import disc_image

    row, extents = disc_image.readable_file(disc, inner, who="check")
    with open(dest, "wb") as out:
        for chunk in disc_image.read_span(disc, extents, 0, int(row["size"])):
            out.write(chunk)
    return dest


def qemu_command(kernel: str, initrd: str, args: str, ram_gb: int) -> list[str]:
    accel = ["-accel", "kvm", "-accel", "tcg"] if os.access("/dev/kvm", os.W_OK) else ["-accel", "tcg"]
    return [
        "qemu-system-x86_64",
        *accel,
        "-machine",
        "q35",
        "-m",
        str(ram_gb * 1024 + 512),
        "-smp",
        "2",
        "-nographic",
        "-no-reboot",
        "-kernel",
        kernel,
        "-initrd",
        initrd,
        "-append",
        args + " console=ttyS0",
        "-netdev",
        "user,id=n0",
        "-device",
        f"virtio-net-pci,netdev=n0,mac={MAC}",
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cid")
    ap.add_argument("--work", default="")
    ap.add_argument("--minutes", type=float, default=25)
    opts = ap.parse_args(argv)
    work = opts.work or tempfile.mkdtemp(prefix="kb-netboot-")
    os.environ.setdefault("DATA_DIR", os.path.join(work, "data"))
    sys.path.insert(0, str(ROOT))
    from backend.services import netboot_systems as systems
    from backend.services import vm_catalog

    rec, item = systems.recipe(opts.cid), vm_catalog.entry(opts.cid)
    if not rec or not item or rec["source"] != "iso":
        print(f"{opts.cid}: no recipe from a disc to start", file=sys.stderr)
        return 2
    disc = os.path.join(work, vm_catalog.kept_name(item))
    download(item["download_url"], disc, item["sha256"])
    systems.check(opts.cid, disc, data_dir=work, say=lambda step: print(f"check: {step}", flush=True))
    print(f"{opts.cid}: the disc passed its distribution's signature check", flush=True)
    served = Served(tuple(rec["marks"]))
    server = ThreadingHTTPServer(("0.0.0.0", 0), handler(disc, served))  # noqa: S104 (QEMU's user network)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    plan = systems.boot_plan(opts.cid, f"http://10.0.2.2:{server.server_address[1]}", TOKEN, MAC)
    kernel = extract(disc, rec["kernel"], os.path.join(work, "kernel"))
    initrd = extract(disc, rec["initrds"][0], os.path.join(work, "initrd"))
    console = os.path.join(work, "console.log")
    with open(console, "wb") as out:
        proc = subprocess.Popen(  # noqa: S603 (fixed program, our own arguments)
            qemu_command(kernel, initrd, plan["args"] + plan["tail"], rec["ram_gb"]),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
        )
        ok = served.done.wait(opts.minutes * 60)
        proc.kill()
        proc.wait(30)
    server.shutdown()
    tail = pathlib.Path(console).read_bytes()[-6000:].decode("utf-8", "replace")
    if not ok:
        print(f"{opts.cid}: FAILED, the installer did not fetch {rec['marks'][-1]} in time", file=sys.stderr)
        print(f"fetched: {served.got}\n--- console ---\n{tail}", file=sys.stderr)
        return 1
    print(f"{opts.cid}: PASSED, the installer fetched {rec['marks'][-1]} whole ({time.strftime('%Y-%m-%d')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
