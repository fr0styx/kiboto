"""The images light machines are made from: the official LXC image server's signed list.

images.linuxcontainers.org signs its list of images (meta/1.0/index-system, with index-system.asc)
and, in each build's folder, the list of its files' SHA-256 sums (SHA256SUMS, with SHA256SUMS.asc),
with the Linux Containers image key. Kiboto believes an image only along that chain:

1. the list's signature is good and made by the pinned key (SIGNER), checked with gpgv
   against a keyring that holds that key alone;
2. the build named is the one the list names now for that system and release (its folder is made
   from the list's own words, never from what a person sent);
3. SHA256SUMS of that build is signed the same way, and rootfs.tar.xz and meta.tar.xz have the sums
   it names.

The key itself comes from keyserver.ubuntu.com once (an outside host, docs/PRIVACY.md) and is kept
only when its fingerprint is the pinned one; gpgv then refuses any signature made by another key.
Only the two hosts below are ever asked, over HTTPS. No heavy imports: the host door uses this.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import ssl
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from backend.services import lxc_rules

SERVER = "https://images.linuxcontainers.org"
INDEX = "/meta/1.0/index-system"
SIGNER = "E7FB0CAEC8173D669066514CBAEFF88C22F6E216"  # Linux Containers image server
KEY_URL = "https://keyserver.ubuntu.com/pks/lookup?op=get&options=mr&search=0x" + SIGNER
HOSTS = ("images.linuxcontainers.org", "keyserver.ubuntu.com")
ARCH, VARIANT = "amd64", "default"
INDEX_MAX = 1 << 20
SMALL_MAX = 64 * 1024
IMAGE_MAX = 2 << 30
FILES = ("meta.tar.xz", "rootfs.tar.xz")
NAMES = {  # friendly words for the releases people know by number
    ("debian", "bookworm"): "Debian 12 (bookworm)",
    ("debian", "trixie"): "Debian 13 (trixie)",
    ("debian", "forky"): "Debian 14 (forky, testing)",
    ("ubuntu", "jammy"): "Ubuntu 22.04 LTS (jammy)",
    ("ubuntu", "noble"): "Ubuntu 24.04 LTS (noble)",
    ("archlinux", "current"): "Arch Linux",
}
CACHE_SECS = 3600

Run = Callable[..., Any]
Fetch = Callable[[str, str, int], None]


class Unverified(ValueError):
    """The image list or an image did not pass the signature or sum check: nothing is made."""


# --- the list -----------------------------------------------------------------------------------


def parse_index(text: str) -> list[dict[str, str]]:
    """The amd64 default images of the offered systems in the list: {distro, release, serial, path}.
    A line that does not fit (a path other than the one its own words make) is left out."""
    out = []
    for raw in text.splitlines():
        parts = raw.strip().split(";")
        if len(parts) != 6:
            continue
        distro, release, arch, variant, serial, path = parts
        if distro not in lxc_rules.DISTROS or arch != ARCH or variant != VARIANT:
            continue
        if not lxc_rules.RELEASE.fullmatch(release) or not lxc_rules.SERIAL.fullmatch(serial):
            continue
        if path != image_path(distro, release, serial):
            continue
        out.append({"distro": distro, "release": release, "serial": serial, "path": path})
    return out


def image_path(distro: str, release: str, serial: str) -> str:
    return f"/images/{distro}/{release}/{ARCH}/{VARIANT}/{serial}/"


def label(distro: str, release: str) -> str:
    return NAMES.get((distro, release)) or f"{lxc_rules.DISTROS.get(distro, distro)} {release}"


def choices(entries: list[dict[str, str]]) -> list[dict[str, str]]:
    """What the chooser shows: each system's releases, the newest first within a system (edge and
    testing releases last)."""

    def order(e: dict[str, str]) -> tuple[int, int, list[Any]]:
        rel = e["release"]
        nums = [int(p) if p.isdigit() else 0 for p in re.split(r"[.]", rel)]
        named = [k[1] for k in NAMES if k[0] == e["distro"]]
        rank = named.index(rel) if rel in named else -1
        late = 1 if rel in ("edge", "forky") else 0
        return (list(lxc_rules.DISTROS).index(e["distro"]), late, [-rank, *[-n for n in nums]])

    return [
        {
            "distro": e["distro"],
            "release": e["release"],
            "label": label(e["distro"], e["release"]),
            "serial": e["serial"],
        }
        for e in sorted(entries, key=order)
    ]


def find(entries: list[dict[str, str]], distro: str, release: str, serial: str) -> dict[str, str]:
    """The list's entry for exactly that build; refused when the list names another one now."""
    for e in entries:
        if e["distro"] == distro and e["release"] == release:
            if e["serial"] != serial:
                raise lxc_rules.Refused("A newer image of that system came out: choose it again.")
            return e
    raise lxc_rules.Refused("That system is not in the signed image list.")


