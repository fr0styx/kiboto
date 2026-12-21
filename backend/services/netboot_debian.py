"""Install on a PC (ADR 0032): Debian's netboot installer files, downloaded when an administrator
turns the feature on and checked through Debian's own chain before they are kept:

    InRelease (gpgv, Debian's archive keyring on this machine)
      -> the SHA-256 of main/installer-amd64/current/images/SHA256SUMS in the signed part
        -> each file's SHA-256 in that list

Four files, about 55 MB: the Debian-signed kernel and the installer's initrd (served over HTTP), and
Debian's Microsoft-signed shim and Debian-signed GRUB for PCs with Secure Boot (served over TFTP).
They go to DATA_DIR/netboot/debian/<set>/ and `current.json` names the set; a set that fails a
check is never named, so the last good one stays. Only deb.debian.org is asked, over HTTPS.

Debian's netboot initrd carries no non-free firmware (the install discs do, since Debian 12), so a
PC whose wired network card needs some cannot reach Debian's mirror. The set therefore also holds
`firmware.cpio`, built as Debian's installer images build their firmware folder: a few of Debian's
non-free-firmware packages for wired network cards (about 9 MB), unchanged, under /firmware with a
Contents-firmware index that the installer's hw-detect reads to pick the package a card asked for.
It is served as one more initrd after Debian's; the installer then also installs that package on
the PC and turns on Debian's non-free-firmware section there. Its chain is the same InRelease:

    InRelease -> the SHA-256 of non-free-firmware/binary-amd64/Packages.gz and Contents-all.gz
      -> each package's SHA-256 and size in that Packages list"""

from __future__ import annotations

import gzip
import hashlib
import os
import re
import shutil
import time
from collections.abc import Callable
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json

MIRROR = "https://deb.debian.org/debian"
SUITE = "trixie"
SUMS_PATH = "main/installer-amd64/current/images/SHA256SUMS"
NETBOOT = "./netboot/debian-installer/amd64"
KEYRING = "/usr/share/keyrings/debian-archive-keyring.gpg"
# the files, with the most each may be
FILES = {
    "linux": 64 << 20,
    "initrd.gz": 192 << 20,
    "bootnetx64.efi": 8 << 20,
    "grubx64.efi": 16 << 20,
}
SMALL_MAX = 2 << 20  # InRelease, SHA256SUMS, the firmware section's Packages.gz and Contents-all.gz
# Debian's non-free firmware for wired network cards, the packages Debian's installer would pick:
# realtek (rtl_nic: r8169, r8125...), misc-nonfree (tg3, cxgb...), bnx2 and bnx2x (Broadcom)
FIRMWARE = "firmware.cpio"
FIRMWARE_PACKAGES = ("firmware-bnx2", "firmware-bnx2x", "firmware-misc-nonfree", "firmware-realtek")
FIRMWARE_SECTION = "non-free-firmware"
PACKAGES_PATH = f"{FIRMWARE_SECTION}/binary-amd64/Packages.gz"
CONTENTS_PATH = f"{FIRMWARE_SECTION}/Contents-all.gz"
DEB_MAX = 24 << 20  # one firmware package
UNPACKED_MAX = 16 << 20  # Packages or Contents-all once unpacked
_POOL = re.compile(
    r"pool/non-free-firmware/[a-z0-9]{1,5}/[a-z0-9][a-z0-9.+-]*/([a-z0-9][a-z0-9.+-]*_[A-Za-z0-9.+~-]+_all\.deb)"
)
_FW_PATH = re.compile(r"[A-Za-z0-9._+,@/-]*/firmware/[A-Za-z0-9._+,@/-]+")
BAD = ("BADSIG", "REVKEYSIG", "EXPKEYSIG")
_SHA_LINE = re.compile(r"^ ([0-9a-f]{64}) +([0-9]{1,12}) (\S+)$")
_SUM_LINE = re.compile(r"^([0-9a-f]{64})  (\S+)$")
Fetch = Callable[[str, str, int], None]  # url, path, most bytes
Run = Callable[..., tuple[int, str]]


class Unverified(ValueError):
    """A file that did not pass Debian's chain of checks: nothing of it is kept."""


def folder(data_dir: str = "") -> str:
    return os.path.join(data_dir or DATA_DIR, "netboot", "debian")


