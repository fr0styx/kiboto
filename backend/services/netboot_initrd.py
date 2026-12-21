"""Install on a PC (ADR 0032): Kiboto's extra initrd for Debian's network installer.

The kernel unpacks it over Debian's own initrd (later files win, Debian's stay untouched), so the
installer finds the same answers and scripts the install stick carries, under /kiboto instead of
/cdrom/kiboto:

- preseed.cfg: packaging/image/preseed.cfg with its /cdrom/kiboto paths moved to /kiboto;
- late.sh, boot-files.sh, stick-source.sh: as on the stick (late.sh takes /kiboto when it is there);
- install.sh: the release's own install script, as the release published it (its checksum is in
  the release's SHA256SUMS, whose signature is Kiboto's build service's for that release, checked
  as updates check it);
- brand/: Kiboto's boot menu theme, splash and console font, as on the stick.

Written in Python in the newc format (no cpio program), gzipped."""

from __future__ import annotations

import gzip
import hashlib
import io
import os
import re
from collections.abc import Iterable
from typing import Any

from backend.config import DATA_DIR, logger

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
IMAGE_FILES = ("late.sh", "boot-files.sh", "stick-source.sh")
BRAND = ("grub", "plymouth", "fonts", "apply.sh")
INSTALLER_MAX = 1 << 20
SUMS_MAX = 64 * 1024
SIGNATURE_MAX = 1 << 20
MARK = "from-network"  # late.sh: the files are under /kiboto, not on a stick


def entry(name: str, data: bytes, mode: int, ino: int) -> bytes:
    """One newc record (070701): the header's thirteen 8-digit hex fields, the name with its NUL,
    padded to 4 bytes, then the data padded to 4 bytes. Owned by root, dated 0 (the same input
    gives the same bytes)."""
    raw = name.encode()
    fields = (ino, mode, 0, 0, 2 if mode & 0o040000 else 1, 0, len(data), 0, 0, 0, 0, len(raw) + 1, 0)
    head = b"070701" + b"".join(f"{v:08X}".encode() for v in fields) + raw + b"\0"
    head += b"\0" * (-len(head) % 4)
    return head + data + b"\0" * (-len(data) % 4)


def newc(files: Iterable[tuple[str, bytes | None, int]]) -> bytes:
    """A newc archive of (name, data or None for a folder, permission bits), each folder before
    what is in it, ending with the TRAILER!!! record."""
    out = io.BytesIO()
    made: set[str] = set()
    ino = 1
    for name, data, perm in files:
        if name.startswith("/") or ".." in name.split("/") or not name:
            raise ValueError("a relative name inside the archive")
        parts = name.split("/")
        for i in range(1, len(parts) + (1 if data is None else 0)):
            folder = "/".join(parts[:i])
            if folder not in made:
                made.add(folder)
                out.write(entry(folder, b"", 0o040755, ino))
                ino += 1
        if data is not None:
            out.write(entry(name, data, 0o100000 | perm, ino))
            ino += 1
    out.write(entry("TRAILER!!!", b"", 0, 0))
    return out.getvalue()


def read_newc(blob: bytes) -> dict[str, bytes | None]:
    """The names and data of a newc archive (for the tests and the check after building)."""
    out: dict[str, bytes | None] = {}
    at = 0
    while at + 110 <= len(blob):
        if blob[at : at + 6] != b"070701":
            raise ValueError("not a newc archive")
        f = [int(blob[at + 6 + 8 * i : at + 14 + 8 * i], 16) for i in range(13)]
        mode, size, namesize = f[1], f[6], f[11]
        name = blob[at + 110 : at + 110 + namesize - 1].decode()
        at += 110 + namesize
        at += -at % 4
        data = blob[at : at + size]
        at += size
        at += -at % 4
        if name == "TRAILER!!!":
            return out
        out[name] = None if mode & 0o040000 else data
    raise ValueError("the archive has no end")


def preseed(text: str) -> str:
    """The stick's answers for the network: its files are under /kiboto."""
    return text.replace("/cdrom/kiboto/", "/kiboto/")