def parse_sums(text: str) -> dict[str, str]:
    """{file: sha256} for the files Kiboto uses, from a SHA256SUMS file."""
    out = {}
    for raw in text.splitlines():
        m = re.fullmatch(r"([0-9a-f]{64})\s+\*?(\S+)", raw.strip())
        if m and m.group(2) in FILES:
            out[m.group(2)] = m.group(1)
    return out


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --- signatures ---------------------------------------------------------------------------------


def _crc24(data: bytes) -> int:
    crc = 0xB704CE
    for byte in data:
        crc ^= byte << 16
        for _ in range(8):
            crc <<= 1
            if crc & 0x1000000:
                crc ^= 0x1864CFB
    return crc & 0xFFFFFF


def dearmor(text: str) -> bytes:
    """The binary key of an ASCII-armored public key block, its checksum checked (gpgv reads
    binary keyrings)."""
    lines = text.replace("\r", "").split("\n")
    try:
        start = lines.index("-----BEGIN PGP PUBLIC KEY BLOCK-----")
        end = lines.index("-----END PGP PUBLIC KEY BLOCK-----", start)
    except ValueError:
        raise Unverified("The image key is not a public key block.") from None
    body = lines[start + 1 : end]
    while body and body[0].strip() and ":" in body[0]:  # armor headers ("Comment: ...")
        body = body[1:]
    body = [b.strip() for b in body if b.strip()]
    crc = None
    if body and body[-1].startswith("="):
        crc = body.pop()[1:]
    try:
        data = base64.b64decode("".join(body), validate=True)
    except ValueError:
        raise Unverified("The image key is damaged.") from None
    if crc is not None and base64.b64decode(crc) != _crc24(data).to_bytes(3, "big"):
        raise Unverified("The image key is damaged.")
    if not data:
        raise Unverified("The image key is empty.")
    return data


BAD = ("BADSIG", "ERRSIG", "EXPSIG", "EXPKEYSIG", "REVKEYSIG", "NO_PUBKEY")


def signer_ok(status: str, fingerprint: str | None = None) -> bool:
    """Whether gpgv's --status-fd words say one good signature by the pinned key (the primary key's
    fingerprint, VALIDSIG's last word, or the signing key's own), and nothing bad."""
    fingerprint = fingerprint or SIGNER
    good = valid = False
    for raw in status.splitlines():
        words = raw.split()
        if len(words) < 2 or words[0] != "[GNUPG:]":
            continue
        if words[1] in BAD:
            return False
        if words[1] == "GOODSIG":
            good = True
        if words[1] == "VALIDSIG" and len(words) >= 3:
            fprs = {words[2].upper(), words[-1].upper()}
            if fingerprint.upper() not in fprs:
                return False
            valid = True
    return good and valid


def verify(data: str, sig: str, keyring: str, run: Run, fingerprint: str | None = None) -> None:
    """Raises Unverified unless `sig` is a good signature of `data` by the pinned key."""
    done = run(
        ["gpgv", "--status-fd", "1", "--keyring", keyring, sig, data], timeout=60, capture_output=True, text=True
    )
    if done.returncode != 0 or not signer_ok(done.stdout or "", fingerprint):
        raise Unverified("The image list's signature is not the Linux Containers image key's.")


def ensure_key(keyring: str, fetch: Fetch, run: Run, work: str) -> str:
    """The keyring with the image key, fetched once; a key with another fingerprint is refused."""
    if os.path.isfile(keyring) and key_fingerprint(keyring) == SIGNER:
        return keyring
    armored = os.path.join(work, "key.asc")
    fetch(KEY_URL, armored, SMALL_MAX)
    with open(armored, encoding="ascii", errors="replace") as f:
        data = dearmor(f.read())
    tmp = keyring + ".new"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644), "wb") as f:
        f.write(data)
    if key_fingerprint(tmp) != SIGNER:
        os.unlink(tmp)
        raise Unverified("The key server gave a key that is not the Linux Containers image key.")
    os.replace(tmp, keyring)
    return keyring