def current(data_dir: str = "") -> dict[str, Any]:
    """The checked set in use: {"id", "version", "files": {name: sha256}, "checked_at"}; {} before."""
    got = read_json(os.path.join(folder(data_dir), "current.json"), {})
    if not isinstance(got, dict) or not re.fullmatch(r"[0-9a-f]{16}", str(got.get("id") or "")):
        return {}
    return got


def path_of(name: str, data_dir: str = "") -> str:
    """A file of the checked set, or "" when there is none (a set kept before the firmware was
    added has no firmware.cpio until the feature is turned on again)."""
    cur = current(data_dir)
    known = {f: f for f in (*FILES, FIRMWARE)}.get(name)  # the set's own name, never the asked text
    if not known or not cur:
        return ""
    path = os.path.join(folder(data_dir), cur["id"], known)
    return path if os.path.isfile(path) and not os.path.islink(path) else ""


def signed_text(message: str) -> str:
    """The signed part of a clear-signed message (RFC 4880 7), dash-escaping undone. Refuses text
    before or after the one signed block, so nothing unsigned is ever read as Debian's."""
    head = "-----BEGIN PGP SIGNED MESSAGE-----\n"
    sig = "\n-----BEGIN PGP SIGNATURE-----\n"
    if not message.startswith(head) or message.count(head) != 1 or message.count(sig) != 1:
        raise Unverified("Debian's release file is not one clear-signed message.")
    rest = message[len(head) :]
    headers, sep, body = rest.partition("\n\n")
    if not sep or any(not line.startswith("Hash: ") for line in headers.splitlines()):
        raise Unverified("Debian's release file is not one clear-signed message.")
    text, _, tail = body.partition(sig)
    if not tail.rstrip().endswith("-----END PGP SIGNATURE-----"):
        raise Unverified("Debian's release file is not one clear-signed message.")
    return "\n".join(line[2:] if line.startswith("- ") else line for line in text.split("\n")) + "\n"


def signature_ok(status: str) -> bool:
    """gpgv's --status-fd words: at least one good, valid signature by a key in Debian's archive
    keyring and no bad, revoked or expired one (a signature by a key this machine does not have,
    an older archive key, is passed over, as apt does)."""
    good = valid = False
    for raw in status.splitlines():
        words = raw.split()
        if len(words) < 2 or words[0] != "[GNUPG:]":
            continue
        if words[1] in BAD:
            return False
        good = good or words[1] == "GOODSIG"
        valid = valid or words[1] == "VALIDSIG"
    return good and valid


def release_fields(text: str) -> dict[str, Any]:
    """Codename, Version and the SHA256 list of a release file's signed part."""
    fields: dict[str, Any] = {"sha256": {}}
    section = ""
    for line in text.splitlines():
        if line and not line[0].isspace():
            key, _, value = line.partition(":")
            section = key
            if key in ("Codename", "Version", "Suite", "Date"):
                fields[key.lower()] = value.strip()
            continue
        m = _SHA_LINE.match(line)
        if section == "SHA256" and m:
            fields["sha256"][m.group(3)] = (m.group(1), int(m.group(2)))
    return fields