def _read(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _brand_files(root: str) -> list[tuple[str, bytes | None, int]]:
    brand = os.path.join(root, "packaging", "brand")
    out: list[tuple[str, bytes | None, int]] = []
    for part in BRAND:
        top = os.path.join(brand, part)
        if os.path.isfile(top):
            out.append((f"kiboto/brand/{part}", _read(top), 0o644))
            continue
        for here, dirs, names in os.walk(top):
            dirs.sort()
            for name in sorted(names):
                path = os.path.join(here, name)
                if os.path.islink(path):
                    continue
                rel = os.path.relpath(path, brand).replace(os.sep, "/")
                out.append((f"kiboto/brand/{rel}", _read(path), 0o644))
    return out


def files(installer: bytes, root: str = "") -> list[tuple[str, bytes | None, int]]:
    """What goes in, from this release's own packaging folder and the release's install script."""
    root = root or HERE
    image = os.path.join(root, "packaging", "image")
    with open(os.path.join(image, "preseed.cfg"), encoding="utf-8") as f:
        answers = preseed(f.read())
    out: list[tuple[str, bytes | None, int]] = [
        ("kiboto/preseed.cfg", answers.encode(), 0o644),
        ("kiboto/install.sh", installer, 0o755),
        (f"kiboto/{MARK}", b"", 0o644),
    ]
    out += [(f"kiboto/{name}", _read(os.path.join(image, name)), 0o755) for name in IMAGE_FILES]
    return out + _brand_files(root)


def build(installer: bytes, data_dir: str = "", root: str = "") -> str:
    """The extra initrd, kept in the data folder by its content; its path."""
    blob = newc(files(installer, root))
    digest = hashlib.sha256(blob).hexdigest()[:16]
    top = os.path.join(data_dir or DATA_DIR, "netboot")
    os.makedirs(top, exist_ok=True)
    path = os.path.join(top, f"kiboto-{digest}.cpio.gz")
    if not os.path.isfile(path):
        tmp = path + ".part"
        with open(tmp, "wb") as f:
            f.write(gzip.compress(blob, 9, mtime=0))
        os.replace(tmp, path)
        for name in os.listdir(top):
            if re.fullmatch(r"kiboto-[0-9a-f]{16}\.cpio\.gz", name) and name != os.path.basename(path):
                os.unlink(os.path.join(top, name))
    return path


def release_installer(version: str, data_dir: str = "", client: Any = None, verifier: Any = None) -> bytes:
    """The release's install.sh: its checksum read from the release's SHA256SUMS, whose signature
    must be Kiboto's build service's for that very release (native_bundle.verify_sums). Kept once
    fetched; ValueError when the release has none or the checks fail."""
    import httpx

    from backend.services import native_bundle

    tag = native_bundle.tag_of(version)
    if not tag:
        raise ValueError("This Kiboto is not a released version, so it has no install script to hand out.")
    top = os.path.join(data_dir or DATA_DIR, "netboot", "release")
    kept = os.path.join(top, f"install-{tag}.sh")
    if os.path.isfile(kept):
        return _read(kept)
    own = client is None
    client = client or httpx.Client(timeout=30.0, follow_redirects=True)
    try:
        base = f"{native_bundle.RELEASES}/{tag}"
        sums = _small(client, f"{base}/{native_bundle.SUMS}", SUMS_MAX)
        signature = _small(client, f"{base}/{native_bundle.SIGNATURE}", SIGNATURE_MAX)
        native_bundle.verify_sums(sums, signature, tag, verifier)
        want = native_bundle.checksums(sums).get("install.sh")
        if not want:
            raise ValueError(f"Release {tag} lists no install script.")
        script = _small(client, f"{base}/install.sh", INSTALLER_MAX)
        if hashlib.sha256(script).hexdigest() != want:
            raise ValueError(f"The install script of {tag} is not the one the release signed.")
    except httpx.HTTPError as e:
        raise ValueError(f"Kiboto's release {tag} could not be reached: {type(e).__name__}.") from None
    finally:
        if own:
            client.close()
    os.makedirs(top, exist_ok=True)
    with open(kept + ".part", "wb") as f:
        f.write(script)
    os.replace(kept + ".part", kept)
    logger.info("[Netboot] Install script of %s checked and kept", tag)
    return script


def _small(client: Any, url: str, limit: int) -> bytes:
    with client.stream("GET", url) as r:
        if r.status_code == 404:
            raise ValueError(f"The release has no {url.rsplit('/', 1)[-1]}.")
        r.raise_for_status()
        body = b""
        for chunk in r.iter_bytes():
            body += chunk
            if len(body) > limit:
                raise ValueError(f"{url.rsplit('/', 1)[-1]} is larger than such a file can be.")
        return body