def key_fingerprint(path: str) -> str:
    """The v4 fingerprint of a keyring's first packet, its primary public key, worked out from the
    packet itself (SHA-1 of 0x99, its length and its body, RFC 4880 12.2): gpgv alone can't say it.
    "" when the first packet is not a v4 public key."""
    try:
        with open(path, "rb") as f:
            data = f.read(1 << 20)
    except OSError:
        return ""
    if len(data) < 3:
        return ""
    tag = data[0]
    if tag & 0x40:  # new format
        if (tag & 0x3F) != 6:
            return ""
        first = data[1]
        if first < 192:
            size, off = first, 2
        elif first < 224:
            size, off = ((first - 192) << 8) + data[2] + 192, 3
        else:
            return ""
    else:
        if (tag >> 2) & 0x0F != 6:
            return ""
        n = 1 << (tag & 3)
        if n > 4:
            return ""
        size, off = int.from_bytes(data[1 : 1 + n], "big"), 1 + n
    body = data[off : off + size]
    if len(body) != size or not body or body[0] != 4:
        return ""
    return hashlib.sha1(b"\x99" + size.to_bytes(2, "big") + body, usedforsecurity=False).hexdigest().upper()


# --- fetching -----------------------------------------------------------------------------------


def fetch_https(url: str, dest: str, max_bytes: int, timeout: float = 60.0) -> None:
    """One file from the two hosts Kiboto asks, over HTTPS, at most `max_bytes`, written new."""
    host = urllib.parse.urlsplit(url).hostname or ""
    if not url.startswith("https://") or host not in HOSTS:
        raise Unverified("Images come only from the LXC image server.")
    req = urllib.request.Request(url, headers={"User-Agent": "Kiboto"})
    ctx = ssl.create_default_context()
    got = 0
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:  # noqa: S310 (https, fixed hosts)
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with open(fd, "wb") as out:
            while chunk := resp.read(1 << 20):
                got += len(chunk)
                if got > max_bytes:
                    raise Unverified("The image server sent more than an image holds.")
                out.write(chunk)


def signed_index(work: str, keyring: str, fetch: Fetch, run: Run) -> list[dict[str, str]]:
    """The list, after its signature was checked."""
    ensure_key(keyring, fetch, run, work)
    data, sig = os.path.join(work, "index"), os.path.join(work, "index.asc")
    fetch(SERVER + INDEX, data, INDEX_MAX)
    fetch(SERVER + INDEX + ".asc", sig, SMALL_MAX)
    verify(data, sig, keyring, run)
    with open(data, encoding="utf-8", errors="replace") as f:
        return parse_index(f.read())


def download(entry: dict[str, str], work: str, keyring: str, fetch: Fetch, run: Run) -> dict[str, str]:
    """rootfs.tar.xz and meta.tar.xz of the list's entry, each with the sum the signed SHA256SUMS
    names: {file: path}."""
    base = SERVER + image_path(entry["distro"], entry["release"], entry["serial"])
    sums, sums_sig = os.path.join(work, "SHA256SUMS"), os.path.join(work, "SHA256SUMS.asc")
    fetch(base + "SHA256SUMS", sums, SMALL_MAX)
    fetch(base + "SHA256SUMS.asc", sums_sig, SMALL_MAX)
    verify(sums, sums_sig, keyring, run)
    with open(sums, encoding="utf-8", errors="replace") as f:
        want = parse_sums(f.read())
    if set(want) != set(FILES):
        raise Unverified("The image's signed sums do not name its files.")
    out = {}
    for name in FILES:
        path = os.path.join(work, name)
        fetch(base + name, path, IMAGE_MAX)
        if sha256_of(path) != want[name]:
            raise Unverified(f"{name} is not the file the signed sums name.")
        out[name] = path
    return out


_cache: dict[str, Any] = {"at": 0.0, "images": [], "error": ""}


def cached_choices(
    work_root: str, run: Run, fetch: Fetch = fetch_https, now: float | None = None
) -> tuple[list[dict[str, str]], str]:
    """The chooser's images (checked, kept an hour) and "" , or [] and why they can't be shown."""
    import tempfile

    now = time.time() if now is None else now
    if _cache["images"] and now - float(_cache["at"]) < CACHE_SECS:
        return list(_cache["images"]), ""
    os.makedirs(work_root, mode=0o700, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(dir=work_root) as work:
            images = choices(signed_index(work, os.path.join(work_root, "image-key.gpg"), fetch, run))
    except (OSError, ValueError) as e:
        return [], f"The signed image list could not be read: {e}"
    _cache.update(at=now, images=images, error="")
    return list(images), ""