def sums_of(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        m = _SUM_LINE.match(line.strip())
        if m:
            out[m.group(2)] = m.group(1)
    return out


def packages_of(text: str) -> dict[str, dict[str, str]]:
    """The stanzas of a Packages list: {package: {"Version", "Filename", "Size", "SHA256"}} (the
    first stanza of a name)."""
    out: dict[str, dict[str, str]] = {}
    for stanza in text.split("\n\n"):
        fields: dict[str, str] = {}
        for line in stanza.splitlines():
            if line and not line[0].isspace():
                key, _, value = line.partition(":")
                fields[key] = value.strip()
        name = fields.get("Package", "")
        if name and name not in out:
            out[name] = {k: fields.get(k, "") for k in ("Version", "Filename", "Size", "SHA256")}
    return out


def contents_index(text: str, debs: dict[str, str]) -> str:
    """Contents-firmware as Debian's installer images write it (debian-cd's make-firmware-image):
    one line per firmware file of the chosen packages, "/<path> <package file> <section>", which
    hw-detect greps for the file a network card asked for. `debs` is {package: package file}."""
    lines = []
    for line in text.splitlines():
        parts = line.rsplit(None, 1)
        if len(parts) != 2 or not _FW_PATH.fullmatch(parts[0].strip()):
            continue
        for owner in parts[1].split(","):
            deb = debs.get(owner.rsplit("/", 1)[-1])
            if deb:
                lines.append(f"{'/' + parts[0].strip():<55} {deb} {FIRMWARE_SECTION}\n")
    return "".join(sorted(lines))


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _fetch(url: str, path: str, most: int) -> None:
    """One file from Debian's server over HTTPS, at most `most` bytes."""
    import httpx

    if not url.startswith(MIRROR + "/"):
        raise Unverified("Only Debian's own server is asked.")
    got = 0
    with httpx.Client(timeout=60.0, follow_redirects=False) as client, client.stream("GET", url) as r:
        r.raise_for_status()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                got += len(chunk)
                if got > most:
                    raise Unverified(f"{url.rsplit('/', 1)[-1]} is larger than it can be.")
                f.write(chunk)


def _gpgv(path: str, run: Run) -> str:
    _code, said = run(["gpgv", "--status-fd", "1", "--keyring", KEYRING, path], timeout=60)
    return said or ""


def _run(cmd: list[str], timeout: float = 60) -> tuple[int, str]:
    from backend.services import host_basics

    return host_basics.run(cmd, timeout=timeout)


def _listed(work: str, fields: dict[str, Any], rel: str, fetch: Fetch) -> str:
    """A list the release file's signed part names (the firmware section's Packages.gz or
    Contents-all.gz): fetched, checked against its SHA-256 and size there, and unpacked."""
    if rel not in fields["sha256"]:
        raise Unverified("Debian's release file does not name the firmware section's lists.")
    want_sha, want_size = fields["sha256"][rel]
    name = os.path.basename(rel)
    path = os.path.join(work, name)
    fetch(f"{MIRROR}/dists/{SUITE}/{rel}", path, SMALL_MAX)
    if os.path.getsize(path) != want_size or _sha256(path) != want_sha:
        raise Unverified(f"Debian's {name} is not the one Debian signed.")
    try:
        with gzip.open(path, "rb") as f:
            raw = f.read(UNPACKED_MAX + 1)
    except (OSError, EOFError):
        raise Unverified(f"Debian's {name} could not be unpacked.") from None
    if len(raw) > UNPACKED_MAX:
        raise Unverified(f"Debian's {name} is larger than it can be.")
    return raw.decode("utf-8", errors="replace")


def firmware_plan(work: str, fields: dict[str, Any], fetch: Fetch) -> dict[str, dict[str, Any]]:
    """The network card firmware packages as Debian's signed Packages list names them:
    {package: {"version", "file", "path", "size", "sha256"}}. A package the list does not name is
    left out (logged); one it names in an unexpected way stops the whole set."""
    listed = packages_of(_listed(work, fields, PACKAGES_PATH, fetch))
    plan: dict[str, dict[str, Any]] = {}
    for name in FIRMWARE_PACKAGES:
        row = listed.get(name)
        if row is None:
            logger.warning("[Netboot] Debian's firmware list does not name %s: left out", name)
            continue
        m = _POOL.fullmatch(row["Filename"])
        size = int(row["Size"]) if row["Size"].isdigit() else 0
        if not m or not m.group(1).startswith(name + "_") or not re.fullmatch(r"[0-9a-f]{64}", row["SHA256"]):
            raise Unverified(f"Debian's firmware list names {name} in a way Kiboto does not take.")
        if not 0 < size <= DEB_MAX:
            raise Unverified(f"Debian's {name} is larger than it can be.")
        plan[name] = {
            "version": row["Version"],
            "file": m.group(1),
            "path": row["Filename"],
            "size": size,
            "sha256": row["SHA256"],
        }
    if not plan:
        raise Unverified("Debian's firmware list names none of the network card firmware packages.")
    return plan


def _firmware_cpio(work: str, fields: dict[str, Any], plan: dict[str, dict[str, Any]], fetch: Fetch) -> None:
    """firmware.cpio in `work`: each planned package, checked against the signed Packages list, and
    the Contents-firmware index from the signed Contents-all.gz, under firmware/ (newc, not
    packed again: the packages are packed already)."""
    from backend.services import netboot_initrd

    debs = {}
    files: list[tuple[str, bytes | None, int]] = []
    for name, row in sorted(plan.items()):
        dst = os.path.join(work, row["file"])
        fetch(f"{MIRROR}/{row['path']}", dst, DEB_MAX)
        if os.path.getsize(dst) != row["size"] or _sha256(dst) != row["sha256"]:
            raise Unverified(f"Debian's {name} is not the package Debian's list names.")
        with open(dst, "rb") as f:
            files.append((f"firmware/{row['file']}", f.read(), 0o644))
        os.unlink(dst)
        debs[name] = row["file"]
    index = contents_index(_listed(work, fields, CONTENTS_PATH, fetch), debs)
    if not index:
        raise Unverified("Debian's list of files names no firmware in the network card packages.")
    files.append(("firmware/Contents-firmware", index.encode(), 0o644))
    with open(os.path.join(work, FIRMWARE), "wb") as f:
        f.write(netboot_initrd.newc(files))


def refresh(
    data_dir: str = "",
    fetch: Fetch | None = None,
    run: Run | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Downloads and checks the newest set when Debian's list names files other than the set in use;
    returns the set in use. Unverified (nothing kept) when a check fails; OSError or httpx's errors
    when the server could not be reached. The set in use stays as it was in both cases."""
    fetch, run = fetch or _fetch, run or _run
    say = progress or (lambda _step: None)
    if not os.path.isfile(KEYRING):
        raise Unverified("Debian's archive keyring is not on this machine.")
    top = folder(data_dir)
    work = os.path.join(top, "incoming")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, mode=0o755)
    try:
        say("release")
        rel = os.path.join(work, "InRelease")
        fetch(f"{MIRROR}/dists/{SUITE}/InRelease", rel, SMALL_MAX)
        if not signature_ok(_gpgv(rel, run)):
            raise Unverified("Debian's release file is not signed with Debian's archive key.")
        with open(rel, encoding="utf-8", errors="replace") as f:
            fields = release_fields(signed_text(f.read()))
        if fields.get("codename") != SUITE or SUMS_PATH not in fields["sha256"]:
            raise Unverified("Debian's release file does not name the installer's files.")
        want_sha, want_size = fields["sha256"][SUMS_PATH]
        sums_file = os.path.join(work, "SHA256SUMS")
        fetch(f"{MIRROR}/dists/{SUITE}/{SUMS_PATH}", sums_file, SMALL_MAX)
        if os.path.getsize(sums_file) != want_size or _sha256(sums_file) != want_sha:
            raise Unverified("The installer's list of files is not the one Debian signed.")
        with open(sums_file, encoding="utf-8", errors="replace") as f:
            sums = sums_of(f.read())
        want = {name: sums.get(f"{NETBOOT}/{name}", "") for name in FILES}
        if not all(want.values()):
            raise Unverified("Debian's installer list does not name every network starter file.")
        firmware = firmware_plan(work, fields, fetch)
        parts = [want[n] for n in sorted(want)] + [firmware[n]["sha256"] for n in sorted(firmware)]
        set_id = hashlib.sha256("".join(parts).encode()).hexdigest()[:16]
        cur = current(data_dir)
        if cur.get("id") == set_id and all(path_of(n, data_dir) for n in (*FILES, FIRMWARE)):
            return cur
        for name, most in FILES.items():
            say(name)
            dst = os.path.join(work, name)
            fetch(
                f"{MIRROR}/dists/{SUITE}/main/installer-amd64/current/images/netboot/debian-installer/amd64/{name}",
                dst,
                most,
            )
            if _sha256(dst) != want[name]:
                raise Unverified(f"Debian's {name} is not the file Debian's list names.")
        say("firmware")
        _firmware_cpio(work, fields, firmware, fetch)
        final = os.path.join(top, set_id)
        shutil.rmtree(final, ignore_errors=True)
        os.replace(work, final)
        for name in ("InRelease", os.path.basename(PACKAGES_PATH), os.path.basename(CONTENTS_PATH)):
            os.unlink(os.path.join(final, name))
        record = {
            "id": set_id,
            "version": fields.get("version", ""),
            "files": want,
            "firmware": {n: {"version": r["version"], "sha256": r["sha256"]} for n, r in firmware.items()},
            "checked_at": time.time(),
        }
        atomic_write_json(os.path.join(top, "current.json"), record)
        _prune(top, keep=set_id)
        logger.info("[Netboot] Debian %s installer files checked and kept", record["version"])
        return record
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _prune(top: str, keep: str) -> None:
    """Older sets go once a new one is in use."""
    for name in os.listdir(top):
        path = os.path.join(top, name)
        if name != keep and re.fullmatch(r"[0-9a-f]{16}", name) and os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
